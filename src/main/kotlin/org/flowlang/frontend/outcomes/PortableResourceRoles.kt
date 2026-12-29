// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.IntentCompilationEvidence
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.SemanticEffect
import org.flowlang.frontend.intent.FlowIntentExpressionParser
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.CanonicalIntentEffectAuthority.PlanOperands
import org.flowlang.intent.StandardCapability

/** Resolve portable operands from their original authority, without relying on labels or argument order. */
internal class PortableResourceRoles(unit: CompilationUnit) {
    private val sourceIds = unit.authorization.inspectionView().bindings.nodeMetadata.associate { it.nodeId to it.sourceId }
    private val operands = PlanOperands((unit.frontendEvidence as? IntentCompilationEvidence)?.intent, FlowIntentExpressionParser)

    fun roles(node: CanonicalTaskNode): List<Pair<String, SemanticEffect>> {
        val effects = node.semantics.effects
        if (effects.isEmpty() || effects.any { it.domain == EffectDomain.UNKNOWN || it.operation == EffectOperation.UNKNOWN })
            throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
        val capability = StandardCapability.entries.singleOrNull { it.name == node.semantics.capability?.value }
            ?: throw UnresolvedOutcome("OUTCOME_UNKNOWN_EFFECTS")
        val contracts = operands.contracts(capability, sourceIds[node.id], node.semantics.parameters)
            ?: throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
        if (contracts.map { it.effect } != effects)
            throw UnresolvedOutcome("OUTCOME_EFFECT_CONTRACT_MISMATCH")
        return contracts.map { contract ->
            val parameter = contract.parameterIn(node.semantics.parameters.keys)
                ?: throw UnresolvedOutcome("OUTCOME_EFFECT_BINDING_UNRESOLVED")
            parameter to contract.effect
        }
    }
}
