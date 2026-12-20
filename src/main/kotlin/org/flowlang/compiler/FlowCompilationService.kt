// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.compiler

import org.flowlang.ai.normalization.IntentProposalDecision
import org.flowlang.ai.normalization.IntentProposalReview
import org.flowlang.ai.normalization.IntentProposalReviewEvidence
import java.util.IdentityHashMap
import org.flowlang.ast.ActionNode
import org.flowlang.ast.ApproveNode
import org.flowlang.ast.FlowDocument
import org.flowlang.core.FlowAvailabilityBudget
import org.flowlang.core.FlowAvailabilityLimitException
import org.flowlang.core.FlowAvailabilityAnalyzer
import org.flowlang.core.FlowWorkflowIdentity
import org.flowlang.intent.IntentDecisionAnalyzer
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.LoweredIntentProgram
import org.flowlang.intent.IntentToAstPlanner
import org.flowlang.intent.IntentValidationReport
import org.flowlang.intent.ValidatedIntent
import org.flowlang.modules.ModuleCatalog
import org.flowlang.modules.ModuleCatalogIndex
import org.flowlang.lowering.IntentExpressionParser
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.planner.FlowPlanner
import org.flowlang.planner.ExecutionProgramPlanningResult
import org.flowlang.planner.PlanSchedule
import org.flowlang.planner.PlanTrigger
import org.flowlang.planner.RuntimeParamRenderer
import org.flowlang.planner.WorkflowPlanningResult
import org.flowlang.planner.requiredTriggerCapabilities
import org.flowlang.lowering.IntentLoweringAuthority
import org.flowlang.validator.validationReport
import org.flowlang.validator.FlowValidator

/**
 * Shared target-neutral orchestration boundary for accepted frontend meaning.
 *
 * The planner is a construction stage. Accepted meaning crosses this service only
 * after it has been converted into a typed CanonicalExecutionGraph, validated,
 * digested and projected back without drift. Downstream consumers receive graph
 * authorization from CompilationUnit rather than an independently trusted plan.
 *
 * AR-02A computes path-sensitive value availability once here and supplies that
 * exact immutable result to both validation and planning. The compiler therefore
 * has one control-flow truth rather than two implementations that can drift.
 */
class FlowCompilationService(
    registry: ModuleCatalog,
    environmentPolicy: EnvironmentSafetyPolicy,
    expressions: IntentExpressionParser
) {
    private val registry = ModuleCatalogIndex.capture(registry)

    private val proposalReview = IntentProposalReview(this.registry)
    private val intentDecisions = IntentDecisionAnalyzer(this.registry, environmentPolicy)
    private val intentPlanner = IntentToAstPlanner(this.registry, expressions)
    private val flowAvailabilityAnalyzer = FlowAvailabilityAnalyzer()
    private val flowValidator = FlowValidator(this.registry, environmentPolicy)
    private val flowPlanner = FlowPlanner(this.registry)

    fun compile(input: CompilationInput): CompilationResult = when (input) {
        is FlowSourceCompilationInput -> compileFlowSource(input)
        is IntentCompilationInput -> compileIntent(input)
        is ReviewedAiProposalCompilationInput -> compileReviewedAiProposal(input)
    }

    private fun compileFlowSource(input: FlowSourceCompilationInput): CompilationResult =
        compileAst(
            source = input.source,
            evidence = FlowSourceCompilationEvidence(input.source),
            ast = input.ast
        )

    private fun compileIntent(input: IntentCompilationInput): CompilationResult =
        compileIntentDocument(
            source = input.source,
            intent = input.intent,
            evidenceFactory = { validation ->
                IntentFrontendCompilationEvidence(
                    source = input.source,
                    intent = input.intent,
                    validation = validation
                )
            }
        )

    private fun compileReviewedAiProposal(input: ReviewedAiProposalCompilationInput): CompilationResult {
        val review = proposalReview.reviewWithEvidence(input.response)
        val rejected = review.decision as? IntentProposalDecision.Rejected
        if (rejected != null) {
            return CompilationResult.Rejected(
                CompilationRejection(
                    source = input.source,
                    stage = CompilationStage.PROPOSAL_REVIEW,
                    diagnostics = ensureErrorDiagnostic(
                        diagnostics = review.validation.issues.map { issue ->
                            CompilationDiagnostic(
                                issue.code,
                                issue.message,
                                CompilationDiagnosticSeverity.fromWire(issue.level)
                            )
                        },
                        fallbackCode = "compiler.ai-proposal.review-failed",
                        fallbackMessage = "AI proposal review failed without an error diagnostic."
                    ),
                    intent = input.response.normalizedIntent,
                    intentValidation = review.validation,
                    proposal = input.response,
                    proposalReview = review
                )
            )
        }

        return compileIntentDocument(
            source = input.source,
            intent = input.response.normalizedIntent,
            expectedReview = review,
            reviewedInput = input,
            evidenceFactory = { validation ->
                ReviewedAiProposalCompilationEvidence(
                    source = input.source,
                    providerId = input.providerId,
                    request = input.request,
                    response = input.response,
                    review = review,
                    validation = validation
                )
            }
        )
    }

    private fun compileIntentDocument(
        source: CompilationSource,
        intent: IntentDocument,
        expectedReview: IntentProposalReviewEvidence? = null,
        reviewedInput: ReviewedAiProposalCompilationInput? = null,
        evidenceFactory: (IntentValidationReport) -> IntentCompilationEvidence
    ): CompilationResult {
        require((expectedReview == null) == (reviewedInput == null)) {
            "Reviewed AI proposal input and review evidence must be supplied together."
        }
        val intentEvaluation = ValidatedIntent.evaluate(registry, intent)
        val intentValidation = intentEvaluation.report
        if (expectedReview != null && expectedReview.validation != intentValidation) {
            return CompilationResult.Rejected(
                CompilationRejection(
                    source = source,
                    stage = CompilationStage.PROPOSAL_REVIEW,
                    diagnostics = listOf(
                        CompilationDiagnostic(
                            "compiler.ai-proposal.review-drift",
                            "AI proposal review and shared compiler Intent validation produced different evidence."
                        )
                    ),
                    intent = intent,
                    intentValidation = intentValidation,
                    proposal = reviewedInput?.response,
                    proposalReview = expectedReview
                )
            )
        }
        if (!intentValidation.valid) {
            return CompilationResult.Rejected(
                CompilationRejection(
                    source = source,
                    stage = CompilationStage.INTENT_VALIDATION,
                    diagnostics = ensureErrorDiagnostic(
                        diagnostics = intentValidation.issues.map { issue ->
                            CompilationDiagnostic(
                                issue.code,
                                issue.message,
                                CompilationDiagnosticSeverity.fromWire(issue.level)
                            )
                        },
                        fallbackCode = "compiler.intent-validation.failed",
                        fallbackMessage = "Intent validation failed without an error diagnostic."
                    ),
                    intent = intent,
                    intentValidation = intentValidation,
                    proposal = reviewedInput?.response,
                    proposalReview = expectedReview
                )
            )
        }

        val evidence = evidenceFactory(intentValidation)
        val program = try {
            val decision = intentDecisions.analyze(intent)
            if (!decision.validForLowering) {
                val diagnostics = decision.missingDecisions.filter { it.blocksLowering }
                    .map { CompilationDiagnostic(it.id, it.question) } +
                    decision.safetyGates.filter { it.blocksLowering }.map { CompilationDiagnostic(it.id, it.reason) }
                return CompilationResult.Rejected(rejection(source = source, stage = CompilationStage.INTENT_LOWERING,
                    diagnostics = diagnostics, evidence = evidence, intentValidation = intentValidation))
            }
            intentPlanner.planProgram(requireNotNull(intentEvaluation.accepted))
        } catch (failure: Exception) {
            if (!failure.isStageRejection()) throw failure
            return CompilationResult.Rejected(
                rejection(
                    source = source,
                    stage = CompilationStage.INTENT_LOWERING,
                    diagnostics = listOf(
                        CompilationDiagnostic(
                            "compiler.intent-lowering.failed",
                            failure.message ?: failure.javaClass.simpleName
                        )
                    ),
                    evidence = evidence,
                    intentValidation = intentValidation
                )
            )
        }

        return compileProgram(
            source = source,
            evidence = evidence,
            program = program
        )
    }

    private data class WorkflowCompilationDraft(
        val name: String,
        val ast: FlowDocument,
        val availability: org.flowlang.core.FlowAvailabilityAnalysis,
        val validation: org.flowlang.validator.ValidationReport,
        val planning: org.flowlang.planner.FlowPlanningResult
    )

    private fun compileProgram(
        source: CompilationSource,
        evidence: IntentCompilationEvidence,
        program: LoweredIntentProgram
    ): CompilationResult {
        val multiple = program.workflows.size > 1
        val drafts = mutableListOf<WorkflowCompilationDraft>()
        val availabilityBudget = FlowAvailabilityBudget()
        program.workflows.sortedBy { it.name }.forEach { workflow ->
            val identity = FlowWorkflowIdentity(workflow.name)
            val availability = try {
                flowAvailabilityAnalyzer.analyze(workflow.document, identity, availabilityBudget)
            } catch (failure: FlowAvailabilityLimitException) {
                return availabilityRejection(source, evidence, workflow.document, failure)
            }
            val approvalGates = IdentityHashMap<ActionNode, ApproveNode>()
            val validation = flowValidator.validate(workflow.document, availability, approvalGates::put)
            if (!validation.valid) {
                return CompilationResult.Rejected(
                    rejection(
                        source = source,
                        stage = CompilationStage.FLOW_VALIDATION,
                        diagnostics = ensureErrorDiagnostic(
                            diagnostics = validation.issues.map { issue ->
                                CompilationDiagnostic(
                                    issue.code,
                                    "[workflow ${workflow.name}] ${issue.message}",
                                    CompilationDiagnosticSeverity.fromWire(issue.level)
                                )
                            },
                            fallbackCode = "compiler.flow-validation.failed",
                            fallbackMessage = "Workflow '${workflow.name}' validation failed without an error diagnostic."
                        ),
                        evidence = evidence,
                        ast = workflow.document,
                        flowValidation = validation
                    )
                )
            }
            val planning = try {
                flowPlanner.planWithProvenance(
                    document = workflow.document,
                    availability = availability,
                    workflowIdentity = identity,
                    nodeIdNamespace = workflow.name.takeIf { multiple },
                    approvalGates = approvalGates,
                    continuityBudget = availabilityBudget
                )
            } catch (failure: Exception) {
                if (!failure.isStageRejection()) throw failure
                return CompilationResult.Rejected(
                    rejection(
                        source = source,
                        stage = CompilationStage.PLANNING,
                        diagnostics = listOf(
                            CompilationDiagnostic(
                                (failure as? FlowAvailabilityLimitException)?.code ?: "compiler.planning.failed",
                                "[workflow ${workflow.name}] ${failure.message ?: failure.javaClass.simpleName}"
                            )
                        ),
                        evidence = evidence,
                        ast = workflow.document,
                        flowValidation = validation
                    )
                )
            }
            drafts += WorkflowCompilationDraft(
                workflow.name,
                workflow.document,
                availability,
                validation,
                planning
            )
        }

        return try {
            val inputs = drafts.first().planning.plan.inputs
            require(drafts.all { it.planning.plan.inputs == inputs }) {
                "Independent workflow plans changed the shared input contract."
            }
            val triggers = program.triggers.map { trigger ->
                PlanTrigger(
                    id = trigger.id,
                    type = trigger.triggerType,
                    workflows = trigger.workflows,
                    schedule = trigger.schedule?.let { PlanSchedule(it.kind, it.expression, it.timezone) },
                    event = trigger.event,
                    params = trigger.params.mapValues { (_, value) -> RuntimeParamRenderer.render(value, emptySet()) },
                    requiredCapabilities = trigger.requiredTriggerCapabilities()
                )
            }
            val loweringReport = if (drafts.size == 1) {
                drafts.single().planning.plan.loweringReport
            } else {
                IntentLoweringAuthority.report(
                    flowName = program.name,
                    inputs = inputs,
                    triggers = triggers,
                    sourceIntent = program.sourceIntent,
                    workflowPlans = drafts.map { it.planning.plan }
                )
            }
            val planning = ExecutionProgramPlanningResult(
                flowName = program.name,
                inputs = inputs,
                triggers = triggers,
                sourceIntent = program.sourceIntent,
                loweringReport = loweringReport,
                workflows = drafts.map { draft ->
                    WorkflowPlanningResult(draft.name, draft.planning, draft.availability)
                }
            )

            CompilationResult.Accepted(
                CompilationUnit.fromProgram(
                    source = source,
                    frontendEvidence = evidence,
                    workflows = drafts.map { draft ->
                        CompiledWorkflow(draft.name, draft.ast, draft.validation)
                    },
                    planning = planning
                )
            )
        } catch (failure: Exception) {
            if (!failure.isStageRejection()) throw failure
            CompilationResult.Rejected(
                rejection(
                    source = source,
                    stage = CompilationStage.CANONICALIZATION,
                    diagnostics = listOf(
                        CompilationDiagnostic(
                            "compiler.canonicalization.failed",
                            failure.message ?: failure.javaClass.simpleName
                        )
                    ),
                    evidence = evidence,
                    ast = drafts.firstOrNull()?.ast,
                    flowValidation = drafts.firstOrNull()?.validation
                )
            )
        }
    }

    /**
     * Stages reject input through require/check: IllegalArgumentException, IllegalStateException
     * and their typed subclasses such as FlowAvailabilityLimitException. Any other exception is a
     * compiler defect, not a property of the input. It propagates instead of being reported as a
     * rejected compilation, so the CLI classifies it as INTERNAL_ERROR with its cause type.
     */
    private fun Exception.isStageRejection(): Boolean =
        this is IllegalArgumentException || this is IllegalStateException

    private fun ensureErrorDiagnostic(
        diagnostics: List<CompilationDiagnostic>,
        fallbackCode: String,
        fallbackMessage: String
    ): List<CompilationDiagnostic> =
        if (diagnostics.any { it.severity == CompilationDiagnosticSeverity.ERROR }) {
            diagnostics
        } else {
            diagnostics + CompilationDiagnostic(fallbackCode, fallbackMessage)
        }

    private fun compileAst(
        source: CompilationSource,
        evidence: FrontendCompilationEvidence,
        ast: FlowDocument
    ): CompilationResult {
        val availability = try {
            flowAvailabilityAnalyzer.analyze(ast)
        } catch (failure: FlowAvailabilityLimitException) {
            return availabilityRejection(source, evidence, ast, failure)
        }
        val approvalGates = IdentityHashMap<ActionNode, ApproveNode>()
        val validation = flowValidator.validate(ast, availability, approvalGates::put)
        if (!validation.valid) {
            return CompilationResult.Rejected(
                rejection(
                    source = source,
                    stage = CompilationStage.FLOW_VALIDATION,
                    diagnostics = ensureErrorDiagnostic(
                        diagnostics = validation.issues.map { issue ->
                            CompilationDiagnostic(
                                issue.code,
                                issue.message,
                                CompilationDiagnosticSeverity.fromWire(issue.level)
                            )
                        },
                        fallbackCode = "compiler.flow-validation.failed",
                        fallbackMessage = "Flow validation failed without an error diagnostic."
                    ),
                    evidence = evidence,
                    ast = ast,
                    flowValidation = validation
                )
            )
        }

        val planning = try {
            flowPlanner.planWithProvenance(ast, availability, approvalGates = approvalGates)
        } catch (failure: Exception) {
            if (!failure.isStageRejection()) throw failure
            return CompilationResult.Rejected(
                rejection(
                    source = source,
                    stage = CompilationStage.PLANNING,
                    diagnostics = listOf(
                        CompilationDiagnostic(
                            (failure as? FlowAvailabilityLimitException)?.code ?: "compiler.planning.failed",
                            failure.message ?: failure.javaClass.simpleName
                        )
                    ),
                    evidence = evidence,
                    ast = ast,
                    flowValidation = validation
                )
            )
        }

        return try {
            CompilationResult.Accepted(
                CompilationUnit.from(
                    source = source,
                    frontendEvidence = evidence,
                    ast = ast,
                    validation = validation,
                    planning = planning,
                    availability = availability
                )
            )
        } catch (failure: Exception) {
            if (!failure.isStageRejection()) throw failure
            CompilationResult.Rejected(
                rejection(
                    source = source,
                    stage = CompilationStage.CANONICALIZATION,
                    diagnostics = listOf(
                        CompilationDiagnostic(
                            "compiler.canonicalization.failed",
                            failure.message ?: failure.javaClass.simpleName
                        )
                    ),
                    evidence = evidence,
                    ast = ast,
                    flowValidation = validation
                )
            )
        }
    }

    private fun availabilityRejection(
        source: CompilationSource,
        evidence: FrontendCompilationEvidence,
        ast: FlowDocument,
        failure: FlowAvailabilityLimitException
    ): CompilationResult.Rejected = CompilationResult.Rejected(
        rejection(
            source = source,
            stage = CompilationStage.FLOW_VALIDATION,
            diagnostics = listOf(CompilationDiagnostic(failure.code, requireNotNull(failure.message))),
            evidence = evidence,
            ast = ast,
            flowValidation = failure.validationReport()
        )
    )

    private fun rejection(
        source: CompilationSource,
        stage: CompilationStage,
        diagnostics: List<CompilationDiagnostic>,
        evidence: FrontendCompilationEvidence,
        intentValidation: IntentValidationReport? = (evidence as? IntentCompilationEvidence)?.validation,
        ast: FlowDocument? = null,
        flowValidation: org.flowlang.validator.ValidationReport? = null
    ): CompilationRejection {
        val intentEvidence = evidence as? IntentCompilationEvidence
        val proposalEvidence = evidence as? ReviewedAiProposalCompilationEvidence
        return CompilationRejection(
            source = source,
            stage = stage,
            diagnostics = diagnostics,
            intent = intentEvidence?.intent,
            intentValidation = intentValidation,
            proposal = proposalEvidence?.response,
            proposalReview = proposalEvidence?.review,
            ast = ast,
            flowValidation = flowValidation
        )
    }
}
