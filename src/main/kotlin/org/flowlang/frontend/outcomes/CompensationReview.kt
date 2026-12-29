// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationUnit
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceState

/** Assess explicitly linked actions on the same logical resource. Never infer
 * an inverse operation from a name or claim that a failed write was atomic. */
internal class CompensationReview(
    unit: CompilationUnit,
    private val contract: OperationOutcomeRequirements,
    private val trace: RunTraceReviewer?,
    private val inspector: ResourceInspector,
    private val results: List<OperationOutcomeResult>,
    private val recoveries: List<RecoveryEvidenceResult>
) {
    private val operations = contract.operations.associateBy { it.id }
    private val outcomes = results.associateBy { it.id }
    private val nodes = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().associateBy { it.id.value }
    private val portable by lazy { PortableResourceRoles(unit) }
    private val events = trace?.observation?.invocations.orEmpty()
    private val positions = events.mapIndexed { i, event -> event.id to i }.toMap()
    private val eventsByNode = events.groupBy { it.nodeId }

    private data class Step(
        val operation: OperationOutcomeRequirement, val result: OperationOutcomeResult,
        val invocation: ObservedInvocation, val effects: Set<EffectOperation>
    )

    private fun effects(result: OperationOutcomeResult): Set<EffectOperation> {
        val op = operations.getValue(result.id)
        val node = nodes[result.nodeId] ?: throw UnresolvedOutcome("OUTCOME_COMPENSATION_NODE")
        val effects = node.semantics.effects
        if (op.path.isNotEmpty()) throw UnresolvedOutcome("OUTCOME_COMPENSATION_ROLE")
        val selected = if (effects.any { it.resourceBinding != null })
            effects.filter { it.resourceBinding?.parameter == op.parameter }
        else portable.roles(node).filter { it.first == op.parameter }.map { it.second }
        if (selected.isEmpty()) throw UnresolvedOutcome("OUTCOME_COMPENSATION_ROLE")
        return selected.map { it.operation }.toSet()
    }

    private fun step(id: String): Step {
        val result = outcomes.getValue(id)
        if (result.state != OperationOutcomeState.SATISFIED)
            throw UnresolvedOutcome("OUTCOME_COMPENSATION_OPERATION_UNCONFIRMED")
        val event = eventsByNode[result.nodeId].orEmpty().singleOrNull()
            ?: throw UnresolvedOutcome("OUTCOME_COMPENSATION_INVOCATION")
        if (event.id != result.invocationId) throw UnresolvedOutcome("OUTCOME_COMPENSATION_NOT_REACHED")
        return Step(operations.getValue(id), result, event, effects(result))
    }

    fun evaluate(pair: CompensationRequirement): CompensationResult {
        val used = linkedSetOf<String>()
        val reached = mutableListOf<String>()
        fun result(state: OperationOutcomeState, code: String) =
            CompensationResult(pair.id, state, code, reached.toList(), used.toList())
        try {
            if (trace == null) throw UnresolvedOutcome("OUTCOME_RUN_UNCONFIRMED")
            val change = step(pair.change)
            val undo = step(pair.undo)
            val baseline = pair.baseline?.let(::step)
            val verification = pair.verification?.let(::step)
            val ordered = listOfNotNull(baseline, change, undo, verification)
            reached += ordered.map { it.invocation.id }
            val address = requireNotNull(change.result.resource)
            if (ordered.any { it.result.resource != address || it.result.instanceId != change.result.instanceId })
                throw Violation("OUTCOME_COMPENSATION_IDENTITY")
            if (ordered.zipWithNext().any { (a, b) ->
                    !trace.precedes(a.invocation.id, b.invocation.id)
                }) throw Violation("OUTCOME_COMPENSATION_ORDER")

            if (pair.recovery != null) {
                val recovery = recoveries.single { it.id == pair.recovery }
                val record = recovery.observation
                if (recovery.state != OperationOutcomeState.SATISFIED || record == null)
                    throw UnresolvedOutcome("OUTCOME_COMPENSATION_RECOVERY_UNCONFIRMED")
                val region = requireNotNull(contract.execution).recoveries.single { it.id == pair.recovery }
                if (region.protected.none { inspector.select(it).id.value == change.invocation.nodeId } ||
                    undo.invocation.id !in record.handlerInvocationIds ||
                    verification != null && verification.invocation.id !in record.handlerInvocationIds)
                    throw Violation("OUTCOME_COMPENSATION_REGION")
            } else if (undo.invocation.causedBy != null || change.invocation.status == ObservationStatus.FAILED)
                throw UnresolvedOutcome("OUTCOME_COMPENSATION_RECOVERY_REQUIRED")

            // No other change to the same address may be hidden in the window,
            // including another parameter on a purportedly read-only task.
            val start = positions.getValue(ordered.first().invocation.id)
            val active = events.drop(start).map { it.nodeId }.toSet()
            for (other in results) {
                if (other.nodeId !in active || other.resource != address ||
                    other.id == pair.change || other.id == pair.undo) continue
                if (effects(other).any { it != EffectOperation.READ })
                    throw Violation("OUTCOME_COMPENSATION_INTERFERENCE")
            }

            fun snapshot(call: Step, presence: ResourceState): OperationObservation {
                val claim = inspector.observation(ObservationKind.STATE, call.invocation.nodeId, address,
                    call.operation.maxAgeSeconds, used, call.invocation.id,
                    call.operation.resource.takeIf { contract.formatVersion == 3 })
                if (claim.status != ObservationStatus.SUCCEEDED)
                    throw UnresolvedOutcome("OUTCOME_COMPENSATION_STATE_UNKNOWN")
                if (claim.presence == null) throw UnresolvedOutcome("OUTCOME_COMPENSATION_PRESENCE_MISSING")
                if (claim.presence != presence) throw Violation("OUTCOME_COMPENSATION_PRESENCE")
                return claim
            }

            when (pair.kind) {
                CompensationKind.RESTORE -> {
                    val before = requireNotNull(baseline)
                    val after = requireNotNull(verification)
                    val modifies = setOf(EffectOperation.UPDATE, EffectOperation.UPSERT)
                    if (before.effects != setOf(EffectOperation.READ) || after.effects != setOf(EffectOperation.READ) ||
                        listOf(change, undo).any { call -> call.effects.none { it in modifies } ||
                            call.effects.any { it !in modifies && it != EffectOperation.READ } })
                        throw Violation("OUTCOME_COMPENSATION_EFFECT")
                    val original = snapshot(before, ResourceState.PRESENT)
                    val restored = snapshot(after, ResourceState.PRESENT)
                    val sampled = Instant.parse(original.observedAt)
                    if (sampled < Instant.parse(before.invocation.completedAt) || sampled > Instant.parse(change.invocation.startedAt) ||
                        Instant.parse(restored.observedAt) < Instant.parse(trace.observation.completedAt))
                        throw UnresolvedOutcome("OUTCOME_COMPENSATION_STATE_TIME")
                    for (field in pair.facts) {
                        val left = original.facts[field] ?: throw UnresolvedOutcome("OUTCOME_COMPENSATION_FACT_MISSING")
                        val right = restored.facts[field] ?: throw UnresolvedOutcome("OUTCOME_COMPENSATION_FACT_MISSING")
                        if (!equalFact(left, right)) throw Violation("OUTCOME_COMPENSATION_NOT_RESTORED")
                    }
                }
                CompensationKind.REMOVE_CREATED -> {
                    if (change.result.creatorInvocationId != change.invocation.id ||
                        change.invocation.status != ObservationStatus.SUCCEEDED ||
                        change.effects.none { it == EffectOperation.CREATE || it == EffectOperation.UPSERT } ||
                        undo.effects != setOf(EffectOperation.DELETE))
                        throw Violation("OUTCOME_COMPENSATION_EFFECT")
                    val removed = snapshot(undo, ResourceState.ABSENT)
                    if (Instant.parse(removed.observedAt) < Instant.parse(trace.observation.completedAt))
                        throw UnresolvedOutcome("OUTCOME_COMPENSATION_STATE_TIME")
                }
            }
            return result(OperationOutcomeState.SATISFIED, "OUTCOME_COMPENSATION_CONFIRMED")
        } catch (failure: Violation) {
            return result(OperationOutcomeState.VIOLATED, failure.code)
        } catch (missing: UnresolvedOutcome) {
            return result(OperationOutcomeState.UNRESOLVED, missing.code)
        }
    }
}
