// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import org.flowlang.compiler.CanonicalParallelNode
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

    private data class Access(val invocation: String, val indices: List<Int>, val writes: Boolean)
    private data class Call(val event: ObservedInvocation, val addresses: Map<ResourceIdentity, List<Role>>)

    fun assess(
        unit: CompilationUnit,
        contract: OperationOutcomeRequirements,
        trace: RunTraceReviewer,
        results: List<OperationOutcomeResult>,
        restoredFailures: Set<Pair<String, ResourceIdentity>>,
        ledger: List<OperationObservation>
    ): Assessment {
        if (results.any { it.state != OperationOutcomeState.SATISFIED }) return Assessment(results)
        val byNode = results.indices.groupBy { results[it].nodeId }
        val nodes = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.id.value }
        // Existing sequential portable runs retain their historical whole-task semantics.
        if (contract.execution?.compensations.isNullOrEmpty() && unit.graph.nodes.none { it is CanonicalParallelNode } &&
            nodes.values.none { node -> node.semantics.effects.any { it.resourceBinding != null } })
            return Assessment(results)
        val portable by lazy { PortableResourceRoles(unit) }
        val generations = mutableMapOf<ResourceIdentity, Generation>()
        val history = mutableListOf<ResourceLifecycleEvent>()

        fun reject(indices: List<Int>, code: String, state: OperationOutcomeState = OperationOutcomeState.VIOLATED): Assessment {
            val changed = results.toMutableList()
            indices.forEach { index -> changed[index] = results[index].copy(state = state, code = code) }
            return Assessment(changed, history, code)
        }

        // Establish disjointness before applying any transitions. The order of
        // sibling records in the envelope cannot decide which branch wins.
        val accesses = mutableMapOf<ResourceIdentity, MutableList<Access>>()
        val calls = mutableListOf<Call>()
        for (event in trace.observation.invocations) {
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
            calls += Call(event, addresses)
            for ((address, aliases) in addresses) {
                val access = Access(event.id, aliases.map { it.index },
                    aliases.any { role -> role.operations.any { it != EffectOperation.READ } })
                val prior = accesses.getOrPut(address) { mutableListOf() }
                val conflict = prior.firstOrNull {
                    (access.writes || it.writes) && trace.unorderedInvocations(it.invocation, event.id)
                }
                if (conflict != null) return reject(conflict.indices + access.indices, "OUTCOME_RESOURCE_PARALLEL_CONFLICT")
                prior += access
            }
        }
        for ((event, addresses) in calls) {
            val pending = mutableListOf<ResourceLifecycleEvent>()
            for ((address, aliases) in addresses) {
                val affected = aliases.map { it.index }
                val operations = aliases.flatMap { it.operations }.toSet()
                val writes = operations.any { it != EffectOperation.READ }
                if (event.status != ObservationStatus.SUCCEEDED) {
                    // Even a proven restoration does not turn the failed call into a success.
                    if (writes && (event.id to address) !in restoredFailures)
                        return reject(affected, "OUTCOME_RESOURCE_CHANGE_UNCONFIRMED", OperationOutcomeState.UNRESOLVED)
                    continue
                }
                val prior = generations[address]
                // An attested creation resolves the otherwise unknown starting
                // state of an upsert. Keep the original effects in the report.
                val created = affected.any { results[it].creatorInvocationId == event.id }
                val effective = if (created && EffectOperation.UPSERT in operations)
                    operations + EffectOperation.CREATE else operations
                val step = (prior?.lifecycle ?: ResourceLifecycle()).advance(effective)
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
                if ((EffectOperation.CREATE in operations || starts && prior != null) && !created)
                    return reject(affected, "OUTCOME_RESOURCE_CREATION_UNPROVEN", OperationOutcomeState.UNRESOLVED)
                generations[address] = Generation(step.next, instance)
                pending += ResourceLifecycleEvent(event.nodeId, event.id, aliases.map { it.parameter }.sorted(),
                    address, operations.sortedBy { it.name }, step.before, step.next.state, step.next.generation, instance)
            }
            history += pending.sortedBy { it.parameters.first() }
        }
        // A final state about a retired instance must agree with that specific
        // lifetime, even if a different instance now lives at the same address.
        val closed = Instant.parse(trace.observation.completedAt)
        val terminal = history.associateBy { it.resource to it.instanceId }
        val events = trace.observation.invocations.associateBy { it.id }
        for (claim in ledger) {
            if (claim.presence == null || claim.status != ObservationStatus.SUCCEEDED ||
                Instant.parse(claim.observedAt) < closed) continue
            val indices = byNode[events[claim.invocationId]?.nodeId].orEmpty().filter {
                results[it].resource == claim.resource && results[it].instanceId == claim.instanceId
            }
            val last = terminal[claim.resource to claim.instanceId]
            if (last == null || indices.isEmpty())
                return reject(indices, "OUTCOME_PRESENCE_UNCONFIRMED", OperationOutcomeState.UNRESOLVED)
            if (claim.presence != last.after) return reject(indices, "OUTCOME_PRESENCE_CONFLICT")
        }
        return Assessment(results, history)
    }
}
