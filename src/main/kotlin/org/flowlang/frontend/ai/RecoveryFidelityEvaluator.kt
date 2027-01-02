// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.compiler.*
import org.flowlang.core.FlowAvailabilityLimits
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.EffectDomain

/** An exact module operand identifies the resource even without a portable domain. */
internal fun CanonicalExecutionNode.hasOnlyDeclaredReads(): Boolean =
    semantics.effects.isNotEmpty() && semantics.effects.all {
        it.operation == EffectOperation.READ && (it.domain != EffectDomain.UNKNOWN || it.resourceBinding != null)
    }

/** Structural obligations over the authorized graph; never a recovery executor or runtime-success claim. */
internal class RecoveryFidelityEvaluator(private val graph: CanonicalExecutionGraph) {
    private class Uncheckable(val code: String) : RuntimeException()
    private val nodes = graph.nodes.associateBy { it.id }
    private val workflows = graph.workflows.associateBy { it.id }
    private val parents = graph.nodes.flatMap { parent -> parent.structuralChildren().map { it to parent.id } }.toMap()
    private var work = 0L
    private fun charge(amount: Int = 1) {
        work += amount
        if (work > FlowAvailabilityLimits.MAX_WORK_UNITS) throw Uncheckable("FIDELITY_REVIEW_LIMIT")
    }
    private fun review(): Nothing = throw Uncheckable("FIDELITY_UNCHECKABLE_RECOVERY_REGION")
    private fun select(selector: RequirementSelector): CanonicalNodeId? {
        var dynamic = false
        val matches = graph.nodes.filter { node ->
            charge()
            when (selector.match(node, workflows[node.workflow]?.name)) {
                TextParameterMatch.MATCH -> true
                TextParameterMatch.DYNAMIC -> { dynamic = true; false }
                else -> false
            }
        }
        if (dynamic) throw Uncheckable("FIDELITY_DYNAMIC_SELECTION")
        if (matches.size > 1) throw Uncheckable("FIDELITY_AMBIGUOUS_OPERATION")
        return matches.singleOrNull()?.id
    }
    private fun selected(selectors: List<RequirementSelector>): List<CanonicalNodeId>? {
        val selected = selectors.map { select(it) ?: return null }
        if (selected.distinct().size != selected.size) review()
        return selected
    }
    private fun ancestry(id: CanonicalNodeId): List<CanonicalExecutionNode> {
        val result = mutableListOf<CanonicalExecutionNode>()
        var parent = parents[id]
        while (parent != null) {
            charge()
            if (result.size >= 64) throw Uncheckable("FIDELITY_REVIEW_LIMIT")
            val node = nodes.getValue(parent)
            result += node
            parent = parents[parent]
        }
        return result
    }

    /** A replayed SET has already passed trace admission. It is not a call. */
    private fun operations(
        ids: List<CanonicalNodeId>, allowRetry: Boolean, replay: Boolean = false
    ): List<CanonicalNodeId> = ids.flatMap { id ->
        charge()
        when (val node = nodes.getValue(id)) {
            is CanonicalTaskNode, is CanonicalApprovalNode -> listOf(id)
            is CanonicalControlOperationNode ->
                if (replay && node.operation == CanonicalControlOperationKind.SET) emptyList() else review()
            is CanonicalRetryNode -> {
                if (!allowRetry || !OperationRegions.boundedRetry(node.max, node.delay, node.backoff)) review()
                operations(node.bodyNodeIds, false, replay).also { children ->
                    if (children.isEmpty() || children.any { !nodes.getValue(it).hasOnlyDeclaredReads() }) review()
                }
            }
            else -> review()
        }
    }
    fun evaluate(check: FidelityCheck): Pair<FidelityRequirementState, String> = try {
        val valid = when (check) {
            is RetryRegion -> retry(check)
            is FailureRegion -> failure(check, replay = false) != null
            else -> review()
        }
        if (valid) FidelityRequirementState.SATISFIED to "FIDELITY_SATISFIED"
        else FidelityRequirementState.VIOLATED to "FIDELITY_VIOLATED"
    } catch (failure: Uncheckable) {
        FidelityRequirementState.REVIEW_REQUIRED to failure.code
    }
    private fun retry(check: RetryRegion): Boolean {
        val expected = selected(check.operations) ?: return false
        val ancestry = ancestry(expected.first())
        val region = ancestry.firstOrNull() as? CanonicalRetryNode ?: return false
        // No additional retry multiplication, conditional activation or hidden failure recovery.
        if (ancestry.drop(1).any { it !is CanonicalTryNode } || ancestry.count { it is CanonicalTryNode } > 1) review()
        val workflow = workflows.getValue(region.workflow)
        if (ancestry.last().id !in workflow.rootNodeIds || workflow.failurePolicy.handler != null) review()
        val actual = operations(region.bodyNodeIds, false)
        if (actual.any { !nodes.getValue(it).hasOnlyDeclaredReads() }) review()
        return actual == expected && region.max == check.maxAttempts && region.delay == "${check.delaySeconds}s" && region.backoff == "fixed"
    }

    /** Return the exact region matched by the structural check. The caller must
     * also find this region in the independently verified invocation trace. */
    fun runRegion(check: FailureRegion): Pair<FidelityRequirementState, CanonicalTryNode?> = try {
        val region = failure(check, replay = true)
        if (region == null) FidelityRequirementState.VIOLATED to null
        else FidelityRequirementState.SATISFIED to region
    } catch (_: Uncheckable) {
        FidelityRequirementState.REVIEW_REQUIRED to null
    }

    private fun failure(check: FailureRegion, replay: Boolean): CanonicalTryNode? {
        val protected = selected(check.protected) ?: return null
        val handler = selected(check.handler) ?: return null
        val ancestors = ancestry(protected.first())
        val region = ancestors.filterIsInstance<CanonicalTryNode>().firstOrNull() ?: return null
        val enclosing = ancestors.dropWhile { it.id != region.id }.drop(1)
        val workflow = workflows.getValue(region.workflow)
        if (ancestors.last().id !in workflow.rootNodeIds || workflow.failurePolicy.handler != null) review()
        // Static fidelity cannot claim that a conditional or parallel path ran.
        if (enclosing.any { !replay || it !is CanonicalConditionNode && it !is CanonicalMatchNode &&
                it !is CanonicalParallelNode }) review()
        val actualProtected = operations(region.bodyNodeIds, true, replay)
        val last = region.errorHandlerNodeIds.lastOrNull()?.let(nodes::getValue)
        val propagates = last is CanonicalControlOperationNode &&
            last.operation == CanonicalControlOperationKind.RETHROW_CAUGHT_FAILURE
        val hasFail = propagates || last is CanonicalControlOperationNode && last.operation == CanonicalControlOperationKind.FAIL
        val actualHandler = operations(if (hasFail) region.errorHandlerNodeIds.dropLast(1) else region.errorHandlerNodeIds, true, replay)
        if (actualHandler.any { "error" in nodes.getValue(it).semantics.outputs }) review()
        val dispositionMatches = when (check.disposition) {
            RequiredFailureDisposition.PROPAGATE -> propagates
            RequiredFailureDisposition.RECOVER -> !hasFail
        }
        return region.takeIf { actualProtected == protected && actualHandler == handler && dispositionMatches }
    }
}
