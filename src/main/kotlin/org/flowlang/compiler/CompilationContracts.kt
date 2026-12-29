// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.compiler

import java.security.MessageDigest
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.AiIntentResponse
import org.flowlang.ai.normalization.IntentProposalDecision
import org.flowlang.ai.normalization.IntentProposalReviewEvidence
import org.flowlang.ast.FlowDocument
import org.flowlang.core.FlowAvailabilityAnalysis
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.IntentValidationReport
import org.flowlang.modules.ModuleCatalogIndex
import org.flowlang.modules.SchemaField
import org.flowlang.modules.SchemaType
import org.flowlang.planner.CanonicalExecutionPlan
import org.flowlang.planner.ExecutionPlan
import org.flowlang.planner.FlowPlanningResult
import org.flowlang.planner.ExecutionProgramPlanningResult
import org.flowlang.planner.MultipleWorkflowCompatibilityViewException
import org.flowlang.planner.WorkflowExecutionPlanSet
import org.flowlang.validator.ValidationReport

/** Authored representation accepted by the shared compiler boundary. */
enum class CompilationFrontend {
    FLOW_SOURCE,
    INTENT_YAML,
    REVIEWED_AI_PROPOSAL
}

/** Immutable provenance for the exact source bytes accepted by a frontend. */
data class CompilationSource(
    val frontend: CompilationFrontend,
    val identity: String,
    val sourceName: String,
    val mediaType: String,
    val sha256: String,
    val byteCount: Long
) {
    init {
        require(identity.isNotBlank()) { "Compilation source identity must not be blank." }
        require(sourceName.isNotBlank()) { "Compilation source name must not be blank." }
        require(mediaType.isNotBlank()) { "Compilation source media type must not be blank." }
        require(SHA_256.matches(sha256)) { "Compilation source digest must be lowercase SHA-256 text." }
        require(byteCount >= 0) { "Compilation source byte count must not be negative." }
    }

    companion object {
        private val SHA_256 = Regex("[0-9a-f]{64}")

        fun fromBytes(
            frontend: CompilationFrontend,
            identity: String,
            bytes: ByteArray,
            sourceName: String = identity,
            mediaType: String = defaultMediaType(frontend)
        ): CompilationSource = CompilationSource(
            frontend = frontend,
            identity = identity,
            sourceName = sourceName,
            mediaType = mediaType,
            sha256 = MessageDigest.getInstance("SHA-256")
                .digest(bytes)
                .joinToString("") { byte -> (byte.toInt() and 0xff).toString(16).padStart(2, '0') },
            byteCount = bytes.size.toLong()
        )

        private fun defaultMediaType(frontend: CompilationFrontend): String = when (frontend) {
            CompilationFrontend.FLOW_SOURCE -> "text/x-flow"
            CompilationFrontend.INTENT_YAML -> "application/vnd.flow.intent+yaml"
            CompilationFrontend.REVIEWED_AI_PROPOSAL -> "application/vnd.flow.intent-proposal+json"
        }
    }
}

/**
 * Parsed, target-neutral requests accepted across the frontend/compiler module boundary.
 * Constructing a request conveys no authorization: compile always validates its meaning.
 */
sealed interface CompilationInput {
    val source: CompilationSource
}

data class FlowSourceCompilationInput(
    override val source: CompilationSource,
    val ast: FlowDocument
) : CompilationInput {
    init {
        require(source.frontend == CompilationFrontend.FLOW_SOURCE) {
            "Flow Source input requires FLOW_SOURCE provenance, found ${source.frontend}."
        }
    }
}

data class IntentCompilationInput(
    override val source: CompilationSource,
    val intent: IntentDocument
) : CompilationInput {
    init {
        require(source.frontend == CompilationFrontend.INTENT_YAML) {
            "Intent YAML input requires INTENT_YAML provenance, found ${source.frontend}."
        }
    }
}

data class ReviewedAiProposalCompilationInput(
    override val source: CompilationSource,
    val providerId: String,
    val request: AiIntentRequest,
    val response: AiIntentResponse
) : CompilationInput {
    init {
        require(source.frontend == CompilationFrontend.REVIEWED_AI_PROPOSAL) {
            "Reviewed AI proposal input requires REVIEWED_AI_PROPOSAL provenance, found ${source.frontend}."
        }
        require(providerId.isNotBlank()) { "Reviewed AI proposal provider id must not be blank." }
        require(request.userText.isNotBlank()) { "Reviewed AI proposal request text must not be blank." }
    }
}

sealed interface FrontendCompilationEvidence {
    val source: CompilationSource
}

data class FlowSourceCompilationEvidence(
    override val source: CompilationSource
) : FrontendCompilationEvidence {
    init {
        require(source.frontend == CompilationFrontend.FLOW_SOURCE) {
            "Flow Source evidence requires FLOW_SOURCE provenance."
        }
    }
}

sealed interface IntentCompilationEvidence : FrontendCompilationEvidence {
    val intent: IntentDocument
    val validation: IntentValidationReport
}

data class IntentFrontendCompilationEvidence(
    override val source: CompilationSource,
    override val intent: IntentDocument,
    override val validation: IntentValidationReport
) : IntentCompilationEvidence {
    init {
        require(source.frontend == CompilationFrontend.INTENT_YAML) {
            "Intent YAML evidence requires INTENT_YAML provenance."
        }
        require(validation.valid) { "Accepted Intent YAML evidence must contain a valid Intent report." }
    }
}

data class ReviewedAiProposalCompilationEvidence(
    override val source: CompilationSource,
    val providerId: String,
    val request: AiIntentRequest,
    val response: AiIntentResponse,
    val review: IntentProposalReviewEvidence,
    override val validation: IntentValidationReport
) : IntentCompilationEvidence {
    override val intent: IntentDocument get() = response.normalizedIntent

    init {
        require(source.frontend == CompilationFrontend.REVIEWED_AI_PROPOSAL) {
            "Reviewed AI proposal evidence requires REVIEWED_AI_PROPOSAL provenance."
        }
        require(providerId.isNotBlank()) { "Reviewed AI proposal evidence must name its provider." }
        require(request.userText.isNotBlank()) { "Reviewed AI proposal evidence must retain its request text." }
        require(review.accepted && review.decision is IntentProposalDecision.Accepted) {
            "Accepted compilation cannot carry rejected AI proposal review evidence."
        }
        require(review.intent == intent) {
            "AI proposal review evidence does not describe the normalized intent being compiled."
        }
        require(review.validation == validation) {
            "AI proposal review and shared compiler validation reports differ."
        }
        require(validation.valid) { "Accepted reviewed AI proposal evidence must contain a valid Intent report." }
    }
}

enum class CompilationStage {
    INTENT_VALIDATION,
    INTENT_LOWERING,
    FLOW_VALIDATION,
    PLANNING,
    CANONICALIZATION,
    PROPOSAL_REVIEW
}

enum class CompilationDiagnosticSeverity {
    ERROR,
    WARNING;

    companion object {
        fun fromWire(level: String): CompilationDiagnosticSeverity = when (level.lowercase()) {
            "error" -> ERROR
            "warning" -> WARNING
            else -> error("Unknown compilation diagnostic severity '$level'.")
        }
    }
}

data class CompilationDiagnostic(
    val code: String,
    val message: String,
    val severity: CompilationDiagnosticSeverity = CompilationDiagnosticSeverity.ERROR
) {
    init {
        require(code.isNotBlank()) { "Compilation diagnostic code must not be blank." }
        require(message.isNotBlank()) { "Compilation diagnostic message must not be blank." }
    }
}

data class CompilationRejection(
    val source: CompilationSource,
    val stage: CompilationStage,
    val diagnostics: List<CompilationDiagnostic>,
    val intent: IntentDocument? = null,
    val intentValidation: IntentValidationReport? = null,
    val ast: FlowDocument? = null,
    val flowValidation: ValidationReport? = null,
    val proposal: AiIntentResponse? = null,
    val proposalReview: IntentProposalReviewEvidence? = null
) {
    init {
        require(diagnostics.isNotEmpty()) { "Rejected compilation must expose at least one diagnostic." }
        require(diagnostics.any { it.severity == CompilationDiagnosticSeverity.ERROR }) {
            "Rejected compilation must expose at least one error diagnostic."
        }
        when (source.frontend) {
            CompilationFrontend.REVIEWED_AI_PROPOSAL -> {
                require(proposal != null && proposalReview != null && intent != null && intentValidation != null) {
                    "Reviewed AI proposal rejection must retain proposal, review, Intent and validation evidence."
                }
                require(proposal.normalizedIntent == intent && proposalReview.intent == intent) {
                    "AI proposal rejection evidence must describe the rejected intent exactly."
                }
            }
            CompilationFrontend.FLOW_SOURCE,
            CompilationFrontend.INTENT_YAML -> require(proposal == null && proposalReview == null) {
                "Non-AI compilation rejection cannot carry AI proposal-review evidence."
            }
        }
    }
}

/** The field declaration as seen by this compilation. Defaults and provider objects stay private. */
data class CompiledField(val type: SchemaType, val required: Boolean, val sensitive: Boolean)

/**
 * Accepted compilation envelope after the graph-authority cutover.
 *
 * ExecutionPlan and CanonicalExecutionPlan remain public compatibility views,
 * but both are reconstructed from the exact validated CanonicalExecutionGraph
 * and its separate binding envelope. They cannot authorize projection on their own.
 */
data class CompiledWorkflow(
    val name: String,
    val ast: FlowDocument,
    val validation: ValidationReport
) {
    init {
        require(name.isNotBlank()) { "Compiled workflow name must not be blank." }
        require(validation.valid) { "Compiled workflow '$name' cannot carry failed Flow validation." }
    }
}

/**
 * Accepted compilation envelope after the graph-authority cutover.
 *
 * [workflowPlanSet] is the public multi-workflow projection. Legacy [ast],
 * [validation], [executionPlan] and [canonicalPlan] accessors remain exact
 * one-workflow compatibility views and refuse to choose or flatten a workflow.
 */
class CompilationUnit private constructor(
    val source: CompilationSource,
    val frontendEvidence: FrontendCompilationEvidence,
    val workflows: List<CompiledWorkflow>,
    val authorization: CompilationAuthorization,
    registry: ModuleCatalogIndex
) {
    // Copy only the signatures actually bound by this compilation. A later descriptor
    // reload, or a mutation of a caller-owned map, cannot change a reviewed value edge.
    private fun Map<String, SchemaField>.snapshot() = mapValues { (_, field) ->
        CompiledField(field.type, field.required, field.sensitive)
    }

    private class Signature(val inputs: Map<String, CompiledField>, val outputs: Map<String, CompiledField>)
    private val signatures = authorization.bindings.tasks.map { it.module to it.action }.distinct()
        .associateWith { (module, action) ->
            registry.findModule(module)?.actions?.get(action)?.let { Signature(it.input.snapshot(), it.output.snapshot()) }
        }

    fun inputField(module: String, action: String, name: String): CompiledField? =
        signatures[module to action]?.inputs?.get(name)

    fun outputField(module: String, action: String, name: String): CompiledField? =
        signatures[module to action]?.outputs?.get(name)

    val graph: CanonicalExecutionGraph get() = authorization.graph
    val graphDigest: CanonicalExecutionGraphDigest get() = authorization.graphDigest
    val validationBinding: CompilationValidationBinding get() = authorization.validationBinding
    val workflowPlanSet: WorkflowExecutionPlanSet get() = authorization.workflowPlanSet
    val ast: FlowDocument get() = requireSingleWorkflow("CompilationUnit.ast").ast
    val validation: ValidationReport get() = requireSingleWorkflow("CompilationUnit.validation").validation
    val executionPlan: ExecutionPlan get() = authorization.executionPlan
    val canonicalPlan: CanonicalExecutionPlan get() = authorization.canonicalPlan

    init {
        require(frontendEvidence.source == source) {
            "Frontend evidence provenance must match the compilation source exactly."
        }
        require(workflows.isNotEmpty()) { "CompilationUnit must contain at least one compiled workflow." }
        require(workflows.map { it.name }.toSet().size == workflows.size) {
            "CompilationUnit contains duplicate workflow names."
        }
        when (source.frontend) {
            CompilationFrontend.FLOW_SOURCE -> require(frontendEvidence is FlowSourceCompilationEvidence) {
                "FLOW_SOURCE compilation requires Flow Source evidence."
            }
            CompilationFrontend.INTENT_YAML -> require(frontendEvidence is IntentFrontendCompilationEvidence) {
                "INTENT_YAML compilation requires Intent YAML evidence."
            }
            CompilationFrontend.REVIEWED_AI_PROPOSAL -> {
                require(frontendEvidence is ReviewedAiProposalCompilationEvidence) {
                    "REVIEWED_AI_PROPOSAL compilation requires reviewed proposal evidence."
                }
                require(validationBinding.proposalReviewValid == true) {
                    "Reviewed AI proposal authorization must bind successful proposal review."
                }
            }
        }
        require(validationBinding.origin == CompilationAuthorizationOrigin.COMPILATION_UNIT) {
            "CompilationUnit must carry source-bound graph authorization."
        }
        require(validationBinding.sourceSha256 == source.sha256) {
            "Compilation authorization source digest does not match the captured frontend bytes."
        }
        val graphWorkflowNames = graph.workflows.map { it.name }.sorted()
        require(graphWorkflowNames == workflows.map { it.name }.sorted()) {
            "Compiled workflow evidence and canonical graph workflow ownership differ."
        }
        workflows.forEach { workflow ->
            val expectedFlowName = if (workflows.size == 1) graph.flowName else workflow.name
            require(workflow.ast.flow.name == expectedFlowName) {
                "Workflow '${workflow.name}' AST name '${workflow.ast.flow.name}' does not match '$expectedFlowName'."
            }
        }
        authorization.requireIntegrity()
    }

    private fun requireSingleWorkflow(operation: String): CompiledWorkflow {
        if (workflows.size != 1) {
            throw MultipleWorkflowCompatibilityViewException(operation, workflows.map { it.name })
        }
        return workflows.single()
    }

    fun requireIntentEvidence(): IntentFrontendCompilationEvidence =
        frontendEvidence as? IntentFrontendCompilationEvidence
            ?: error("Compilation source ${source.frontend} does not carry strict Intent YAML evidence.")

    fun requireIntentCompilationEvidence(): IntentCompilationEvidence =
        frontendEvidence as? IntentCompilationEvidence
            ?: error("Compilation source ${source.frontend} does not carry Intent compilation evidence.")

    fun requireReviewedAiProposalEvidence(): ReviewedAiProposalCompilationEvidence =
        frontendEvidence as? ReviewedAiProposalCompilationEvidence
            ?: error("Compilation source ${source.frontend} does not carry reviewed AI proposal evidence.")

    companion object {
        internal fun from(
            source: CompilationSource,
            registry: ModuleCatalogIndex,
            frontendEvidence: FrontendCompilationEvidence,
            ast: FlowDocument,
            validation: ValidationReport,
            planning: FlowPlanningResult,
            availability: FlowAvailabilityAnalysis
        ): CompilationUnit {
            val intentValidation = (frontendEvidence as? IntentCompilationEvidence)?.validation
            val proposalReview = (frontendEvidence as? ReviewedAiProposalCompilationEvidence)?.review
            val authorization = CanonicalExecutionGraphGate.authorizeCompilation(
                source = source,
                intentValidation = intentValidation,
                proposalReview = proposalReview,
                flowValidation = validation,
                planning = planning,
                availability = availability
            )
            val workflowName = authorization.workflowPlanSet.workflows.single().workflowName
            return CompilationUnit(
                source = source,
                registry = registry,
                frontendEvidence = frontendEvidence,
                workflows = listOf(CompiledWorkflow(workflowName, ast, validation)),
                authorization = authorization
            )
        }

        internal fun fromProgram(
            source: CompilationSource,
            registry: ModuleCatalogIndex,
            frontendEvidence: FrontendCompilationEvidence,
            workflows: List<CompiledWorkflow>,
            planning: ExecutionProgramPlanningResult
        ): CompilationUnit {
            require(workflows.all { it.validation.valid }) {
                "Program compilation cannot authorize a failed workflow validation."
            }
            val intentValidation = (frontendEvidence as? IntentCompilationEvidence)?.validation
            val proposalReview = (frontendEvidence as? ReviewedAiProposalCompilationEvidence)?.review
            val authorization = CanonicalExecutionGraphGate.authorizeCompilation(
                source = source,
                intentValidation = intentValidation,
                proposalReview = proposalReview,
                planning = planning
            )
            return CompilationUnit(source, frontendEvidence, workflows, authorization, registry)
        }
    }
}

sealed interface CompilationResult {
    val source: CompilationSource

    data class Accepted(val unit: CompilationUnit) : CompilationResult {
        override val source: CompilationSource = unit.source
    }

    data class Rejected(val rejection: CompilationRejection) : CompilationResult {
        override val source: CompilationSource = rejection.source
    }
}

private fun CompilationRejection.message(): String =
    "Compilation failed during $stage: " +
        diagnostics.joinToString { diagnostic -> "${diagnostic.code}: ${diagnostic.message}" }

fun CompilationResult.requireAccepted(): CompilationUnit = when (this) {
    is CompilationResult.Accepted -> unit
    is CompilationResult.Rejected -> when (rejection.stage) {
        CompilationStage.PROPOSAL_REVIEW,
        CompilationStage.FLOW_VALIDATION -> throw IllegalArgumentException(rejection.message())
        CompilationStage.INTENT_VALIDATION,
        CompilationStage.INTENT_LOWERING,
        CompilationStage.PLANNING,
        CompilationStage.CANONICALIZATION -> throw IllegalStateException(rejection.message())
    }
}
