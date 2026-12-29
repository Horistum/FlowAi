// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.annotation.JsonSubTypes
import com.fasterxml.jackson.annotation.JsonInclude
import com.fasterxml.jackson.annotation.JsonTypeInfo
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.compiler.CanonicalTriggerKind
import org.flowlang.compiler.CompilationSource
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.intent.OperationCapability
import org.flowlang.intent.StandardCapability

enum class RequirementOrigin { REVIEWER_AUTHORED, MODEL_EXTRACTED, SOURCE_DECLARED }
enum class RequirementConfirmation { PROVISIONAL, CONFIRMED, SOURCE_DEFINED }

data class RequestRequirementsDocument(
    val formatVersion: Int,
    val request: AiIntentRequest,
    val origin: RequirementOrigin,
    val confirmation: RequirementConfirmation,
    val reviewerId: String?,
    val requirements: List<RequestRequirement>
)

data class RequestRequirement(val id: String, val sourceQuote: String, val check: FidelityCheck)
/** Only graph-pinned review contracts may additionally identify a canonical node. */
data class RequirementSelector(
    val capability: OperationCapability,
    val workflow: String? = null,
    val parameters: Map<String, String> = emptyMap(),
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val nodeId: String? = null
)

@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, include = JsonTypeInfo.As.PROPERTY, property = "kind")
@JsonSubTypes(
    JsonSubTypes.Type(OperationOccurrence::class, name = "operation-at"),
    JsonSubTypes.Type(ExactOperations::class, name = "exact-operations"),
    JsonSubTypes.Type(DisabledOption::class, name = "disabled-option"),
    JsonSubTypes.Type(TriggerKinds::class, name = "trigger-kinds"),
    JsonSubTypes.Type(SoleOperation::class, name = "sole-operation"),
    JsonSubTypes.Type(CapabilityCount::class, name = "capability-count"),
    JsonSubTypes.Type(ForbiddenCapability::class, name = "forbid-capability"),
    JsonSubTypes.Type(ForbiddenEffect::class, name = "forbid-effect"),
    JsonSubTypes.Type(RequiredEffect::class, name = "require-effect"),
    JsonSubTypes.Type(LiteralParameter::class, name = "literal-parameter"),
    JsonSubTypes.Type(RequiredOrdering::class, name = "before"),
    JsonSubTypes.Type(RequiredValueFrom::class, name = "value-from"),
    JsonSubTypes.Type(OnlyUnder::class, name = "only-under"),
    JsonSubTypes.Type(OnPath::class, name = "on-path"),
    JsonSubTypes.Type(JoinedValueFrom::class, name = "joined-value-from"),
    JsonSubTypes.Type(RetryRegion::class, name = "retry-region"),
    JsonSubTypes.Type(FailureRegion::class, name = "failure-region"),
    JsonSubTypes.Type(RequirementClarification::class, name = "clarification"),
    JsonSubTypes.Type(UnsupportedRequirement::class, name = "unsupported")
)
sealed interface FidelityCheck
/** Exact trigger kinds routed to each selected workflow, counting repeated kinds. */
data class TriggerKinds(val kinds: List<CanonicalTriggerKind>, val workflow: String? = null) : FidelityCheck
/** One unconditional node in the entire graph, including structural nodes and failure handlers. */
data class SoleOperation(val capability: StandardCapability) : FidelityCheck
/** A closed, flat task inventory. Prerequisite relations have separate, source-quoted checks. */
data class ExactOperations(val operations: List<RequirementSelector>) : FidelityCheck
data class DisabledOption(val capability: StandardCapability, val parameter: String) : FidelityCheck
data class CapabilityCount(val selector: RequirementSelector, val minimum: Int = 1, val maximum: Int? = null) : FidelityCheck
data class ForbiddenCapability(val capability: org.flowlang.intent.OperationCapability) : FidelityCheck
data class ForbiddenEffect(val domain: EffectDomain, val operation: EffectOperation, val resource: String? = null) : FidelityCheck
data class RequiredEffect(val selector: RequirementSelector, val domain: EffectDomain, val operation: EffectOperation, val resource: String? = null) : FidelityCheck
/** SELECTED_OPERATIONS constrains node parameters, not activation or execution counts. */
enum class ParameterEvaluationScope { EXECUTION, SELECTED_OPERATIONS }
data class LiteralParameter(val selector: RequirementSelector, val parameter: String, val expected: String,
                            val evaluationScope: ParameterEvaluationScope = ParameterEvaluationScope.EXECUTION) : FidelityCheck
data class RequiredOrdering(val before: RequirementSelector, val after: RequirementSelector) : FidelityCheck
/** The named consumer parameter must directly read an output owned by the selected producer. */
data class RequiredValueFrom(
    val producer: RequirementSelector,
    val consumer: RequirementSelector,
    val parameter: String,
    val path: List<String> = emptyList(),
    val evaluationScope: ParameterEvaluationScope = ParameterEvaluationScope.EXECUTION,
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val producerPath: List<String>? = null
) : FidelityCheck
/** Predicates name public Boolean inputs, not candidate-chosen statement IDs. */
data class RequirementGuard(val predicate: String, val positive: Boolean = true)
data class OnlyUnder(val selector: RequirementSelector, val scope: List<RequirementGuard>) : FidelityCheck
/** Apply one existing positive obligation to every normally progressing path in scope. */
data class OnPath(val scope: List<RequirementGuard>, val check: FidelityCheck) : FidelityCheck
/** One expected origin per alternative; exactly one of input/producer must be supplied. */
data class JoinedOrigin(val scope: List<RequirementGuard>, val input: String? = null, val producer: RequirementSelector? = null)
data class JoinedValueFrom(val consumer: RequirementSelector, val parameter: String, val origins: List<JoinedOrigin>) : FidelityCheck
/** Exact ordered operation membership; selectors never name author-chosen region IDs. */
data class RetryRegion(val operations: List<RequirementSelector>, val maxAttempts: Int, val delaySeconds: Int) : FidelityCheck
enum class RequiredFailureDisposition { PROPAGATE, RECOVER }
data class FailureRegion(val protected: List<RequirementSelector>, val handler: List<RequirementSelector>,
                         val disposition: RequiredFailureDisposition) : FidelityCheck
data class RequirementClarification(val question: String) : FidelityCheck
data class UnsupportedRequirement(val blocker: FidelityBlocker) : FidelityCheck

enum class FidelityBlocker { OPERATION_FAILURE_SCOPE, EXTERNAL_ATOMICITY, EXTERNAL_TRUST_EVIDENCE, UNREPRESENTED_PREDICATE }
enum class FidelityRequirementState { SATISFIED, VIOLATED, REVIEW_REQUIRED, UNSUPPORTED, NOT_EVALUATED }
enum class RequestFidelityState(val wire: String) {
    REQUIREMENTS_SATISFIED("requirements-satisfied"), VIOLATED("violated"),
    REVIEW_REQUIRED("review-required"), UNSUPPORTED("unsupported"), NOT_EVALUATED("not-evaluated")
}

data class RequestRequirementsSource(val identity: String, val sha256: String, val sizeBytes: Int)
data class FidelityRequirementResult(val id: String, val field: String, val state: FidelityRequirementState, val code: String)
data class RequestFidelityReview(
    val formatVersion: Int = 1,
    val state: RequestFidelityState,
    val scope: String = "confirmed-requirements-only",
    val naturalLanguageCompleteness: String = "unassessed",
    val reviewerAttribution: String = "caller-declared",
    val confirmation: RequirementConfirmation,
    val origin: RequirementOrigin,
    val requirementsSource: RequestRequirementsSource,
    val compilationSource: CompilationSource?,
    val graphDigest: String?,
    val requirements: List<FidelityRequirementResult>
)
