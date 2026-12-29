// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import org.flowlang.compiler.*

/** Checks an attested, closed history against the existing authorized graph. No work is dispatched. */
internal class RunTraceReviewer(
    private val graph: CanonicalExecutionGraph, val observation: OperationRunObservation,
    private val structure: RunTraceShape = RunTraceShape(graph)
) {
    private val nodes = graph.nodes.associateBy { it.id }
    private class Stream(val events: List<ObservedInvocation>, var earliest: Instant) {
        var cursor = 0
    }

    private val positions = observation.invocations.mapIndexed { i, event -> event.id to i }.toMap()
    private val main = Stream(observation.invocations, Instant.parse(observation.startedAt))
    private val armByInvocation = mutableMapOf<String, Map<CanonicalNodeId, Int>>()
    private var work = structure.visited
    private val available = linkedMapOf<String, ObservedInvocation>()
    private val sources = mutableMapOf<String, Map<String, ObservedInvocation>>()
    private val valueEdges = graph.dependencyEdges.filter {
        it.kind == CanonicalDependencyKind.VALUE && it.resolution == CanonicalDependencyResolution.RESOLVED
    }.groupBy { it.targetNodeId }
    val recoveries = linkedMapOf<String, ObservedRecovery>()
    /** Only the producer visible on this verified invocation path can supply its resource. */
    fun producerFor(consumerInvocationId: String, producerNodeId: String): ObservedInvocation? =
        sources[consumerInvocationId]?.get(producerNodeId)

    /** Strict causal order, even when the observer's clock has ties. */
    fun precedes(first: String, second: String) =
        positions.getValue(first) < positions.getValue(second) && !unorderedInvocations(first, second)

    /** A lucky schedule cannot justify conflicting work on unordered sibling arms. */
    fun unorderedInvocations(first: String, second: String): Boolean {
        val left = armByInvocation[first] ?: return false
        val right = armByInvocation[second] ?: return false
        return left.any { (fork, branch) -> right[fork]?.let { it != branch } == true }
    }

    private fun restore(entry: Map<String, ObservedInvocation>) {
        available.clear()
        available.putAll(entry)
    }
    private fun unresolved(code: String): Nothing = throw UnresolvedOutcome(code)
    private fun charge() { if (++work > 10000) unresolved("OUTCOME_REVIEW_LIMIT") }
    fun verify(): RunTraceReviewer {
        val workflow = graph.workflows.single()
        if (workflow.name != observation.workflow) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        // Closure is an explicit observer assertion, not inferred from the last convenient success.
        if (!observation.complete) unresolved("OUTCOME_RUN_INCOMPLETE")
        val completedAt = Instant.parse(observation.completedAt)
        observation.invocations.forEach { invocation ->
            val start = Instant.parse(invocation.startedAt)
            val end = Instant.parse(invocation.completedAt)
            if (start < main.earliest || end < start || end > completedAt) unresolved("OUTCOME_INVOCATION_TIME")
            if (invocation.status == ObservationStatus.UNKNOWN) unresolved("OUTCOME_INVOCATION_UNKNOWN")
        }
        val errors = observation.invocations.mapNotNull { it.errorId }
        if (errors.distinct().size != errors.size) unresolved("OUTCOME_AMBIGUOUS_ERRORS")
        val failure = sequence(workflow.rootNodeIds)
        if (main.cursor != main.events.size) unresolved("OUTCOME_EXTRA_INVOCATION")
        if (observation.status != (if (failure == null) ObservationStatus.SUCCEEDED else ObservationStatus.FAILED) ||
            observation.errorId != failure?.errorId) unresolved("OUTCOME_RUN_STATUS_MISMATCH")
        return this
    }
    private fun sequence(
        ids: List<CanonicalNodeId>, attempt: Int = 1, cause: ObservedInvocation? = null, stream: Stream = main
    ): ObservedInvocation? {
        for (id in ids) {
            charge()
            val failure = when (val node = nodes.getValue(id)) {
                is CanonicalTaskNode, is CanonicalApprovalNode -> {
                    val event = stream.events.getOrNull(stream.cursor++) ?: unresolved("OUTCOME_INVOCATION_MISSING")
                    if (Instant.parse(event.startedAt) < stream.earliest) unresolved("OUTCOME_INVOCATION_TIME")
                    stream.earliest = Instant.parse(event.completedAt)
                    structure.arms(id)?.let { armByInvocation[event.id] = it }
                    if (event.nodeId != id.value || event.attempt != attempt || event.causedBy != cause?.id)
                        unresolved("OUTCOME_INVOCATION_PATH")
                    sources[event.id] = valueEdges[id].orEmpty().mapNotNull { edge ->
                        edge.sourceNodeId?.value?.let { producer -> available[producer]?.let { producer to it } }
                    }.toMap()
                    // A failed invocation never publishes outputs, including values from an earlier retry.
                    available.remove(id.value)
                    if (node is CanonicalTaskNode && event.status == ObservationStatus.SUCCEEDED) available[id.value] = event
                    event.takeIf { it.status == ObservationStatus.FAILED }
                }
                is CanonicalParallelNode -> {
                    parallel(node, stream, cause)
                    null
                }
                is CanonicalRetryNode -> retry(node, cause)
                is CanonicalTryNode -> attempt(node)
                is CanonicalControlOperationNode -> cause ?: unresolved("OUTCOME_PROPAGATION_WITHOUT_ERROR")
                else -> unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
            }
            if (failure != null) return failure
        }
        return null
    }

    /**
     * Partition by canonical ancestry, preserving the observer's order inside
     * each branch. The join waits for the latest branch completion. Branch-local
     * values cannot leak into a sibling or escape the concurrent scope.
     */
    private fun parallel(node: CanonicalParallelNode, parent: Stream, cause: ObservedInvocation?) {
        val members = structure.members(node.id)
        val arms = List(node.branches.size) { mutableListOf<ObservedInvocation>() }
        repeat(members.size) {
            val event = parent.events.getOrNull(parent.cursor++) ?: unresolved("OUTCOME_INVOCATION_MISSING")
            val branch = members[event.nodeId] ?: unresolved("OUTCOME_INVOCATION_PATH")
            arms[branch] += event
        }
        val fork = available.toMap()
        var join = parent.earliest
        node.branches.forEachIndexed { index, branch ->
            restore(fork)
            val arm = Stream(arms[index], parent.earliest)
            if (sequence(branch.nodeIds, cause = cause, stream = arm) != null) unresolved("OUTCOME_PARALLEL_INCOMPLETE")
            if (arm.cursor != arm.events.size) unresolved("OUTCOME_EXTRA_INVOCATION")
            join = maxOf(join, arm.earliest)
        }
        restore(fork)
        parent.earliest = join
    }

    private fun retry(node: CanonicalRetryNode, cause: ObservedInvocation?): ObservedInvocation? {
        val entry = available.toMap()
        var last: ObservedInvocation? = null
        for (number in 1..node.max) {
            if (last != null) {
                val next = main.events.getOrNull(main.cursor) ?: unresolved("OUTCOME_INVOCATION_MISSING")
                if (Instant.parse(next.startedAt) < main.earliest) unresolved("OUTCOME_INVOCATION_TIME")
                if (Instant.parse(next.startedAt) < main.earliest.plusSeconds(node.delay.dropLast(1).toLong()))
                    unresolved("OUTCOME_RETRY_DELAY")
            }
            restore(entry)
            last = sequence(node.bodyNodeIds, number, cause) ?: return null
        }
        restore(entry)
        return last
    }
    private fun attempt(node: CanonicalTryNode): ObservedInvocation? {
        val entry = available.toMap()
        val original = sequence(node.bodyNodeIds)
        if (original == null) {
            recoveries[node.id.value] = ObservedRecovery(node.id.value, RecoveryPath.NOT_NEEDED, null, null, emptyList())
            return null
        }
        // The handler enters with the pre-region environment, not a partially completed failed body.
        restore(entry)
        val start = main.cursor
        val failure = sequence(node.errorHandlerNodeIds, cause = original)
        val path = when {
            failure == null -> RecoveryPath.RECOVERED
            failure.id == original.id -> RecoveryPath.PROPAGATED
            else -> RecoveryPath.FAILED
        }
        recoveries[node.id.value] = ObservedRecovery(node.id.value, path, original.id, original.errorId,
            main.events.subList(start, main.cursor).map { it.id })
        // sequence returns the original only if the rethrow was actually reached.
        // A failed handler exits earlier with its own terminal error.
        return failure
    }
}
