// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceLifecycle

/**
 * Fold only verified, completely covered calls. Requirements and signed payloads
 * are unordered. A trace invocation can touch several resources, and several
 * parameters on the invocation can denote the same resource.
 */
internal object ResourceLifecycleReview {
    data class Assessment(
        val results: List<OperationOutcomeResult>,
        val history: List<ResourceLifecycleEvent> = emptyList(),
        val diagnostic: String? = null
    )

    private data class Generation(val lifecycle: ResourceLifecycle, val instanceId: String?)
    private data class Role(val parameter: String, val operations: Set<EffectOperation>, val index: Int)

    fun assess(
        unit: CompilationUnit,
        contract: OperationOutcomeRequirements,
        run: OperationRunObservation,
        results: List<OperationOutcomeResult>
    ): Assessment {
        if (results.any { it.state != OperationOutcomeState.SATISFIED }) return Assessment(results)
        val byNode = results.indices.groupBy { results[it].nodeId }
        val nodes = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.id.value }
        // Portable-only runs retain their historical whole-task semantics.
        if (nodes.values.none { node -> node.semantics.effects.any { it.resourceBinding != null } })
            return Assessment(results)
        val portable by lazy { PortableResourceRoles(unit) }
        val generations = mutableMapOf<ResourceIdentity, Generation>()
        val history = mutableListOf<ResourceLifecycleEvent>()

        fun reject(indices: List<Int>, code: String, state: OperationOutcomeState = OperationOutcomeState.VIOLATED): Assessment {
            val changed = results.toMutableList()
            indices.forEach { index -> changed[index] = results[index].copy(state = state, code = code) }
            return Assessment(changed, history, code)
        }

        for (event in run.invocations) {
            val node = nodes[event.nodeId] ?: continue
            val indices = byNode[event.nodeId].orEmpty()
            val effects = node.semantics.effects
            val bound = if (effects.any { it.resourceBinding != null })
                effects.map { requireNotNull(it.resourceBinding).parameter to it }
            else try {
                portable.roles(node)
            } catch (unknown: UnresolvedOutcome) {
                return reject(indices, unknown.code, OperationOutcomeState.UNRESOLVED)
            }
            val roles = bound.groupBy({ it.first }, { it.second }).map { (parameter, group) ->
                val matching = indices.filter {
                    contract.operations[it].parameter == parameter && contract.operations[it].path.isEmpty()
                }
                val index = matching.singleOrNull()
                    ?: return reject(matching, "OUTCOME_AMBIGUOUS_RESOURCE_ROLE", OperationOutcomeState.UNRESOLVED)
                Role(parameter, group.map { it.operation }.toSet(), index)
            }
            val addresses = roles.groupBy { requireNotNull(results[it.index].resource) }
            val pending = mutableListOf<ResourceLifecycleEvent>()
            for ((address, aliases) in addresses) {
                val affected = aliases.map { it.index }
                val operations = aliases.flatMap { it.operations }.toSet()
                if (event.status != ObservationStatus.SUCCEEDED) {
                    // A failed mutation may have partially applied. Never claim a
                    // successful rollback or a preserved generation from its status.
                    if (operations.any { it != EffectOperation.READ })
                        return reject(affected, "OUTCOME_RESOURCE_CHANGE_UNCONFIRMED", OperationOutcomeState.UNRESOLVED)
                    continue
                }
                val prior = generations[address]
                val step = (prior?.lifecycle ?: ResourceLifecycle()).advance(operations)
                if (step is ResourceLifecycle.Rejected) return reject(affected, "OUTCOME_RESOURCE_" + step.conflict.name)
                step as ResourceLifecycle.Accepted
                val instanceIds = affected.map { results[it].instanceId }.distinct()
                val instance = instanceIds.first()
                val starts = prior == null || prior.lifecycle.generation != step.next.generation
                if (instanceIds.size != 1 || !starts && prior.instanceId != instance)
                    return reject(affected, "OUTCOME_RESOURCE_INSTANCE_MISMATCH")
                if (starts && prior != null) {
                    if (instance == null)
                        return reject(affected, "OUTCOME_RESOURCE_GENERATION_UNPROVEN", OperationOutcomeState.UNRESOLVED)
                    if (instance == prior.instanceId) return reject(affected, "OUTCOME_RESOURCE_INSTANCE_MISMATCH")
                }
                if ((EffectOperation.CREATE in operations || starts && prior != null) &&
                    affected.none { results[it].creatorInvocationId == event.id })
                    return reject(affected, "OUTCOME_RESOURCE_CREATION_UNPROVEN", OperationOutcomeState.UNRESOLVED)
                generations[address] = Generation(step.next, instance)
                pending += ResourceLifecycleEvent(event.nodeId, event.id, aliases.map { it.parameter }.sorted(),
                    address, operations.sortedBy { it.name }, step.before, step.next.state, step.next.generation, instance)
            }
            history += pending.sortedBy { it.parameters.first() }
        }
        return Assessment(results, history)
    }
}
