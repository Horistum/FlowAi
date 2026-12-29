// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.IntentCompilationEvidence
import org.flowlang.effects.CanonicalIntentEffectAuthority.PlanOperands
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.SemanticEffect
import org.flowlang.frontend.intent.FlowIntentExpressionParser
import org.flowlang.intent.OperationCapability
import org.flowlang.intent.StandardCapability

/** Resolve portable operands from their original authority, without relying on labels or argument order. */
internal class PortableResourceRoles(unit: CompilationUnit) {
    private val sourceIds = unit.authorization.inspectionView().bindings.nodeMetadata.associate { it.nodeId to it.sourceId }
    private val operands = PlanOperands((unit.frontendEvidence as? IntentCompilationEvidence)?.intent, FlowIntentExpressionParser)

    /** Null denotes an older whole-task contract with no declared roles.
     * An unbound effect cannot erase a sibling's known role or resolve an ambiguity. */
    fun roles(node: CanonicalTaskNode, exact: Boolean): Map<String, List<SemanticEffect>>? {
        val effects = node.semantics.effects
        if (effects.isEmpty() || effects.any { it.domain == EffectDomain.UNKNOWN || it.operation == EffectOperation.UNKNOWN })
            throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
        val capability = node.semantics.capability?.value?.let(OperationCapability::parseExact) as? StandardCapability
            ?: throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
        val contracts = operands.contracts(capability, sourceIds[node.id], node.semantics.parameters)
            ?: throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
        if (contracts.map { it.effect } != effects)
            throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
        val selected = if (exact) contracts else contracts.filter { it.parameterAlternatives.isNotEmpty() }
        if (selected.isEmpty()) return null
        return selected.groupBy({ contract ->
            contract.parameterIn(node.semantics.parameters.keys)
                ?: throw UnresolvedOutcome("OUTCOME_EFFECT_BINDING_UNRESOLVED")
        }, { it.effect })
    }
}
