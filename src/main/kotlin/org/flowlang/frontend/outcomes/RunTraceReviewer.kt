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
        var cancelled = false
    }

    private val positions = observation.invocations.mapIndexed { i, event -> event.id to i }.toMap()
    private val main = Stream(observation.invocations, Instant.parse(observation.startedAt))
    private val armByInvocation = mutableMapOf<String, Map<CanonicalNodeId, Int>>()
    private var work = structure.visited
    private val values = RunValueLineage(graph)
    private val cancellations = RunCancellations(observation.invocations)
    val recoveries = linkedMapOf<String, ObservedRecovery>()
    /** Only the producer visible on this verified invocation path can supply its resource. */
    fun producerFor(consumerInvocationId: String, producerNodeId: String): ObservedInvocation? =
        values.producerFor(consumerInvocationId, producerNodeId)

    fun selectedInput(consumerInvocationId: String, mergeTargetId: CanonicalNodeId): CanonicalValueMergeInput? =
        values.selectedInput(consumerInvocationId, mergeTargetId)

    /** Strict causal order, even when the observer's clock has ties. */
    fun precedes(first: String, second: String) =
        positions.getValue(first) < positions.getValue(second) && !unorderedInvocations(first, second)

    /** A lucky schedule cannot justify conflicting work on unordered sibling arms. */
    fun unorderedInvocations(first: String, second: String): Boolean {
        val left = armByInvocation[first] ?: return false
        val right = armByInvocation[second] ?: return false
        return left.any { (fork, branch) -> right[fork]?.let { it != branch } == true }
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
        cancellations.verify()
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
            val node = nodes.getValue(id)
            val failure = when {
                node is CanonicalTaskNode || node is CanonicalApprovalNode || structure.decision(id) != null -> {
                    if (cancellations.skip(id)) {
                        stream.cancelled = true
                        continue
                    }
                    if (stream.cancelled) unresolved("OUTCOME_CANCELLATION_UNCONFIRMED")
                    val event = take(stream, id, attempt, cause)
                    if (node is CanonicalTaskNode) values.invoke(id, event)
                    if (node is CanonicalApprovalNode && event.status == ObservationStatus.SUCCEEDED) values.approval(id)
                    when {
                        event.status == ObservationStatus.FAILED -> event
                        structure.decision(id) != null ->
                            sequence(structure.selected(node, event.branchIndex, values), attempt, cause, stream)
                        else -> null
                    }
                }
                node is CanonicalParallelNode -> parallel(node, stream, cause)
                node is CanonicalRetryNode -> retry(node, cause, stream)
                node is CanonicalTryNode -> attempt(node, stream)
                node is CanonicalControlOperationNode && node.operation == CanonicalControlOperationKind.SET -> {
                    if (!stream.cancelled) values.assign(id)
                    null
                }
                node is CanonicalControlOperationNode -> cause ?: unresolved("OUTCOME_PROPAGATION_WITHOUT_ERROR")
                else -> unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
            }
            if (failure != null) return failure
        }
        return null
    }

    private fun take(stream: Stream, id: CanonicalNodeId, attempt: Int, cause: ObservedInvocation?): ObservedInvocation {
        val event = stream.events.getOrNull(stream.cursor++) ?: unresolved("OUTCOME_INVOCATION_MISSING")
        if (event.nodeId != id.value || event.attempt != attempt || event.causedBy != cause?.id)
            unresolved("OUTCOME_INVOCATION_PATH")
        if ((event.branchIndex != null) != (structure.decision(id) != null && event.status == ObservationStatus.SUCCEEDED))
            unresolved("OUTCOME_BRANCH_SELECTION")
        if (Instant.parse(event.startedAt) < stream.earliest) unresolved("OUTCOME_INVOCATION_TIME")
        stream.earliest = Instant.parse(event.completedAt)
        structure.arms(id)?.let { armByInvocation[event.id] = it }
        return event
    }

    /** Partition the actual invocation prefix by ancestry. A branch can take
     * an alternative, retry, terminate early or be cancelled before starting.
     * Each local sequence must account for its entire stream. */
    private fun parallel(
        node: CanonicalParallelNode, parent: Stream, cause: ObservedInvocation?
    ): ObservedInvocation? {
        val members = structure.members(node.id)
        val arms = List(node.branches.size) { mutableListOf<ObservedInvocation>() }
        while (parent.cursor < parent.events.size) {
            val event = parent.events[parent.cursor]
            val branch = members[event.nodeId] ?: break
            arms[branch] += event
            parent.cursor++
        }
        val entry = values.snapshot()
        var failure: ObservedInvocation? = null
        var join = parent.earliest
        var interrupted = false
        node.branches.forEachIndexed { index, branch ->
            values.restore(entry)
            val arm = Stream(arms[index], parent.earliest).also { it.cancelled = parent.cancelled }
            val terminal = sequence(branch.nodeIds, cause = cause, stream = arm)
            if (terminal != null) {
                if (failure != null) unresolved("OUTCOME_PARALLEL_FAILURE_AMBIGUOUS")
                // A rethrow becomes terminal when the handler returns. A failed
                // inner fork becomes terminal only after its own join.
                cancellations.confirm(node, members, terminal, arm.earliest)
                failure = terminal
            }
            if (arm.cursor != arm.events.size) unresolved("OUTCOME_EXTRA_INVOCATION")
            join = maxOf(join, arm.earliest)
            interrupted = interrupted || arm.cancelled
        }
        values.restore(entry)
        parent.earliest = join
        // A cancellation from an outer fork terminates the entire local arm.
        if (interrupted && failure == null) parent.cancelled = true
        return failure
    }

    private fun retry(node: CanonicalRetryNode, cause: ObservedInvocation?, stream: Stream): ObservedInvocation? {
        val entry = values.snapshot()
        var last: ObservedInvocation? = null
        for (number in 1..node.max) {
            if (last != null) {
                val next = stream.events.getOrNull(stream.cursor) ?: unresolved("OUTCOME_INVOCATION_MISSING")
                if (Instant.parse(next.startedAt) < stream.earliest) unresolved("OUTCOME_INVOCATION_TIME")
                if (Instant.parse(next.startedAt) < stream.earliest.plusSeconds(node.delay.dropLast(1).toLong()))
                    unresolved("OUTCOME_RETRY_DELAY")
            }
            values.restore(entry)
            last = sequence(node.bodyNodeIds, number, cause, stream) ?: return null
        }
        values.restore(entry)
        return last
    }
    private fun attempt(node: CanonicalTryNode, stream: Stream): ObservedInvocation? {
        val entry = values.snapshot()
        val original = sequence(node.bodyNodeIds, stream = stream)
        if (stream.cancelled) return null
        if (original == null) {
            recoveries[node.id.value] = ObservedRecovery(node.id.value, RecoveryPath.NOT_NEEDED, null, null, emptyList())
            return null
        }
        // The handler enters with the pre-region environment, not a partially completed failed body.
        values.restore(entry)
        val start = stream.cursor
        val failure = sequence(node.errorHandlerNodeIds, cause = original, stream = stream)
        if (stream.cancelled) return null
        val path = when {
            failure == null -> RecoveryPath.RECOVERED
            failure.id == original.id -> RecoveryPath.PROPAGATED
            else -> RecoveryPath.FAILED
        }
        recoveries[node.id.value] = ObservedRecovery(node.id.value, path, original.id, original.errorId,
            stream.events.subList(start, stream.cursor).map { it.id })
        // sequence returns the original only if the rethrow was actually reached.
        // A failed handler exits earlier with its own terminal error.
        return failure
    }
}
