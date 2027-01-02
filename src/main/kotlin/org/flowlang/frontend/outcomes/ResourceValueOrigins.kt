// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.ast.*
import org.flowlang.compiler.*
import org.flowlang.core.FlowValueType
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.frontend.CanonicalAssignment
import org.flowlang.parser.ExpressionParser

/**
 * Follow only immutable, compiler-checked data references. A local SET has no
 * invocation that can publish evidence. Its ultimate task field or public
 * workflow input is the slot to witness. Merge choices belong to one trace.
 */
internal class ResourceValueOrigins(graph: CanonicalExecutionGraph) {
    private val nodes = graph.nodes.associateBy { it.id.value }
    private val inputs = graph.inputs.groupBy { it.name }
    private val edges = graph.dependencyEdges.filter { it.kind == CanonicalDependencyKind.VALUE }
        .groupBy { it.targetNodeId to it.channel }
    private val merges = graph.valueMerges.groupBy { it.targetNodeId }
    private val assignments = mutableMapOf<CanonicalNodeId, Assignment>()
    private val componentSlots = mutableMapOf<CanonicalNodeId, List<String>>()

    private sealed interface Assignment {
        data class Value(val term: AddressTerm) : Assignment
        data class Address(val operand: ResourceOperand.Assembled) : Assignment
        data class Choice(val merge: CanonicalValueMerge) : Assignment
    }

    private fun invalid(): Nothing = throw UnresolvedOutcome("OUTCOME_RESOURCE_VALUE_EDGE")

    /** An ambiguous or unresolved local edge can never fall back to an input of the same name. */
    fun producer(node: CanonicalExecutionNode, name: String, charge: (Int) -> Unit): CanonicalNodeId? {
        val owners = edges[node.id to name].orEmpty()
        charge(1 + owners.size)
        if (owners.isEmpty() && inputs[name]?.size == 1) return null
        return owners.singleOrNull()?.takeIf { it.resolution == CanonicalDependencyResolution.RESOLVED }?.sourceNodeId
            ?: invalid()
    }

    fun knownType(node: CanonicalTaskNode, binding: String, type: String, charge: (Int) -> Unit): Boolean {
        val origin = producer(node, binding, charge)
        val actual = if (origin == null) inputs.getValue(binding).single().type.value
            else merges[origin]?.singleOrNull { it.resultBinding == binding }?.valueType?.value
        return actual != null && FlowValueType.fromWire(actual).value == type
    }

    fun isLocal(output: ResourceOperand.Output): Boolean = local(output) != null

    private fun local(output: ResourceOperand.Output): CanonicalControlOperationNode? {
        val owner = nodes[output.producerNodeId] as? CanonicalControlOperationNode ?: return null
        if (owner.operation != CanonicalControlOperationKind.SET || output.path.isNotEmpty() ||
            CanonicalAssignment.read(owner.detail)?.binding != output.binding) invalid()
        return owner
    }

    /** The expression grammar here mirrors ResourceOperandValidation. Only task
     * parameters, never SET expressions, use the quoted one-input rendering. */
    private fun reference(
        node: CanonicalExecutionNode, name: String, path: List<String>, scalar: Boolean, charge: (Int) -> Unit = {}
    ): ResourceOperand.Output {
        val owner = producer(node, name, charge)
        val output = ResourceOperand.Output(owner?.value, name, path)
        if (owner == null) {
            val input = inputs.getValue(name).single()
            if (path.isNotEmpty() || (!input.supportsComponent() &&
                (scalar || FlowValueType.fromWire(input.type.value).value != "map"))) invalid()
        } else {
            if (node is CanonicalControlOperationNode &&
                edges[node.id to name]?.singleOrNull()?.evidence != CanonicalDependencyEvidence.DATA_REFERENCE) invalid()
            val upstream = nodes[owner.value] ?: invalid()
            if (upstream.workflow != node.workflow) invalid()
            if (upstream is CanonicalTaskNode) {
                if (!upstream.exposesComponent(name, path)) invalid()
            } else if (local(output) == null) invalid()
        }
        return output
    }

    fun term(node: CanonicalExecutionNode, value: ExpressionNode, scalar: Boolean = true,
             charge: (Int) -> Unit = {}): AddressTerm {
        if (value is StringLiteralNode && value.value.isNotBlank() && value.value.length <= 1000)
            return AddressTerm.Text(value.value)
        val ref = if (node is CanonicalTaskNode && value is TemplateStringNode)
            value.parts.singleOrNull() as? ReferenceNode
        else value as? ReferenceNode
        if (ref == null || ref.safe || ref.scope != "auto" || ref.path.size !in 1..2 ||
            !ResourceOperandBinding.validRoot(ref.path.first())) throw UnresolvedOutcome("OUTCOME_DYNAMIC_RESOURCE_FIELD")
        return reference(node, ref.path.first(), ref.path.drop(1), scalar, charge)
    }

    private fun assignment(node: CanonicalControlOperationNode): Assignment = assignments.getOrPut(node.id) {
        val (binding, expression) = CanonicalAssignment.read(node.detail) ?: invalid()
        if (node.operation != CanonicalControlOperationKind.SET || !ResourceOperandBinding.validRoot(binding)) invalid()
        val declared = merges[node.id]
        if (declared != null) {
            val merge = declared.singleOrNull() ?: invalid()
            val fields = merge.inputs.map { it.binding }.sorted().joinToString(", ")
            if (merge.resultBinding != binding || merge.workflow != node.workflow ||
                expression != "merge($fields)") invalid()
            for (input in merge.inputs) {
                val source = reference(node, input.binding, emptyList(), scalar = false)
                if (source.producerNodeId != input.producerNodeId.value) invalid()
            }
            return@getOrPut Assignment.Choice(merge)
        }
        val value = runCatching { ExpressionParser.parseSource(expression) }.getOrNull() ?: invalid()
        if (value is MapLiteralNode) {
            val fields = value.entries
            if (fields.keys != setOf("scope", "type", "key")) invalid()
            val type = (fields["type"] as? StringLiteralNode)?.value ?: invalid()
            if (!ResourceOperandBinding.isValidResourceType(type)) invalid()
            Assignment.Address(ResourceOperand.Assembled(type, term(node, fields.getValue("scope")), term(node, fields.getValue("key"))))
        } else Assignment.Value(term(node, value, scalar = false))
    }

    fun supports(node: CanonicalControlOperationNode): Boolean = try {
        if (nodes[node.id.value] != node) invalid()
        assignment(node)
        true
    } catch (_: UnresolvedOutcome) { false }

    /** This inventory includes every eligible branch. An actual claim is
     * resolved separately against the arm selected for each consumer. */
    fun componentInputs(node: CanonicalTaskNode): List<String> = componentSlots.getOrPut(node.id) {
        val names = sortedSetOf<String>()
        val pending = ArrayDeque<ResourceOperand.Output>()
        val visited = mutableSetOf<CanonicalNodeId>()
        fun enqueue(term: AddressTerm) {
            if (term is ResourceOperand.Output) pending.add(term)
        }
        fun read(parameter: String) = node.semantics.parameters[parameter]?.let {
            runCatching { ExpressionParser.parseSource(it) }.getOrNull()
        }
        fun collect(value: ExpressionNode?) {
            if (value == null) return
            try {
                enqueue(term(node, value))
            } catch (_: UnresolvedOutcome) {
                // Incomplete inventory never contributes a source to the evidence check.
            }
        }
        for (binding in node.semantics.effects.mapNotNull { it.resourceBinding }.distinct()) {
            if (binding.output != null) continue
            val key = read(binding.parameter)
            val scope = binding.scopeParameter
            if (scope != null) {
                collect(key)
                collect(read(scope))
            } else if (key is MapLiteralNode) {
                collect(key.entries["key"])
                collect(key.entries["scope"])
            } else collect(key)
        }
        while (pending.isNotEmpty()) {
            val output = pending.removeLast()
            if (output.producerNodeId == null) {
                if (inputs[output.binding]?.singleOrNull()?.supportsComponent() == true) names += output.binding
                continue
            }
            val owner = try { local(output) } catch (_: UnresolvedOutcome) { null } ?: continue
            if (!visited.add(owner.id) || !supports(owner)) continue
            when (val assigned = assignment(owner)) {
                is Assignment.Value -> enqueue(assigned.term)
                is Assignment.Address -> {
                    enqueue(assigned.operand.key)
                    enqueue(assigned.operand.scope)
                }
                is Assignment.Choice -> assigned.merge.inputs.forEach { pending.add(it.output()) }
            }
        }
        names.toList()
    }

    private fun CanonicalValueMergeInput.output() = ResourceOperand.Output(producerNodeId.value, binding, emptyList())

    /** Iterative, cycle-safe traversal. Do not select an arm by matching its
     * address or by finding a convenient producer elsewhere in the ledger. */
    fun materialize(
        operand: ResourceOperand, consumer: ObservedInvocation, trace: RunTraceReviewer, charge: (Int) -> Unit
    ): ResourceOperand {
        fun follow(term: AddressTerm): Assignment {
            var current = term
            val visited = mutableSetOf<CanonicalNodeId>()
            while (current is ResourceOperand.Output) {
                val node = local(current) ?: break
                if (!visited.add(node.id)) invalid()
                charge(1)
                when (val assigned = assignment(node)) {
                    is Assignment.Value -> current = assigned.term
                    is Assignment.Address -> return assigned
                    is Assignment.Choice -> {
                        charge(assigned.merge.inputs.size)
                        val selected = trace.selectedInput(consumer.id, node.id) ?: invalid()
                        if (selected !in assigned.merge.inputs) invalid()
                        current = selected.output()
                    }
                }
            }
            return Assignment.Value(current)
        }
        fun scalar(source: AddressTerm): AddressTerm {
            val value = (follow(source) as? Assignment.Value)?.term ?: invalid()
            if (value is ResourceOperand.Output && value.producerNodeId == null &&
                inputs[value.binding]?.singleOrNull()?.supportsComponent() != true) invalid()
            return value
        }
        val address = when (operand) {
            is ResourceOperand.Literal -> return operand
            is ResourceOperand.Assembled -> operand
            is ResourceOperand.Output -> when (val result = follow(operand)) {
                is Assignment.Address -> result.operand
                is Assignment.Value -> return result.term as? ResourceOperand.Output ?: invalid()
                is Assignment.Choice -> invalid()
            }
        }
        val scope = scalar(address.scope)
        val key = scalar(address.key)
        return if (scope is AddressTerm.Text && key is AddressTerm.Text)
            ResourceOperand.Literal(ResourceIdentity(scope.value, address.type, key.value))
        else ResourceOperand.Assembled(address.type, scope, key)
    }
}
