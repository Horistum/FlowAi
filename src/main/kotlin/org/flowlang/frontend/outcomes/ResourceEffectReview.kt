// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CanonicalConditionNode
import org.flowlang.compiler.CanonicalControlOperationKind
import org.flowlang.compiler.CanonicalControlOperationNode
import org.flowlang.compiler.CanonicalExecutionGraph
import org.flowlang.compiler.CanonicalMatchNode
import org.flowlang.compiler.CanonicalParallelNode
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationUnit
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.effects.SemanticEffect
import org.flowlang.intent.ModuleCapability

/** Resolve the graph's captured roles, never the current installation or a caller-provided field alias. */
internal class ResourceEffectReview private constructor(
    private val inspector: ResourceInspector,
    private val portable: PortableResourceRoles?,
    val exact: Boolean,
    private val portableCreator: (CanonicalTaskNode, String) -> Boolean = { _, _ -> false },
    private val allocation: ((CanonicalTaskNode, String) -> ResourceIdentity)? = null
) {
    constructor(inspector: ResourceInspector, portable: PortableResourceRoles? = null) :
        this(inspector, portable, exact = portable != null)

    companion object {
        fun forHistorical(unit: CompilationUnit, inspector: ResourceInspector) =
            ResourceEffectReview(inspector, PortableResourceRoles(unit), exact = false)

        /** Legacy sequential portable contracts address a whole task. Lifecycle
         * evidence requires exact roles for *every* participant, including portable calls. */
        fun forRun(
            unit: CompilationUnit, contract: OperationOutcomeRequirements, inspector: ResourceInspector,
            ledger: List<OperationObservation>, allocation: (CanonicalTaskNode, String) -> ResourceIdentity
        ): ResourceEffectReview {
            val exact = !contract.execution?.compensations.isNullOrEmpty() ||
                ledger.any { it.presence != null || it.component != null } ||
                unit.graph.nodes.any { node ->
                    node is CanonicalParallelNode || node is CanonicalConditionNode || node is CanonicalMatchNode ||
                        node is CanonicalControlOperationNode && node.operation == CanonicalControlOperationKind.SET ||
                        node.semantics.effects.any { it.resourceBinding != null }
                }
            val creators = contract.resources.associate { it.id to it.creator }
            fun portableCreator(task: CanonicalTaskNode, parameter: String): Boolean =
                contract.formatVersion == 3 && contract.operations.any { op ->
                    op.parameter == parameter && op.path.isEmpty() && inspector.select(op.selector).id == task.id &&
                        creators[op.resource]?.let { inspector.select(it).id == task.id } == true
                }
            return ResourceEffectReview(inspector, PortableResourceRoles(unit), exact, ::portableCreator, allocation)
        }
    }

    data class Access(val parameter: String, val identity: ResourceIdentity, val effects: List<SemanticEffect>)

    private val declarations = mutableMapOf<String, Map<String, List<SemanticEffect>>>()
    private val operands = mutableMapOf<Pair<String, String>, ResourceOperand>()

    /** Pure declaration lookup. An unreached call has no allocation or value to resolve. */
    private fun declared(node: CanonicalTaskNode): Map<String, List<SemanticEffect>>? {
        val effects = node.semantics.effects
        if (node.semantics.capability?.value?.let(ModuleCapability::parse) == null) {
            if (effects.any { it.resourceBinding != null }) throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
            if (!exact) return null
            return declarations.getOrPut(node.id.value) {
                portable?.roles(node, exact = true) ?: throw UnresolvedOutcome("OUTCOME_EFFECT_BINDING_UNRESOLVED")
            }
        }
        return declarations.getOrPut(node.id.value) {
            if (effects.isEmpty() || effects.any { it.resourceBinding == null || it.operation == EffectOperation.UNKNOWN })
                throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
            val bindings = effects.map { requireNotNull(it.resourceBinding) to it.resource }
            if (ResourceOperandBinding.conflict(bindings) != null)
                throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
            effects.groupBy { requireNotNull(it.resourceBinding).parameter }
        }
    }

    fun roles(node: CanonicalTaskNode): Map<String, List<SemanticEffect>> =
        declared(node) ?: throw UnresolvedOutcome("OUTCOME_EFFECT_BINDING_UNRESOLVED")

    /** Historical reviews can address nested fields, but a known read operand
     * cannot stand in for a different declared creator. */
    fun checkRole(node: CanonicalTaskNode, operation: OperationOutcomeRequirement) {
        roleEffects(node, operation)
    }

    fun roleEffects(node: CanonicalTaskNode, operation: OperationOutcomeRequirement): List<SemanticEffect> {
        val selected = declared(node)
        if (operation.parameter !in node.semantics.parameters || selected != null && operation.path.isNotEmpty())
            throw UnresolvedOutcome("OUTCOME_UNBOUND_RESOURCE_OPERAND")
        val roles = selected ?: portable?.roles(node, exact = false) ?: return requireNotNull(portableEffects(node))
        return roles[operation.parameter] ?: throw UnresolvedOutcome("OUTCOME_UNBOUND_RESOURCE_OPERAND")
    }

    /** Cache only the captured expression. Producer observations are invocation-specific. */
    private fun operand(node: CanonicalTaskNode, parameter: String, effects: List<SemanticEffect>): ResourceOperand =
        operands.getOrPut(node.id.value to parameter) {
            val effect = effects.first()
            val binding = effect.resourceBinding
            val scope = binding?.scopeParameter
            when {
                binding?.output != null || binding == null && portableCreator(node, parameter) -> ResourceOperand.Literal(
                    allocation?.invoke(node, parameter) ?: throw UnresolvedOutcome("OUTCOME_ALLOCATION_REQUIRES_RUN")
                )
                binding == null -> inspector.operand(node, parameter, emptyList())
                scope == null -> inspector.operand(node, parameter, emptyList(), inputType = "map")
                else -> inspector.split(node, effect.resource, scope, parameter)
            }
        }

    /** A read through one role may alias a write through another role. */
    fun accesses(node: CanonicalTaskNode, resolve: (ResourceOperand) -> ResourceIdentity): List<Access>? =
        declared(node)?.map { (parameter, effects) ->
            val identity = resolve(operand(node, parameter, effects))
            val effect = effects.first()
            if (effect.resourceBinding != null && identity.type != effect.resource)
                throw Violation("OUTCOME_RESOURCE_TYPE_MISMATCH")
            Access(parameter, identity, effects)
        }

    fun operand(node: CanonicalTaskNode, operation: OperationOutcomeRequirement): ResourceOperand {
        val selected = roleEffects(node, operation)
        if (declared(node) == null) return inspector.operand(node, operation)
        return operand(node, operation.parameter, selected)
    }

    fun portableEffects(node: CanonicalTaskNode): List<SemanticEffect>? {
        if (declared(node) != null) return null
        val effects = node.semantics.effects
        if (effects.isEmpty() || effects.any { it.domain == EffectDomain.UNKNOWN || it.operation == EffectOperation.UNKNOWN })
            throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
        return effects
    }

    fun effectsAt(node: CanonicalTaskNode, operation: OperationOutcomeRequirement, expected: ResourceIdentity,
                  resolve: (ResourceOperand) -> ResourceIdentity): List<SemanticEffect> {
        val accesses = accesses(node, resolve) ?: return requireNotNull(portableEffects(node))
        val selected = accesses.singleOrNull { it.parameter == operation.parameter && operation.path.isEmpty() }
            ?: throw UnresolvedOutcome("OUTCOME_UNBOUND_RESOURCE_OPERAND")
        if (selected.identity != expected) throw Violation("OUTCOME_RESOURCE_MISMATCH")
        return accesses.filter { it.identity == expected }.flatMap { it.effects }
    }

    /** Callers also check the identity of every declaration, including read aliases. */
    fun checkCreator(node: CanonicalTaskNode, declarations: List<OperationOutcomeRequirement>) {
        val created = declarations.flatMap { roleEffects(node, it) }.any {
            it.operation == EffectOperation.CREATE || it.operation == EffectOperation.UPSERT
        }
        if (!created) throw Violation("OUTCOME_CREATOR_RESOURCE_MISMATCH")
    }

    fun coverage(graph: CanonicalExecutionGraph, contract: OperationOutcomeRequirements,
                 results: List<OperationOutcomeResult>): List<String> {
        val covered = contract.operations.zip(results).mapNotNull { (op, result) ->
            result.nodeId?.takeIf { op.path.isEmpty() }?.let { it to op.parameter }
        }.groupingBy { it }.eachCount()
        for (node in graph.nodes.filterIsInstance<CanonicalTaskNode>()) {
            if (!exact && node.semantics.effects.none { it.resourceBinding != null }) continue
            val roles = try {
                declared(node) ?: continue
            } catch (unknown: UnresolvedOutcome) {
                return listOf(unknown.code)
            }
            for (parameter in roles.keys) {
                val count = covered[node.id.value to parameter] ?: return listOf("OUTCOME_UNCOVERED_EFFECT_RESOURCE")
                if (exact && count != 1) return listOf("OUTCOME_AMBIGUOUS_RESOURCE_ROLE")
            }
        }
        return emptyList()
    }
}
