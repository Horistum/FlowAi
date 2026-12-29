// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.databind.JsonNode
import java.time.Instant
import java.time.Duration
import org.flowlang.ast.*
import org.flowlang.compiler.*
import org.flowlang.core.FlowValueType
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.ai.TextParameterMatch
import org.flowlang.frontend.ai.match
import org.flowlang.parser.ExpressionParser

internal class Violation(val code: String) : RuntimeException()
internal fun equalFact(a: JsonNode, b: JsonNode): Boolean = when {
    a.isNumber && b.isNumber -> a.decimalValue().compareTo(b.decimalValue()) == 0
    else -> a == b
}
internal fun CanonicalGraphInput.supportsComponent(): Boolean = when (FlowValueType.fromWire(type.value).value) {
    "text", "option" -> true
    else -> false
}

internal fun CanonicalTaskNode.exposesComponent(binding: String?, path: List<String>): Boolean =
    binding != null && binding in semantics.outputs && (if (resultName == binding) path.size == 1 else path.isEmpty())

internal sealed interface AddressTerm {
    data class Text(val value: String) : AddressTerm
}

internal fun OperationObservation.componentValue(): String = when (component) {
    ResourceComponent.KEY -> resource.key
    ResourceComponent.SCOPE -> resource.scope
    null -> throw UnresolvedOutcome("OUTCOME_COMPONENT_MISSING")
}

internal sealed interface ResourceOperand {
    data class Assembled(val type: String, val scope: AddressTerm, val key: AddressTerm) : ResourceOperand
    data class Literal(val identity: ResourceIdentity) : ResourceOperand
    data class Output(val producerNodeId: String?, val binding: String, val path: List<String>) : ResourceOperand, AddressTerm
}

/** Indexed per assessment. Selection and evidence lookup never consult a live installation.
 * Preserve all candidates for a key so duplicate or unresolved claims cannot win by order. */
internal class ResourceInspector(
    private val graph: CanonicalExecutionGraph,
    ledger: List<OperationObservation>,
    private val now: Instant
) {
    private data class ObservationKey(val kind: ObservationKind, val node: String?, val invocation: String?, val address: ResourceIdentity)
    private data class BindingKey(val node: String?, val invocation: String?, val binding: String?, val path: List<String>)

    private val observations = ledger.filter { it.kind != ObservationKind.BINDING }
        .groupBy { ObservationKey(it.kind, it.nodeId, it.invocationId, it.resource) }
    private val bindings = ledger.filter { it.kind == ObservationKind.BINDING }
        .groupBy { BindingKey(it.nodeId, it.invocationId, it.binding, it.path) }
    private val valueEdges = graph.dependencyEdges.filter { it.kind == CanonicalDependencyKind.VALUE }
        .groupBy { it.targetNodeId to it.channel }
    private val inputs = graph.inputs.groupBy { it.name }
    private val tasks = graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.id }
    private val componentSlots = mutableMapOf<CanonicalNodeId, List<String>>()
    private val workflows = graph.workflows.associateBy { it.id }
    private val selections = mutableMapOf<RequirementSelector, CanonicalTaskNode>()
    private var work = 0L
    private fun charge(amount: Int) {
        work += amount
        if (graph.nodes.size > 2000 || graph.dependencyEdges.size > 10000 || work > 1_000_000) throw UnresolvedOutcome("OUTCOME_REVIEW_LIMIT")
    }
    private fun expression(value: String): ExpressionNode = runCatching { ExpressionParser.parseSource(value) }.getOrNull()
        ?: throw UnresolvedOutcome("OUTCOME_UNCHECKABLE_EXPRESSION")
    fun select(selector: RequirementSelector): CanonicalTaskNode = selections.getOrPut(selector) {
        charge(graph.nodes.size)
        var uncertain = false
        val candidates = graph.nodes.filterIsInstance<CanonicalTaskNode>().filter { node ->
            when (selector.match(node, workflows[node.workflow]?.name)) {
                TextParameterMatch.MATCH -> true
                TextParameterMatch.DYNAMIC -> { uncertain = true; false }
                else -> false
            }
        }
        if (uncertain) throw UnresolvedOutcome("OUTCOME_DYNAMIC_SELECTION")
        if (candidates.size != 1) throw UnresolvedOutcome("OUTCOME_NONUNIQUE_OPERATION")
        candidates.single()
    }
    fun observation(kind: ObservationKind, node: String?, resource: ResourceIdentity, age: Int,
                    used: MutableSet<String>, invocationId: String? = null, resourceId: String? = null): OperationObservation {
        val candidates = observations[ObservationKey(kind, node, invocationId, resource)].orEmpty()
        charge(1 + candidates.size)
        val match = candidates.singleOrNull { resourceId == null || it.resourceId == resourceId }
            ?: throw UnresolvedOutcome("OUTCOME_OBSERVATION_MISSING")
        fresh(match, age); used += match.id
        return match
    }
    private fun fresh(observation: OperationObservation, age: Int) {
        if (Duration.between(Instant.parse(observation.observedAt), now) > Duration.ofSeconds(age.toLong())) throw UnresolvedOutcome("OUTCOME_OBSERVATION_STALE")
    }

    /** Only the absence of a local value edge permits an external input. */
    private fun producer(node: CanonicalTaskNode, name: String): CanonicalNodeId? {
        val edges = valueEdges[node.id to name].orEmpty()
        charge(1 + edges.size)
        if (edges.isEmpty() && inputs[name]?.size == 1) return null
        return edges.singleOrNull()?.takeIf { it.resolution == CanonicalDependencyResolution.RESOLVED }?.sourceNodeId
            ?: throw UnresolvedOutcome("OUTCOME_RESOURCE_VALUE_EDGE")
    }

    private fun knownType(node: CanonicalTaskNode, binding: String, type: String): Boolean {
        val origin = producer(node, binding)
        val actual = if (origin == null) inputs.getValue(binding).single().type.value else {
            charge(graph.valueMerges.size)
            graph.valueMerges.singleOrNull { it.targetNodeId == origin && it.resultBinding == binding }?.valueType?.value
        }
        return actual != null && FlowValueType.fromWire(actual).value == type
    }

    fun allocationScope(node: CanonicalTaskNode, operation: OperationOutcomeRequirement, allocation: ResourceAllocation) {
        var value = expression(node.semantics.parameters[operation.parameter] ?: throw Violation("OUTCOME_RESOURCE_PARAMETER_MISSING"))
        for (part in operation.path) value = (value as? MapLiteralNode)?.entries?.get(part)
            ?: throw UnresolvedOutcome("OUTCOME_ALLOCATION_REQUEST_SHAPE")
        val fields = (value as? MapLiteralNode)?.entries ?: throw UnresolvedOutcome("OUTCOME_ALLOCATION_REQUEST_SHAPE")
        fun field(name: String) = (fields[name] as? StringLiteralNode)?.value
            ?: throw UnresolvedOutcome("OUTCOME_ALLOCATION_REQUEST_SCOPE_UNKNOWN")
        if (field("scope") != allocation.scope || field("type") != allocation.type)
            throw Violation("OUTCOME_ALLOCATION_REQUEST_SCOPE")
    }
    private fun reference(value: ExpressionNode): ReferenceNode? = when (value) {
        is TemplateStringNode -> value.parts.singleOrNull() as? ReferenceNode
        is ReferenceNode -> value
        else -> null
    }?.takeIf { !it.safe && it.scope == "auto" && it.path.isNotEmpty() }

    private fun scalarInput(node: CanonicalTaskNode, ref: ReferenceNode): String? {
        val name = ref.path.singleOrNull() ?: return null
        if (!valueEdges[node.id to name].isNullOrEmpty()) return null
        val input = inputs[name]?.singleOrNull() ?: return null
        return name.takeIf { input.supportsComponent() }
    }

    /** Describe the consumer's input slots without performing or charging an evidence lookup. */
    fun componentInputs(node: CanonicalTaskNode): List<String> = componentSlots.getOrPut(node.id) {
        val names = sortedSetOf<String>()
        fun read(parameter: String) = node.semantics.parameters[parameter]?.let {
            runCatching { ExpressionParser.parseSource(it) }.getOrNull()
        }
        fun collect(value: ExpressionNode?) {
            val ref = value?.let(::reference) ?: return
            scalarInput(node, ref)?.let(names::add)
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
            }
        }
        names.toList()
    }

    private fun term(node: CanonicalTaskNode, value: ExpressionNode): AddressTerm {
        if (value is StringLiteralNode) return AddressTerm.Text(value.value)
        val ref = reference(value) ?: throw UnresolvedOutcome("OUTCOME_DYNAMIC_RESOURCE_FIELD")
        val name = ref.path.first()
        val origin = producer(node, name)
        val path = ref.path.drop(1)
        if (origin == null) {
            if (scalarInput(node, ref) == null) throw UnresolvedOutcome("OUTCOME_UNKNOWN_BINDING")
        } else {
            // Compilation proves this exact output is public, required TEXT. Only a
            // direct task output (a named field of a result, or a declared output)
            // can be witnessed by a producer invocation.
            val task = tasks[origin] ?: throw UnresolvedOutcome("OUTCOME_RESOURCE_PRODUCER_UNAVAILABLE")
            if (!task.exposesComponent(name, path))
                throw UnresolvedOutcome("OUTCOME_UNKNOWN_BINDING")
        }
        return ResourceOperand.Output(origin?.value, name, path)
    }

    private fun address(node: CanonicalTaskNode, type: String, scope: ExpressionNode, key: ExpressionNode): ResourceOperand {
        val area = term(node, scope)
        val identifier = term(node, key)
        return if (area is AddressTerm.Text && identifier is AddressTerm.Text)
            ResourceOperand.Literal(ResourceIdentity(area.value, type, identifier.value))
        else ResourceOperand.Assembled(type, area, identifier)
    }

    fun split(node: CanonicalTaskNode, type: String, scope: String, parameter: String): ResourceOperand {
        fun read(name: String) = expression(node.semantics.parameters[name] ?: throw Violation("OUTCOME_RESOURCE_PARAMETER_MISSING"))
        return address(node, type, read(scope), read(parameter))
    }
    fun operand(node: CanonicalTaskNode, operation: OperationOutcomeRequirement): ResourceOperand {
        return operand(node, operation.parameter, operation.path)
    }
    fun operand(node: CanonicalTaskNode, parameter: String, path: List<String>, inputType: String = "text"): ResourceOperand {
        val source = node.semantics.parameters[parameter] ?: throw Violation("OUTCOME_RESOURCE_PARAMETER_MISSING")
        var value = expression(source)
        var pending = path
        while (pending.isNotEmpty() && value is MapLiteralNode) {
            value = value.entries[pending.first()] ?: throw Violation("OUTCOME_RESOURCE_PATH_MISSING")
            pending = pending.drop(1)
        }
        if (value is MapLiteralNode && pending.isEmpty()) {
            val fields = value.entries
            if (fields.keys != setOf("scope", "type", "key")) throw UnresolvedOutcome("OUTCOME_RESOURCE_SHAPE")
            fun field(name: String) = (fields[name] as? StringLiteralNode)?.value
                ?: throw UnresolvedOutcome("OUTCOME_DYNAMIC_RESOURCE_FIELD")
            if (inputType == "map") return address(node, field("type"), fields.getValue("scope"), fields.getValue("key"))
            return ResourceOperand.Literal(ResourceIdentity(field("scope"), field("type"), field("key")))
        }
        // A direct input reference renders as a one-part string template. Its
        // actual owner must establish the type; never infer it from a shadowed name.
        if (value is TemplateStringNode && pending.isEmpty()) {
            val reference = value.parts.singleOrNull() as? ReferenceNode
            if (reference != null && reference.path.size == 1 && knownType(node, reference.path.single(), inputType)) value = reference
        }
        if (value !is ReferenceNode || value.safe || value.scope != "auto" || value.path.isEmpty())
            throw UnresolvedOutcome("OUTCOME_RESOURCE_NOT_ADDRESSABLE")
        val binding = value.path.first()
        val path = value.path.drop(1) + pending
        return ResourceOperand.Output(producer(node, binding)?.value, binding, path)
    }

    fun resource(operand: ResourceOperand, operation: OperationOutcomeRequirement, used: MutableSet<String>): ResourceIdentity =
        when (operand) {
            is ResourceOperand.Literal -> operand.identity
            is ResourceOperand.Assembled -> assemble(operand, operation.maxAgeSeconds, used)
            is ResourceOperand.Output -> binding(operand, operation.maxAgeSeconds, used).resource
        }

    private data class ComponentEvidence(
        val producer: ObservedInvocation?, val claims: List<OperationObservation>
    )

    /** Resolve each scalar before comparing the assembled address to any expected identity.
     * A shared scalar may be attested for several addresses, but can have only one value. */
    fun assemble(
        operand: ResourceOperand.Assembled, age: Int, used: MutableSet<String>,
        consumer: ObservedInvocation? = null, trace: RunTraceReviewer? = null,
        lineage: MutableList<ResourceInvocationLineage>? = null,
        allocated: RuntimeResourceResolution.Resolved? = null, resourceId: String? = null
    ): ResourceIdentity {
        val evidence = mutableListOf<ComponentEvidence>()
        fun scalar(term: AddressTerm, role: ResourceComponent): String {
            val source = when (term) {
                is AddressTerm.Text -> return term.value
                is ResourceOperand.Output -> term
            }
            val producer = if (consumer != null && source.producerNodeId != null)
                trace?.producerFor(consumer.id, source.producerNodeId)
                    ?: throw UnresolvedOutcome("OUTCOME_RESOURCE_PRODUCER_UNAVAILABLE")
            else null
            val invocation = producer?.id ?: consumer?.id
            val slot = BindingKey(source.producerNodeId, invocation, source.binding, source.path)
            val claims = bindings[slot].orEmpty()
            charge(1 + claims.size)
            if (claims.any { it.component == null || it.status != ObservationStatus.SUCCEEDED })
                throw UnresolvedOutcome("OUTCOME_RESOURCE_BINDING_UNKNOWN")
            val candidates = claims.filter { it.component == role }
            if (candidates.isEmpty()) throw UnresolvedOutcome("OUTCOME_COMPONENT_MISSING")
            evidence += ComponentEvidence(producer, candidates)
            val value = candidates.first().componentValue()
            if (claims.any { it.componentValue() != value }) throw UnresolvedOutcome("OUTCOME_COMPONENT_CONFLICT")
            return value
        }

        val identity = ResourceIdentity(scalar(operand.scope, ResourceComponent.SCOPE), operand.type,
            scalar(operand.key, ResourceComponent.KEY))
        if (allocated != null) {
            if (operand.key !is ResourceOperand.Output || evidence.any { it.producer?.id != allocated.invocation.id })
                throw Violation("OUTCOME_ALLOCATION_PRODUCER_SLOT")
            if (identity != allocated.identity) throw Violation("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
        }
        for ((producer, claims) in evidence) {
            val claim = claims.singleOrNull { it.resource == identity }
                ?: throw UnresolvedOutcome("OUTCOME_COMPONENT_ADDRESS_AMBIGUOUS")
            if (allocated != null && (claim.resourceId != resourceId || claim.instanceId != allocated.instanceId))
                throw Violation("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
            fresh(claim, age)
            if (consumer != null && Instant.parse(claim.observedAt) > Instant.parse(consumer.startedAt))
                throw UnresolvedOutcome("OUTCOME_BINDING_AFTER_CONSUMPTION")
            if (producer != null && consumer != null) {
                lineage?.add(ResourceInvocationLineage(consumer.id, producer.id, producer.nodeId,
                    requireNotNull(claim.binding), claim.path, claim.id, claim.resource, claim.instanceId))
            }
            used += claim.id
        }
        return identity
    }

    fun binding(operand: ResourceOperand.Output, age: Int, used: MutableSet<String>, invocationId: String? = null): OperationObservation {
        // The expected address must never narrow the set of producer claims.
        val matches = bindings[BindingKey(operand.producerNodeId, invocationId, operand.binding, operand.path)].orEmpty()
        charge(1 + matches.size)
        if (matches.size != 1 || matches.single().component != null) throw UnresolvedOutcome("OUTCOME_RESOURCE_BINDING_MISSING_OR_AMBIGUOUS")
        val observed = matches.single()
        if (observed.status != ObservationStatus.SUCCEEDED) throw UnresolvedOutcome("OUTCOME_RESOURCE_BINDING_UNKNOWN")
        fresh(observed, age); used += observed.id
        return observed
    }
}
