// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import org.flowlang.compiler.CanonicalNodeId
import org.flowlang.compiler.CanonicalParallelNode

/** Only a terminal failure in a fail-fast sibling can establish that a node
 * never started. A missing record by itself is never cancellation evidence. */
internal class RunCancellations(private val events: List<ObservedInvocation>) {
    private val causes = mutableMapOf<String, ObservedInvocation>()
    private val consumed = mutableSetOf<String>()
    private val confirmed = mutableSetOf<String>()

    init {
        val reached = events.map { it.nodeId }.toSet()
        for (event in events) for (node in event.cancelledNodeIds) {
            if (node in reached || event.status != ObservationStatus.FAILED || causes.put(node, event) != null)
                invalid()
        }
    }

    fun skip(id: CanonicalNodeId): Boolean {
        if (id.value !in causes) return false
        if (!consumed.add(id.value)) invalid()
        return true
    }

    /** Called at the join, once the retry and handler dispositions are known. */
    fun confirm(
        fork: CanonicalParallelNode, members: Map<String, Int>, failure: ObservedInvocation, failedAt: Instant
    ) {
        if (!fork.failFast) return
        val failedArm = members.getValue(failure.nodeId)
        // Calls already in flight may finish later. Nothing new can start
        // in a sibling after the observed terminal failure.
        if (events.any { event ->
                members[event.nodeId]?.let { it != failedArm } == true && Instant.parse(event.startedAt) > failedAt
            }) invalid()
        for (cancelled in failure.cancelledNodeIds) {
            val arm = members[cancelled] ?: continue
            if (arm != failedArm) confirmed += cancelled
        }
    }

    fun verify() {
        if (causes.keys != consumed || consumed != confirmed) invalid()
    }

    private fun invalid(): Nothing = throw UnresolvedOutcome("OUTCOME_CANCELLATION_UNCONFIRMED")
}
