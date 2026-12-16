// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.generators.manifest

import org.flowlang.capabilities.CompatibilityReport
import org.flowlang.capabilities.TargetProjectionRule
import org.flowlang.compiler.AuthorizedTaskIndex
import org.flowlang.effects.SemanticEffect
import org.flowlang.effects.canonicalObservationValue
import org.flowlang.planner.ApprovalNode
import org.flowlang.planner.ConditionNode
import org.flowlang.planner.ControlNode
import org.flowlang.planner.DataOpNode
import org.flowlang.planner.ExpressionRenderer
import org.flowlang.planner.ExecutionPlan
import org.flowlang.planner.LoopNode
import org.flowlang.planner.MatchPlanNode
import org.flowlang.planner.ParallelGroupNode
import org.flowlang.planner.PlanInput
import org.flowlang.planner.PlanNode
import org.flowlang.planner.PlanTrigger
import org.flowlang.planner.RetryGroupNode
import org.flowlang.planner.TaskNode
import org.flowlang.planner.TryPlanNode
import org.flowlang.standard.FlowStandardVersions

enum class TargetMaterializationStatus {
    NATIVE,
    NOTES_PROJECTED,
    ADAPTER_REQUIRED,
    DECLARATIVE_ONLY,
    SEMANTIC_ONLY,
    UNSUPPORTED,
    BLOCKED
}

internal fun PlanInput.toTargetInput(): TargetInput = TargetInput(name, type, required, defaultValue, choices)

internal fun PlanTrigger.toTargetTrigger(): TargetTrigger = TargetTrigger(
    id = id,
    type = type,
    workflows = workflows,
    scheduleKind = schedule?.kind,
    scheduleExpression = schedule?.expression,
    timezone = schedule?.timezone,
    event = event,
    params = params
)

internal fun baseMetadata(plan: ExecutionPlan, generator: String): Map<String, String> = mapOf(
    "sourcePlanVersion" to plan.planVersion,
    "generator" to generator,
    "standardVersion" to FlowStandardVersions.FLOW_STANDARD_VERSION,
    "projectionModel" to "notes-driven-materialization",
    "dependencyContinuityModel" to "explicit",
    "dependencyRelationCount" to plan.dependencyRelations.size.toString(),
    "continuityBlockerCount" to plan.dependencyRelations.count { it.blocking }.toString()
)

internal fun CompatibilityReport.toMappingNotes(targetName: String): List<TargetMappingNote> = issues.map {
    TargetMappingNote(
        level = it.level.name.lowercase(),
        target = targetName,
        nodeId = it.nodeId,
        feature = it.feature,
        message = it.message
    )
}

/**
 * Target-neutral structural lowering. It preserves plan structure and asks the
 * selected provider catalog for explicit structural evidence. Native child actions
 * never make an unresolved parent condition, loop, branch, retry or error boundary
 * executable by accident.
 */
internal fun PlanNode.toTargetSteps(
    authorization: AuthorizedTaskIndex,
    targetName: String = "notes-driven",
    projectionRules: List<TargetProjectionRule> = emptyList(),
    nativeProjections: TargetNativeProjectionCatalog = TargetNativeProjectionCatalog.empty(targetName)
): List<TargetStep> = when (this) {
    is TaskNode -> listOf(toTargetStep(authorization, targetName, projectionRules, nativeProjections))
    is ConditionNode -> {
        val out = mutableListOf<TargetStep>()
        if (then.isNotEmpty()) {
            val stepId = sanitizeId("${id}_then")
            val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.CONDITION, stepId)
            out += TargetStep(
                id = stepId,
                name = "$id then",
                type = TargetStructuralProjectionKind.CONDITION.stepType,
                params = mapOf("condition" to condition),
                children = then.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
                materialization = structural.materialization,
                rendererPayload = structural.rendererPayload,
                metadata = mapOf("sourceNodeKind" to kind, "branch" to "then")
            )
        }
        if (otherwise.isNotEmpty()) {
            val stepId = sanitizeId("${id}_else")
            val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.CONDITION, stepId)
            out += TargetStep(
                id = stepId,
                name = "$id else",
                type = TargetStructuralProjectionKind.CONDITION.stepType,
                params = mapOf("condition" to "not ($condition)"),
                children = otherwise.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
                materialization = structural.materialization,
                rendererPayload = structural.rendererPayload,
                metadata = mapOf("sourceNodeKind" to kind, "branch" to "else")
            )
        }
        out
    }
    is LoopNode -> {
        val stepId = sanitizeId(id)
        val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.LOOP, stepId)
        listOf(TargetStep(
            id = stepId,
            name = id,
            type = TargetStructuralProjectionKind.LOOP.stepType,
            params = mapOf("item" to item, "source" to source),
            children = body.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
            materialization = structural.materialization,
            rendererPayload = structural.rendererPayload,
            metadata = mapOf("sourceNodeKind" to kind)
        ))
    }
    is ParallelGroupNode -> {
        val stepId = sanitizeId(id)
        val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.PARALLEL, stepId)
        listOf(TargetStep(
            id = stepId,
            name = id,
            type = TargetStructuralProjectionKind.PARALLEL.stepType,
            children = branches.mapIndexed { index, branch ->
                TargetStep(
                    id = sanitizeId(TargetProjectionIdentityChecks.branchId(id, index)),
                    name = branch.name ?: "branch-${index + 1}",
                    type = "parallel-branch",
                    children = branch.steps.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
                    metadata = mapOf("sourceNodeKind" to "ParallelBranch", "branchIndex" to index.toString()) +
                        (branch.name?.let { mapOf("branchName" to it) } ?: emptyMap())
                )
            },
            materialization = structural.materialization,
            rendererPayload = structural.rendererPayload,
            metadata = mapOf("sourceNodeKind" to kind, "failFast" to failFast.toString(), "branchCount" to branches.size.toString())
        ))
    }
    is MatchPlanNode -> {
        val stepId = sanitizeId(id)
        val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.MATCH, stepId)
        listOf(TargetStep(
            id = stepId,
            name = id,
            type = TargetStructuralProjectionKind.MATCH.stepType,
            params = mapOf("source" to source),
            children = cases.mapIndexed { index, case ->
                TargetStep(
                    id = sanitizeId(TargetProjectionIdentityChecks.matchCaseId(id, index)),
                    name = "$id case ${index + 1}",
                    type = "match-case",
                    params = mapOf("condition" to case.condition),
                    children = case.steps.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
                    metadata = mapOf("caseIndex" to index.toString())
                )
            } + listOf(
                TargetStep(
                    id = sanitizeId(TargetProjectionIdentityChecks.matchErrorId(id)),
                    name = "$id error",
                    type = "match-error",
                    children = errorCase.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) }
                ),
                TargetStep(
                    id = sanitizeId(TargetProjectionIdentityChecks.matchDefaultId(id)),
                    name = "$id default",
                    type = "match-default",
                    children = defaultSteps.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) }
                )
            ),
            materialization = structural.materialization,
            rendererPayload = structural.rendererPayload,
            metadata = mapOf("sourceNodeKind" to kind, "caseCount" to cases.size.toString())
        ))
    }
    is RetryGroupNode -> {
        val stepId = sanitizeId(id)
        val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.RETRY, stepId)
        listOf(TargetStep(
            id = stepId,
            name = id,
            type = TargetStructuralProjectionKind.RETRY.stepType,
            params = mapOf("max" to max.toString(), "delay" to delay, "backoff" to backoff),
            children = body.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
            materialization = structural.materialization,
            rendererPayload = structural.rendererPayload,
            metadata = mapOf("sourceNodeKind" to kind)
        ))
    }
    is TryPlanNode -> {
        val bodyStep = TargetStep(
            id = sanitizeId("${id}_body"),
            name = "$id body",
            type = "try-body",
            children = body.flatMap { it.toTargetSteps(authorization, targetName, projectionRules, nativeProjections) },
            metadata = mapOf("sourceNodeKind" to kind, "tryRole" to "body")
        )
        val handlerStep = TargetStep(
            id = sanitizeId("${id}_handler"),
            name = "$id error handler",
            type = "error-handler",
            children = errorHandler.flatMapIndexed { index, node ->
                val lowered = node.toTargetSteps(authorization, targetName, projectionRules, nativeProjections)
                val transfer = node is ControlNode && node.kind == "RethrowCaughtFailure" &&
                    node.detail == null && index == errorHandler.lastIndex && index > 0
                val payload = if (transfer) nativeProjections.compileCaughtFailureRethrow() else null
                if (payload == null) lowered else listOf(lowered.single().copy(
                    type = "rethrow-caught-failure",
                    materialization = TargetMaterialization.native("errorHandlers.finally",
                        "This provider preserves the error caught by the enclosing local handler."),
                    rendererPayload = payload
                ))
            },
            metadata = mapOf("sourceNodeKind" to kind, "tryRole" to "errorHandler")
        )
        val stepId = sanitizeId(id)
        val structural = nativeProjections.resolveStructure(TargetStructuralProjectionKind.ERROR_BOUNDARY, stepId)
        listOf(TargetStep(
            id = stepId,
            name = id,
            type = TargetStructuralProjectionKind.ERROR_BOUNDARY.stepType,
            children = listOf(bodyStep, handlerStep),
            materialization = structural.materialization,
            rendererPayload = structural.rendererPayload,
            metadata = mapOf("sourceNodeKind" to kind, "errorHandlerCount" to errorHandler.size.toString())
        ))
    }
    is ApprovalNode -> {
        val capability = requiredCapabilities.singleOrNull { it.startsWith("approval.") }
            ?: "approval.${mode.lowercase()}"
        val payload = nativeProjections.compileApproval(this)
        val materialization = if (payload != null) {
            TargetMaterialization.native(
                capability,
                "Approval is backed by a provider-owned structured payload contract.",
                metadata = mapOf(
                    "materializationSource" to "provider-native-approval-contract",
                    "providerEvidence" to payload.evidenceReference
                )
            )
        } else {
            TargetMaterialization.adapterRequired(
                capability,
                "Target provider '$targetName' does not declare a native approval payload contract.",
                requirements = mapOf("providerCapability" to capability)
            )
        }
        listOf(TargetStep(
            id = sanitizeId(id),
            name = id,
            type = "approval",
            dependsOn = dependsOn.map(::sanitizeId),
            params = mapOf("mode" to mode) + (message?.let { mapOf("message" to it) } ?: emptyMap()),
            materialization = materialization,
            rendererPayload = payload,
            metadata = mapOf(
                "sourceNodeKind" to kind,
                "resultName" to (resultName ?: ""),
                "approvalCapability" to capability
            ).filterValues { it.isNotBlank() }
        ))
    }
    is DataOpNode -> listOf(TargetStep(
        id = sanitizeId(id),
        name = id,
        type = kind.lowercase(),
        params = mapOf(
            "target" to (target ?: ""),
            "detail" to (detail ?: "")
        ).filterValues { it.isNotBlank() }.mapValues { (_, value) -> normalizeTargetParam(value) },
        mappingNotes = listOf(TargetMappingNote(
            "warning",
            "all",
            id,
            "dataop.not-materialised",
            "Flow ${kind.lowercase()} is a Flow-layer data operation and is not materialised by this projection; downstream steps must not depend on its result at runtime without notes-driven materialization."
        )),
        materialization = TargetMaterialization.semanticOnly(
            "Flow-layer data operation is not materialized as target execution.",
            "data.${kind.lowercase()}"
        ),
        metadata = mapOf("sourceNodeKind" to kind)
    ))
    is ControlNode -> listOf(TargetStep(
        id = sanitizeId(id),
        name = id,
        type = kind.lowercase(),
        params = mapOf("detail" to (detail ?: ""))
            .filterValues { it.isNotBlank() }
            .mapValues { (_, value) -> normalizeTargetParam(value) },
        materialization = TargetMaterialization.semanticOnly(
            "Control node is represented structurally and has no executable command."
        ),
        metadata = mapOf("sourceNodeKind" to kind)
    ))
}

internal fun TaskNode.toTargetStep(
    authorization: AuthorizedTaskIndex,
    targetName: String = "notes-driven",
    projectionRules: List<TargetProjectionRule> = emptyList(),
    nativeProjections: TargetNativeProjectionCatalog = TargetNativeProjectionCatalog.empty(targetName)
): TargetStep {
    val resolution = TargetMaterializationResolver.resolve(
        authorization,
        this,
        targetName,
        projectionRules,
        nativeProjections
    )
    return TargetStep(
        id = sanitizeId(id),
        name = id,
        type = "action",
        module = module,
        action = action,
        target = target,
        materialization = resolution.materialization,
        rendererPayload = resolution.rendererPayload,
        dependsOn = dependsOn.map(::sanitizeId),
        params = params.mapValues { (_, value) -> normalizeTargetParam(value) },
        mappingNotes = listOf(resolution.mappingNote(targetName, id)),
        metadata = mapOf(
            "sourceTask" to id,
            "sourceNodeKind" to kind,
            "resultName" to (resultName ?: ""),
            "destructive" to destructive.toString(),
            "safety" to (safety ?: "")
        ).filterValues { it.isNotBlank() } +
            effectModel.map(SemanticEffect::canonicalObservationValue)
                .distinct()
                .sorted()
                .mapIndexed { index, value -> "semanticEffect.$index" to value }
                .toMap() +
            materializationMetadata(resolution)
    )
}

private fun materializationMetadata(resolution: TargetMaterializationResolution): Map<String, String> = mapOf(
    // Keep the historical wire key until a versioned Target Manifest migration exists.
    "semanticGraph" to resolution.obligationGraph.graphId,
    "semanticNode" to resolution.negotiation.decisions.single().nodeId,
    "materializationNegotiation" to resolution.negotiation.negotiationId,
    "projectionPlan" to resolution.projectionPlan.planId,
    "projectionArtifact" to resolution.artifact.artifactId,
    "projectionArtifactKind" to resolution.artifact.kind.name
)

internal fun emptyProjectionStep(flowName: String): TargetStep = TargetStep(
    id = sanitizeId("${flowName}_projection"),
    name = "$flowName projection",
    type = "projection",
    materialization = TargetMaterialization.semanticOnly("Empty flow projection has no executable target work.")
)

internal fun combineConditions(a: String?, b: String): String =
    if (a.isNullOrBlank()) b else "($a) and ($b)"

internal fun mapOfNotNull(vararg pairs: Pair<String, String?>): Map<String, String> = pairs
    .mapNotNull { (key, value) -> value?.takeIf { it.isNotBlank() }?.let { key to value } }
    .toMap()

private fun normalizeTargetParam(value: String): String {
    val unquoted = unquote(value)
    val exactInterpolation = Regex("""\$\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)}""")
        .matchEntire(unquoted)
    return exactInterpolation?.groupValues?.get(1) ?: unquoted
}

internal fun sanitizeId(value: String): String = value.lowercase()
    .replace(Regex("[^a-z0-9_-]+"), "-")
    .trim('-')
    .ifBlank { "flow-job" }

internal fun unquote(value: String): String {
    val normalized = value.trim()
    return if (normalized.length >= 2 && normalized.first() == '"' && normalized.last() == '"') {
        ExpressionRenderer.decodeStringContent(normalized.substring(1, normalized.length - 1))
    } else {
        normalized
    }
}
