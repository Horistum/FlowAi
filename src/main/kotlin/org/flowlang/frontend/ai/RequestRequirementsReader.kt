// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.databind.ObjectMapper
import com.fasterxml.jackson.module.kotlin.KotlinFeature
import com.fasterxml.jackson.module.kotlin.KotlinModule
import java.io.File
import java.security.MessageDigest
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.io.BoundedIo
import org.flowlang.serialization.ContractReadPolicy
import org.flowlang.serialization.FlowJson

/** Keeps the reviewed bytes private; each evaluation receives a detached, validated snapshot. */
class CapturedRequestRequirements internal constructor(
    bytes: ByteArray,
    val source: RequestRequirementsSource,
    private val targets: SourceTargetCatalog
) {
    private val captured = bytes.copyOf()
    internal fun document(): RequestRequirementsDocument = RequestRequirementsReader.decode(captured, targets)
    fun isSourceDefined(): Boolean = document().origin == RequirementOrigin.SOURCE_DECLARED
    internal fun forRequest(request: AiIntentRequest): RequestRequirementsDocument = document().also {
        if (it.request != request) throw RequestRequirementsException("FIDELITY_REQUEST_MISMATCH")
    }

    fun requireRequest(request: AiIntentRequest) {
        forRequest(request)
    }
}

class RequestRequirementsException(val code: String) : IllegalArgumentException(
    "$code: independent request requirements are invalid or do not match the captured request."
)

object RequestRequirementsReader {
    private val mapper = ContractReadPolicy.configure(ObjectMapper().registerModule(
        KotlinModule.Builder().enable(KotlinFeature.StrictNullChecks).build()
    ))
    private val idPattern = Regex("[a-z][a-z0-9-]{0,63}")
    private val outputFieldPattern = Regex("[A-Za-z_][A-Za-z0-9_]{0,127}")

    @JvmOverloads
    fun readSourceGoalCoverage(file: File, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): SourceGoalCoverage = guarded {
        SourceGoalContract.inspect(mapper.treeToValue(FlowJson.readTree(file), AiIntentRequest::class.java), targets)
    }

    @JvmOverloads
    fun fromSource(contract: SourceGoalContract, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): CapturedRequestRequirements {
        if (SourceGoalContract.parse(contract.requirements.request, targets) != contract)
            throw RequestRequirementsException("FIDELITY_REQUEST_MISMATCH")
        val bytes = mapper.writeValueAsBytes(contract.requirements)
        return capture(bytes, if (contract is SourceGoalContract.Checkout) "source-goal/v1" else "source-goal/v2", targets)
    }

    private fun capture(bytes: ByteArray, identity: String, targets: SourceTargetCatalog): CapturedRequestRequirements =
        CapturedRequestRequirements(bytes, RequestRequirementsSource(identity,
            MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }, bytes.size), targets)

    @JvmOverloads
    fun read(file: File, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): CapturedRequestRequirements = guarded {
        val bytes = BoundedIo.readBytes(file)
        decode(bytes, targets)
        capture(bytes, file.absoluteFile.toPath().normalize().toString(), targets)
    }

    internal fun decode(bytes: ByteArray, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): RequestRequirementsDocument = guarded {
        val tree = FlowJson.readTree(BoundedIo.decodeUtf8(bytes), "<request-requirements>")
        val document = mapper.treeToValue(tree, RequestRequirementsDocument::class.java)
        require(tree.path("requirements").all { item ->
            val path = item.path("check").get("regionPath")
            require(path == null || document.formatVersion in 10..11 && path.isArray)
            val field = item.path("check").get("producerPath")
            field == null || (document.formatVersion == 8 && field.isArray && field.all { it.isTextual })
        })
        if (document.formatVersion in 9..11) {
            OperationSequence.validate(document)
            if (document.origin == RequirementOrigin.SOURCE_DECLARED)
                require(document == SourceGoalContract.parse(document.request, targets)?.requirements)
            return@guarded document
        }
        if (document.formatVersion in 6..7) {
            val source = SourceGoalContract.parse(document.request, targets)
            require(source != null && document == source.requirements)
            return@guarded document
        }
        require(document.origin != RequirementOrigin.SOURCE_DECLARED && document.confirmation != RequirementConfirmation.SOURCE_DEFINED)
        require((document.formatVersion in 1..5 || document.formatVersion == 8) && document.request.userText.isNotBlank())
        // Presence is forbidden in frozen versions, even when it spells the legacy default.
        if (document.formatVersion < 5) require(tree.path("requirements").all { item ->
            val check = item.path("check")
            !check.has("evaluationScope") && !check.path("check").has("evaluationScope")
        })
        // Version 1 remains frozen, including explicit empty/null uses of new fields.
        if (document.formatVersion == 1) require(tree.path("requirements").findValues("parameters").isEmpty())
        require(document.requirements.isNotEmpty() && document.requirements.size <= 256)
        require(document.requirements.map { it.id }.distinct().size == document.requirements.size)
        require(document.reviewerId == null || document.reviewerId.isNotBlank())
        require(document.confirmation != RequirementConfirmation.CONFIRMED || !document.reviewerId.isNullOrBlank())
        val parameterPattern = Regex("[A-Za-z][A-Za-z0-9_]{0,63}")
        fun selector(s: RequirementSelector) {
            // Earlier fidelity versions only describe portable operations.
            require(s.capability is org.flowlang.intent.StandardCapability && s.nodeId == null)
            require(s.workflow == null || s.workflow.isNotBlank())
            require(s.parameters.size <= 16)
            require(s.parameters.all { (key, value) -> parameterPattern.matches(key) && value.length <= 1000 })
        }
        fun scope(guards: List<RequirementGuard>) {
            require(guards.isNotEmpty() && guards.size <= 32)
            require(guards.all { it.predicate.isNotBlank() && it.predicate.length <= 1000 })
            require(guards.map { it.predicate }.distinct().size == guards.size)
        }
        fun validate(check: FidelityCheck, nested: Boolean = false) {
            when (check) {
                is TriggerKinds -> {
                    require(document.formatVersion == 8 && !nested && check.kinds.size <= 32)
                    require(check.workflow == null || check.workflow.isNotBlank())
                }
                is OperationOccurrence, is SoleOperation, is ExactOperations, is DisabledOption -> error("This check requires a source-defined contract")
                is CapabilityCount -> {
                    selector(check.selector)
                    val lowerBound = if (document.formatVersion >= 2) 0 else 1
                    require(check.minimum in lowerBound..10000 && (check.maximum == null || check.maximum in check.minimum..10000))
                }
                is ForbiddenCapability -> require(check.capability is org.flowlang.intent.StandardCapability)
                is ForbiddenEffect -> require(check.resource == null || check.resource.isNotBlank())
                is RequiredEffect -> { selector(check.selector); require(check.resource == null || check.resource.isNotBlank()) }
                is LiteralParameter -> {
                    selector(check.selector); require(check.parameter.matches(parameterPattern))
                    require(!nested || check.evaluationScope == ParameterEvaluationScope.EXECUTION)
                }
                is RequiredOrdering -> { selector(check.before); selector(check.after) }
                is RequiredValueFrom -> {
                    require(document.formatVersion >= 2)
                    selector(check.producer); selector(check.consumer)
                    require(check.parameter.matches(parameterPattern))
                    require(check.path.size <= 8 && check.path.all { it.isNotBlank() && it.length <= 128 })
                    check.producerPath?.let { fields ->
                        require(document.formatVersion == 8 && fields.size in 1..8 && fields.all(outputFieldPattern::matches))
                    }
                }
                is OnlyUnder -> { require(document.formatVersion >= 3 && !nested); selector(check.selector); scope(check.scope) }
                is OnPath -> {
                    require(document.formatVersion >= 3 && !nested); scope(check.scope)
                    require(check.check is CapabilityCount || check.check is RequiredEffect || check.check is LiteralParameter || check.check is RequiredOrdering)
                    validate(check.check, true)
                }
                is JoinedValueFrom -> {
                    require(document.formatVersion >= 3 && !nested); selector(check.consumer)
                    require(check.parameter.matches(parameterPattern) && check.origins.size in 2..32)
                    check.origins.forEach { origin ->
                        scope(origin.scope)
                        require((origin.input == null) != (origin.producer == null))
                        origin.input?.let { require(parameterPattern.matches(it)) }
                        origin.producer?.let(::selector)
                    }
                }
                is RetryRegion -> {
                    require(document.formatVersion >= 4 && !nested)
                    require(check.operations.size in 1..32 && check.operations.distinct().size == check.operations.size)
                    check.operations.forEach(::selector)
                    require(check.maxAttempts in 1..100 && check.delaySeconds in 0..3600)
                }
                is FailureRegion -> {
                    require(document.formatVersion >= 4 && !nested)
                    require(check.protected.size in 1..32 && check.handler.size in 1..32)
                    val selections = check.protected + check.handler
                    require(selections.distinct().size == selections.size)
                    selections.forEach(::selector)
                }
                is RequirementClarification -> require(check.question.isNotBlank())
                is UnsupportedRequirement -> Unit
            }
        }
        document.requirements.forEach { requirement ->
            require(idPattern.matches(requirement.id))
            require(requirement.sourceQuote.isNotBlank() && requirement.sourceQuote in document.request.userText)
            validate(requirement.check)
        }
        document
    }

    private inline fun <T> guarded(block: () -> T): T = try { block() }
        catch (failure: RequestRequirementsException) { throw failure }
        catch (failure: Exception) { throw RequestRequirementsException(BoundedIo.limitFailure(failure)?.limitCode ?: "FIDELITY_INVALID_REQUIREMENTS") }
}
