// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CanonicalExecutionGraph
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.SemanticEffect
import org.flowlang.intent.ModuleCapability

/** Resolve the graph's captured roles, never the current installation or a caller-provided field alias. */
internal class ResourceEffectReview(
    private val inspector: ResourceInspector,
    private val allocation: ((CanonicalTaskNode, String) -> ResourceIdentity)? = null
) {
    data class Access(val parameter: String, val identity: ResourceIdentity, val effects: List<SemanticEffect>)

    private data class Role(val operand: ResourceOperand, val effects: List<SemanticEffect>)
    private val cache = mutableMapOf<String, Map<String, Role>>()

    private fun roles(node: CanonicalTaskNode): Map<String, Role>? {
        val effects = node.semantics.effects
        val qualified = node.semantics.capability?.value?.let(ModuleCapability::parse) != null
        if (!qualified) {
            if (effects.any { it.resourceBinding != null }) throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
            return null
        }
        // Only the immutable expression and role can be cached. A reference can
        // have a different observed address for each invocation.
        return cache.getOrPut(node.id.value) {
            if (effects.isEmpty() || effects.any { it.resourceBinding == null || it.operation == EffectOperation.UNKNOWN })
                throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
            effects.groupBy { requireNotNull(it.resourceBinding).parameter }.mapValues { (parameter, group) ->
                val first = group.first()
                val binding = requireNotNull(first.resourceBinding)
                if (group.any { it.resourceBinding != binding || it.resource != first.resource })
                    throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
                val scope = binding.scopeParameter
                val operand = when {
                    binding.output != null -> ResourceOperand.Literal(
                        allocation?.invoke(node, parameter) ?: throw UnresolvedOutcome("OUTCOME_ALLOCATION_REQUIRES_RUN")
                    )
                    scope == null -> inspector.operand(node, parameter, emptyList(), inputType = "map")
                    else -> ResourceOperand.Literal(ResourceIdentity(inspector.literalText(node, scope), first.resource,
                        inspector.literalText(node, parameter)))
                }
                Role(operand, group)
            }
        }
    }

    /** All declared roles are needed to distinguish a shared read from a write through another alias. */
    fun accesses(node: CanonicalTaskNode, resolve: (ResourceOperand) -> ResourceIdentity): List<Access>? =
        roles(node)?.map { (parameter, role) ->
            val identity = resolve(role.operand)
            if (identity.type != role.effects.first().resource) throw Violation("OUTCOME_RESOURCE_TYPE_MISMATCH")
            Access(parameter, identity, role.effects)
        }

    fun operand(node: CanonicalTaskNode, operation: OperationOutcomeRequirement): ResourceOperand {
        val roles = roles(node) ?: return inspector.operand(node, operation)
        if (operation.path.isNotEmpty()) throw UnresolvedOutcome("OUTCOME_UNBOUND_RESOURCE_OPERAND")
        return roles[operation.parameter]?.operand ?: throw UnresolvedOutcome("OUTCOME_UNBOUND_RESOURCE_OPERAND")
    }

    fun portableEffects(node: CanonicalTaskNode): List<SemanticEffect>? {
        if (roles(node) != null) return null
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
        val roles = roles(node) ?: return
        val created = declarations.any { declaration ->
            declaration.path.isEmpty() && roles[declaration.parameter]?.effects?.any {
                it.operation == EffectOperation.CREATE || it.operation == EffectOperation.UPSERT
            } == true
        }
        if (!created) throw Violation("OUTCOME_CREATOR_RESOURCE_MISMATCH")
    }

    fun coverage(graph: CanonicalExecutionGraph, contract: OperationOutcomeRequirements,
                 results: List<OperationOutcomeResult>): List<String> {
        val covered = contract.operations.zip(results).mapNotNull { (op, result) ->
            result.nodeId?.takeIf { op.path.isEmpty() }?.let { it to op.parameter }
        }.toSet()
        for (node in graph.nodes.filterIsInstance<CanonicalTaskNode>()) {
            for (effect in node.semantics.effects) {
                val binding = effect.resourceBinding ?: continue
                if (node.id.value to binding.parameter !in covered)
                    return listOf("OUTCOME_UNCOVERED_EFFECT_RESOURCE")
            }
        }
        return emptyList()
    }
}
