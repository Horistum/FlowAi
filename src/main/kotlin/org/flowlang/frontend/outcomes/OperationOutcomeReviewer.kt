// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import org.flowlang.compiler.*
import org.flowlang.effects.EffectOperation

/** Assesses caller-owned postconditions. Does not execute or authorize a workflow or modify its graph. */
object OperationOutcomeReviewer {
    fun evaluate(unit: CompilationUnit, requirements: CapturedOutcomeInput<OperationOutcomeRequirements>,
                 observations: CapturedOutcomeInput<OperationObservationBundle>? = null,
                 trust: CapturedOutcomeInput<OperationObservationTrust>? = null,
                 evaluatedAt: Instant = Instant.now()): OperationOutcomeReview {
        unit.authorization.requireIntegrity()
        val contract = requirements.document()
        if (contract.graphDigest != unit.graphDigest.value) throw OutcomeInputException("OUTCOME_GRAPH_MISMATCH")
        val workflow = unit.graph.workflows.singleOrNull()
        if (contract.execution != null && workflow != null && contract.execution.workflow != workflow.name)
            throw OutcomeInputException("OUTCOME_WORKFLOW_MISMATCH")
        if (evaluatedAt < Instant.parse(contract.startedAt)) throw OutcomeInputException("OUTCOME_INVALID_EVALUATION_TIME")
        require(observations == null || trust != null) { "Observations require caller-owned trust." }
        if (contract.formatVersion >= 2) return AttemptOutcomeReviewer.evaluate(unit, requirements, observations, trust, evaluatedAt)
        val graph = unit.graph
        val resources = contract.resources.associateBy { it.id }
        val diagnostics = mutableListOf<String>()
        val ledger = try {
            if (observations == null) emptyList() else OperationObservationAuthentication.verify(
                observations.document(), requireNotNull(trust).document(), contract, requirements.source.sha256, graph, evaluatedAt)
        } catch (failure: UnresolvedOutcome) {
            diagnostics += failure.code
            emptyList()
        }
        val inspector = ResourceInspector(graph, ledger, evaluatedAt)
        val review = ResourceEffectReview.forHistorical(unit, inspector)
        val results = contract.operations.map { operation ->
            val resource = resources.getValue(operation.resource)
            val expectedIdentity = requireNotNull(resource.identity)
            var node: CanonicalTaskNode? = null
            val used = linkedSetOf<String>()
            try {
                node = inspector.select(operation.selector)
                if (diagnostics.isNotEmpty()) throw UnresolvedOutcome(diagnostics.single())
                if (node.semantics.effects.any { it.resourceBinding?.preservesAs != null })
                    throw UnresolvedOutcome("OUTCOME_PRESERVATION_REQUIRES_TRACE")
                fun resolve(operand: ResourceOperand) = inspector.resource(operand, operation, used)
                val identity = resolve(review.operand(node, operation))
                if (identity != expectedIdentity) throw Violation("OUTCOME_RESOURCE_MISMATCH")
                val effects = review.effectsAt(node, operation, expectedIdentity, ::resolve)
                val changes = effects.any { it.operation != EffectOperation.READ }
                if (resource.disposition == ResourceDisposition.SHARED && changes) throw Violation("OUTCOME_SHARED_RESOURCE_CHANGE")
                val result = inspector.observation(ObservationKind.RESULT, node.id.value, expectedIdentity, operation.maxAgeSeconds, used)
                when (result.status) {
                    ObservationStatus.FAILED -> throw Violation("OUTCOME_OPERATION_FAILED")
                    ObservationStatus.UNKNOWN -> throw UnresolvedOutcome("OUTCOME_OPERATION_UNKNOWN")
                    ObservationStatus.SUCCEEDED -> Unit
                }
                if (ledger.any { it.id in used && it.kind == ObservationKind.BINDING &&
                    Instant.parse(it.observedAt) > Instant.parse(result.observedAt) })
                    throw UnresolvedOutcome("OUTCOME_BINDING_AFTER_RESULT")
                if (resource.disposition == ResourceDisposition.MANAGED && changes) {
                    val ownership = inspector.observation(ObservationKind.OWNERSHIP, node.id.value, expectedIdentity, operation.maxAgeSeconds, used)
                    if (ownership.status != ObservationStatus.SUCCEEDED) throw UnresolvedOutcome("OUTCOME_OWNERSHIP_UNKNOWN")
                    if (ownership.owner != resource.owner) throw Violation("OUTCOME_OWNER_MISMATCH")
                    if (Instant.parse(ownership.observedAt) > Instant.parse(result.observedAt))
                        throw UnresolvedOutcome("OUTCOME_OWNERSHIP_AFTER_RESULT")
                }
                if (resource.disposition == ResourceDisposition.CREATED_IN_RUN) {
                    val creator = inspector.select(requireNotNull(resource.creator))
                    // A creator must itself be in the reviewed contract for this exact resource.
                    val declarations = contract.operations.filter { it.resource == resource.id && inspector.select(it.selector).id == creator.id }
                    if (declarations.isEmpty()) throw UnresolvedOutcome("OUTCOME_CREATOR_NOT_COVERED")
                    review.checkCreator(creator, declarations)
                    for (declaration in declarations) {
                        if (inspector.resource(review.operand(creator, declaration), declaration, used) != expectedIdentity)
                            throw Violation("OUTCOME_CREATOR_RESOURCE_MISMATCH")
                    }
                    val creation = inspector.observation(ObservationKind.CREATION, creator.id.value, expectedIdentity, operation.maxAgeSeconds, used)
                    if (creation.status != ObservationStatus.SUCCEEDED) throw UnresolvedOutcome("OUTCOME_CREATION_UNKNOWN")
                    if (creation.created != true) throw Violation("OUTCOME_RESOURCE_NOT_CREATED")
                    if (Instant.parse(creation.observedAt) > Instant.parse(result.observedAt)) {
                        if (effects.any { it.operation == EffectOperation.DELETE })
                            throw UnresolvedOutcome("OUTCOME_CREATION_AFTER_REMOVAL")
                        if (effects.any { it.resourceBinding != null } || creator.semantics.effects.any { it.resourceBinding != null })
                            throw UnresolvedOutcome("OUTCOME_CREATION_AFTER_CONSUMPTION")
                    }
                }
                val state = inspector.observation(ObservationKind.STATE, node.id.value, expectedIdentity, operation.maxAgeSeconds, used)
                if (state.status != ObservationStatus.SUCCEEDED) throw UnresolvedOutcome("OUTCOME_STATE_UNKNOWN")
                if (Instant.parse(state.observedAt) < Instant.parse(result.observedAt)) throw UnresolvedOutcome("OUTCOME_STATE_BEFORE_RESULT")
                for ((fact, expected) in operation.postconditions) {
                    val observed = state.facts[fact] ?: throw UnresolvedOutcome("OUTCOME_FACT_MISSING")
                    if (!equalFact(expected, observed)) throw Violation("OUTCOME_POSTCONDITION_FAILED")
                }
                OperationOutcomeResult(operation.id, node.id.value, expectedIdentity, OperationOutcomeState.SATISFIED, "OUTCOME_SATISFIED", used.toList())
            } catch (failure: Violation) {
                OperationOutcomeResult(operation.id, node?.id?.value, expectedIdentity, OperationOutcomeState.VIOLATED, failure.code, used.toList())
            } catch (failure: UnresolvedOutcome) {
                OperationOutcomeResult(operation.id, node?.id?.value, expectedIdentity, OperationOutcomeState.UNRESOLVED, failure.code, used.toList())
            }
        }
        // A declared subset cannot hide another destructive operation in this accepted graph.
        diagnostics += review.coverage(graph, contract, results)
        val covered = results.mapNotNull { it.nodeId }.toSet()
        if (graph.nodes.any { node -> (node.semantics.safety.destructive || node.semantics.effects.any { it.operation == EffectOperation.DELETE }) &&
                node.id.value !in covered }) diagnostics += "OUTCOME_UNCOVERED_DESTRUCTIVE_OPERATION"
        val state = when {
            results.any { it.state == OperationOutcomeState.VIOLATED } -> OperationOutcomeState.VIOLATED
            diagnostics.isNotEmpty() || results.any { it.state == OperationOutcomeState.UNRESOLVED } -> OperationOutcomeState.UNRESOLVED
            else -> OperationOutcomeState.SATISFIED
        }
        unit.authorization.requireIntegrity()
        return OperationOutcomeReview(state = state, graphDigest = unit.graphDigest.value, compilationSource = unit.source,
            runId = contract.runId, evaluatedAt = evaluatedAt.toString(), requirementsSource = requirements.source,
            observationsSource = observations?.source, trustSource = trust?.source, results = results, diagnostics = diagnostics)
    }
}
