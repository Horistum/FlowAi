// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.*
import org.flowlang.frontend.CanonicalAssignment

/** The value environment follows committed graph edges. A SET stores the
 * visible sources at assignment time. A task publishes only its own result.
 * Neither a prior attempt nor a different arm may supply a missing producer. */
internal class RunValueLineage(graph: CanonicalExecutionGraph) {
    internal data class Origins(
        val tasks: Map<String, ObservedInvocation>,
        val selected: Map<CanonicalNodeId, CanonicalValueMergeInput> = emptyMap()
    )

    private val incoming = graph.dependencyEdges.filter {
        it.kind == CanonicalDependencyKind.VALUE && it.resolution == CanonicalDependencyResolution.RESOLVED
    }.groupBy { it.targetNodeId }
    private val locals = graph.nodes.filterIsInstance<CanonicalControlOperationNode>()
        .filter { it.operation == CanonicalControlOperationKind.SET }
        .associate { it.id to CanonicalAssignment.read(it.detail)?.binding }
    private val outputs = graph.nodes.associate { it.id to it.semantics.outputs.toSet() }
    private val merges = graph.valueMerges.associateBy { it.targetNodeId }
    private val visible = linkedMapOf<CanonicalNodeId, Origins>()
    private val byInvocation = mutableMapOf<String, Origins>()
    private var work = 0

    fun producerFor(consumer: String, producer: String) = byInvocation[consumer]?.tasks?.get(producer)
    fun selectedInput(consumer: String, target: CanonicalNodeId) = byInvocation[consumer]?.selected?.get(target)

    fun snapshot() = visible.toMap()
    fun restore(entry: Map<CanonicalNodeId, Origins>) {
        visible.clear()
        visible.putAll(entry)
    }

    private fun sources(id: CanonicalNodeId): Origins {
        val tasks = mutableMapOf<String, ObservedInvocation>()
        val selected = mutableMapOf<CanonicalNodeId, CanonicalValueMergeInput>()
        for (edge in incoming[id].orEmpty()) {
            val value = visible[edge.sourceNodeId]
            if (value == null) {
                // Even an alias of a literal must have been assigned on this path.
                if (edge.sourceNodeId in locals) throw UnresolvedOutcome("OUTCOME_RESOURCE_VALUE_EDGE")
                continue
            }
            work += 1 + value.tasks.size + value.selected.size
            if (work > 1_000_000) throw UnresolvedOutcome("OUTCOME_REVIEW_LIMIT")
            tasks.putAll(value.tasks)
            selected.putAll(value.selected)
        }
        return Origins(tasks, selected)
    }

    /** Guards have no plan-level dependsOn field. Resolve a bare Boolean
     * only against the definitions published on this path, in replay order.
     * This lookup cannot supply a task parameter or a resource witness. */
    fun guardProducer(name: String): CanonicalNodeId? =
        visible.keys.lastOrNull { locals[it] == name || name in outputs.getValue(it) }

    fun approval(id: CanonicalNodeId) {
        // An approval can shadow a local but cannot issue a resource.
        visible[id] = Origins(emptyMap())
    }

    fun assign(id: CanonicalNodeId) {
        val merge = merges[id]
        visible[id] = if (merge == null) sources(id) else {
            // Graph admission proves coverage of mutually exclusive paths.
            // Only a published producer can select an incoming edge.
            val input = merge.inputs.singleOrNull { it.producerNodeId in visible }
                ?: throw UnresolvedOutcome("OUTCOME_MERGE_SELECTION")
            if (incoming[id].orEmpty().count { it.sourceNodeId == input.producerNodeId && it.channel == input.binding } != 1)
                throw UnresolvedOutcome("OUTCOME_RESOURCE_VALUE_EDGE")
            val origin = visible.getValue(input.producerNodeId)
            origin.copy(selected = origin.selected + (id to input))
        }
    }

    fun invoke(id: CanonicalNodeId, event: ObservedInvocation) {
        byInvocation[event.id] = sources(id)
        visible.remove(id)
        if (event.status == ObservationStatus.SUCCEEDED)
            visible[id] = Origins(mapOf(id.value to event))
    }
}
