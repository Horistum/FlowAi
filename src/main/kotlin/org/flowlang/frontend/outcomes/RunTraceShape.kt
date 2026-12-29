// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.*
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation

/** One structural check for pending observer metadata and authenticated replay. */
internal class RunTraceShape(graph: CanonicalExecutionGraph) {
    private val nodes = graph.nodes.associateBy { it.id }
    private val forkMembers = mutableMapOf<CanonicalNodeId, MutableMap<String, Int>>()
    private val armByNode = mutableMapOf<CanonicalNodeId, Map<CanonicalNodeId, Int>>()
    var visited = 0
        private set

    init {
        if (graph.nodes.size > 2000 || graph.dependencyEdges.size > 10000) unresolved("OUTCOME_REVIEW_LIMIT")
        val workflow = graph.workflows.singleOrNull() ?: unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        if (workflow.failurePolicy.handler != null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        shape(workflow.rootNodeIds)
    }

    fun members(fork: CanonicalNodeId): Map<String, Int> = forkMembers.getValue(fork)
    fun arms(node: CanonicalNodeId): Map<CanonicalNodeId, Int>? = armByNode[node]
    fun path(node: CanonicalNodeId): Map<String, Int> = arms(node).orEmpty().mapKeys { it.key.value }

    private fun unresolved(code: String): Nothing = throw UnresolvedOutcome(code)
    private fun shape(
        ids: List<CanonicalNodeId>, depth: Int = 0, inTry: Boolean = false, inRetry: Boolean = false,
        handler: Boolean = false, arms: Map<CanonicalNodeId, Int> = emptyMap()
    ) {
        if (depth > 8) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        ids.forEachIndexed { index, id ->
            if (++visited > 10000) unresolved("OUTCOME_REVIEW_LIMIT")
            val node = nodes.getValue(id)
            if (arms.isNotEmpty() && (node is CanonicalTaskNode || node is CanonicalApprovalNode)) {
                if (armByNode.put(id, arms) != null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                arms.forEach { (fork, branch) -> forkMembers.getValue(fork)[id.value] = branch }
            }
            when (node) {
                is CanonicalTaskNode -> {
                    if (node.semantics.capability == null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    if (inTry && "error" in node.semantics.outputs) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    if (inRetry && (node.semantics.effects.isEmpty() || node.semantics.effects.any {
                        it.operation != EffectOperation.READ ||
                            (it.domain == EffectDomain.UNKNOWN && it.resourceBinding == null)
                    })) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                }
                is CanonicalApprovalNode -> if (inRetry) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                is CanonicalParallelNode -> {
                    // A parallel trace must account for every leaf once. Cancellation
                    // and partial failure need evidence beyond this run contract.
                    if (inRetry || node.branches.size !in 1..256) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    forkMembers[id] = mutableMapOf()
                    node.branches.forEachIndexed { branch, arm ->
                        if (arm.nodeIds.isEmpty()) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                        shape(arm.nodeIds, depth + 1, inTry, handler = handler, arms = arms + (id to branch))
                    }
                }
                is CanonicalRetryNode -> {
                    if (arms.isNotEmpty() || inRetry || node.bodyNodeIds.isEmpty() || node.max !in 1..100 || node.backoff != "fixed" ||
                        !Regex("(0|[1-9][0-9]{0,3})s").matches(node.delay) || node.delay.dropLast(1).toInt() > 3600)
                        unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    shape(node.bodyNodeIds, depth + 1, inTry, true)
                }
                is CanonicalTryNode -> {
                    if (arms.isNotEmpty() || inTry || inRetry || node.bodyNodeIds.isEmpty() || node.errorHandlerNodeIds.isEmpty())
                        unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    shape(node.bodyNodeIds, depth + 1, true)
                    shape(node.errorHandlerNodeIds, depth + 1, true, handler = true)
                }
                is CanonicalControlOperationNode -> if (arms.isNotEmpty() || !handler || index != ids.lastIndex ||
                    node.operation != CanonicalControlOperationKind.RETHROW_CAUGHT_FAILURE) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                else -> unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
            }
        }
    }
}
