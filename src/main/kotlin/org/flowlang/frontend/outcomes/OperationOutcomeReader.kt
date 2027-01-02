// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.core.JsonFactory
import com.fasterxml.jackson.core.StreamReadFeature
import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.ObjectMapper
import com.fasterxml.jackson.module.kotlin.KotlinFeature
import com.fasterxml.jackson.module.kotlin.KotlinModule
import java.io.File
import java.security.MessageDigest
import java.security.KeyFactory
import java.security.interfaces.EdECPublicKey
import java.security.spec.X509EncodedKeySpec
import java.util.Base64
import java.time.Instant
import org.flowlang.effects.ResourceState
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.io.BoundedIo
import org.flowlang.serialization.ContractReadPolicy

class OutcomeInputException(val code: String) : IllegalArgumentException("$code: invalid operation outcome input.")

/** Private immutable bytes; every use is decoded afresh rather than trusting a mutable DTO. */
class CapturedOutcomeInput<T : Any> internal constructor(bytes: ByteArray, val source: OutcomeInputSource,
                                                        private val decoder: (ByteArray) -> T) {
    private val captured = bytes.copyOf()
    internal fun document(): T = decoder(captured)
}

object OperationOutcomeReader {
    internal const val MAX_RECORDS = 256
    internal const val MAX_PAYLOAD = 65536
    internal val digestPattern = Regex("[a-f0-9]{64}")
    private val id = Regex("[A-Za-z][A-Za-z0-9_.-]{0,127}")
    private val mapper = ContractReadPolicy.configure(ObjectMapper(JsonFactory.builder()
        .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION).streamReadConstraints(ContractReadPolicy.constraints()).build()).registerModule(
        KotlinModule.Builder().enable(KotlinFeature.StrictNullChecks).build())).enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS)

    fun requirements(file: File): CapturedOutcomeInput<OperationOutcomeRequirements> = capture(file, ::requirements)
    fun observations(file: File): CapturedOutcomeInput<OperationObservationBundle> = capture(file, ::observations)
    fun trust(file: File): CapturedOutcomeInput<OperationObservationTrust> = capture(file, ::trust)

    private fun <T : Any> capture(file: File, decode: (ByteArray) -> T): CapturedOutcomeInput<T> = guarded {
        val bytes = BoundedIo.readBytes(file)
        decode(bytes)
        CapturedOutcomeInput(bytes, OutcomeInputSource(file.absoluteFile.toPath().normalize().toString(), sha256(bytes), bytes.size), decode)
    }
    internal fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }
    private fun text(value: String) = require(value.isNotBlank() && value.length <= 1000)
    private fun identity(value: ResourceIdentity) { text(value.scope); text(value.type); text(value.key) }
    private fun path(value: List<String>) = require(value.size <= 8 && value.all { it.isNotBlank() && it.length <= 128 })
    internal fun selector(value: RequirementSelector) {
        value.nodeId?.let(::text)
        value.workflow?.let(::text)
        require(value.parameters.size <= 16)
        value.parameters.forEach { (k, v) -> require(id.matches(k)); text(v) }
    }
    internal fun scalar(value: JsonNode): Boolean = value.isBoolean || value.isTextual && value.textValue().length <= 1000 ||
        value.isNumber && value.asText().length <= 100 && value.doubleValue().isFinite()
    private fun facts(value: Map<String, JsonNode>) {
        require(value.size <= 32 && value.all { (k, v) -> id.matches(k) && scalar(v) })
    }
    internal fun requirements(bytes: ByteArray): OperationOutcomeRequirements = guarded {
        decode(bytes, OperationOutcomeRequirements::class.java).also { d ->
            require(d.formatVersion in 1..3 && digestPattern.matches(d.graphDigest))
            if (d.formatVersion == 1) legacyFields(bytes, "execution", "operations", "evidence")
            require((d.formatVersion >= 2) == (d.execution != null))
            require(id.matches(d.runId) && Regex("[A-Za-z0-9_-]{32,128}").matches(d.challenge))
            Instant.parse(d.startedAt); text(d.reviewerId)
            require(d.resources.size in 1..64 && d.operations.size in 1..64)
            require(d.resources.map { it.id }.distinct().size == d.resources.size)
            if (d.formatVersion < 3) {
                legacyFields(bytes, null, "resources", "allocation")
                require(d.resources.map { it.identity }.distinct().size == d.resources.size)
            } else {
                legacyFields(bytes, null, "resources", "identity")
                require(d.resources.map { it.creator to it.allocation?.let { a -> a.binding to a.path } }.distinct().size == d.resources.size)
            }
            require(d.operations.map { it.id }.distinct().size == d.operations.size)
            d.resources.forEach { r ->
                require(id.matches(r.id))
                if (d.formatVersion < 3) identity(requireNotNull(r.identity)) else {
                    require(r.identity == null && r.disposition == ResourceDisposition.CREATED_IN_RUN)
                    val a = requireNotNull(r.allocation)
                    text(a.scope); text(a.type); path(a.path)
                    require(id.matches(a.binding) && a.keyPrefix.length <= 1000 && a.maxKeyLength in 1..1000 && a.keyPrefix.length <= a.maxKeyLength)
                }
                require((r.disposition == ResourceDisposition.CREATED_IN_RUN) == (r.creator != null))
                require((r.disposition == ResourceDisposition.MANAGED || d.formatVersion == 3) == (r.owner != null))
                r.owner?.let(::text)
                r.creator?.let(::selector)
            }
            val resources = d.resources.map { it.id }.toSet()
            if (d.formatVersion == 3) require(resources.all { resource -> d.operations.any { it.resource == resource } })
            d.operations.forEach { op ->
                require(id.matches(op.id) && op.resource in resources && id.matches(op.parameter))
                selector(op.selector); path(op.path); facts(op.postconditions)
                require((d.formatVersion >= 2) == (op.evidence != null))
                require((d.formatVersion >= 2 || op.postconditions.isNotEmpty()) && op.maxAgeSeconds in 1..86400)
            }
            d.execution?.let { execution ->
                text(execution.workflow)
                validateCompensations(execution, d.operations, bytes)
                require(execution.recoveries.size <= 32 && execution.recoveries.map { it.id }.distinct().size == execution.recoveries.size)
                execution.recoveries.forEach { recovery ->
                    require(id.matches(recovery.id))
                    listOf(recovery.protected, recovery.handler).forEach { selectors ->
                        require(selectors.size in 1..32 && selectors.distinct().size == selectors.size)
                        selectors.forEach(::selector)
                    }
                    require(recovery.verificationOperations.size <= 32 && recovery.verificationOperations.distinct().size == recovery.verificationOperations.size)
                    require(recovery.verificationOperations.all { name -> d.operations.any { it.id == name } })
                    if (recovery.expected in setOf(ExpectedRecoveryPath.RECOVERED, ExpectedRecoveryPath.RECOVER_IF_NEEDED)) {
                        require(recovery.disposition == org.flowlang.frontend.ai.RequiredFailureDisposition.RECOVER)
                        require(recovery.verificationOperations.isNotEmpty())
                    }
                    if (recovery.expected in setOf(ExpectedRecoveryPath.PROPAGATED, ExpectedRecoveryPath.PROPAGATE_IF_NEEDED))
                        require(recovery.disposition == org.flowlang.frontend.ai.RequiredFailureDisposition.PROPAGATE)
                    recovery.verificationOperations.forEach { name ->
                        val op = d.operations.single { it.id == name }
                        require(op.postconditions.isNotEmpty() && op.evidence?.status == ExpectedOperationStatus.SUCCEEDED)
                    }
                }
            }
        }
    }
    private fun validateCompensations(
        execution: RunEvidenceRequirement, operations: List<OperationOutcomeRequirement>, bytes: ByteArray
    ) {
        val pairs = execution.compensations
        require(pairs.size <= 32 && pairs.distinctBy { it.id }.size == pairs.size)
        val byId = operations.associateBy { it.id }
        val raw = mapper.readTree(BoundedIo.decodeUtf8(bytes)).path("execution").path("compensations")
        require(raw.isMissingNode || raw.isArray && raw.size() == pairs.size)
        val mutations = mutableSetOf<String>()
        for ((index, pair) in pairs.withIndex()) {
            val fields = raw[index]
            require(!fields.path("recovery").isNull)
            require(id.matches(pair.id) && mutations.add(pair.change) && mutations.add(pair.undo))
            require(pair.recovery == null || execution.recoveries.any { it.id == pair.recovery })
            val refs = listOfNotNull(pair.change, pair.undo, pair.baseline, pair.verification)
            require(refs.distinct().size == refs.size && refs.all { it in byId })
            require(refs.map { byId.getValue(it).resource }.distinct().size == 1)
            require(refs.filter { it != pair.change }.all { byId.getValue(it).evidence?.status == ExpectedOperationStatus.SUCCEEDED })
            when (pair.kind) {
                CompensationKind.RESTORE -> {
                    require(pair.baseline != null && pair.verification != null)
                    require(pair.facts.size in 1..32 && pair.facts.distinct().size == pair.facts.size && pair.facts.all(id::matches))
                    // A baseline snapshot precedes the change. Ordinary postconditions are checked only after closure.
                    require(byId.getValue(pair.baseline).postconditions.isEmpty())
                }
                CompensationKind.REMOVE_CREATED -> {
                    require(pair.baseline == null && pair.verification == null && pair.facts.isEmpty())
                    require(listOf("baseline", "verification", "facts").none(fields::has))
                }
            }
        }
    }

    private fun observations(bytes: ByteArray): OperationObservationBundle = guarded {
        decode(bytes, OperationObservationBundle::class.java).also { d ->
            require(d.formatVersion in 1..3 && d.observations.size <= MAX_RECORDS)
            if (d.formatVersion == 1) legacyFields(bytes, "execution")
            require(d.formatVersion >= 2 || d.execution == null)
            (d.observations + listOfNotNull(d.execution)).forEach(::envelope)
        }
    }
    private fun trust(bytes: ByteArray): OperationObservationTrust = guarded {
        decode(bytes, OperationObservationTrust::class.java).also { d ->
            require(d.formatVersion in 1..3 && d.grants.size in 1..64 && d.grants.map { it.keyId }.distinct().size == d.grants.size)
            if (d.formatVersion == 1) legacyFields(bytes, null, "grants", "workflows")
            d.grants.forEach { g ->
                require(id.matches(g.keyId) && g.publicKey.length in 1..256)
                val key = KeyFactory.getInstance("Ed25519").generatePublic(X509EncodedKeySpec(Base64.getDecoder().decode(g.publicKey)))
                require(key is EdECPublicKey && key.params.name == "Ed25519")
                require(g.scopes.size in 1..64 && g.resourceTypes.size in 1..64 && g.kinds.isNotEmpty())
                require(g.scopes.distinct().size == g.scopes.size && g.resourceTypes.distinct().size == g.resourceTypes.size && g.kinds.distinct().size == g.kinds.size)
                (g.scopes + g.resourceTypes).forEach(::text)
                require(d.formatVersion == 3 || ObservationKind.ALLOCATION !in g.kinds)
                require(g.workflows.size <= 64 && g.workflows.distinct().size == g.workflows.size)
                require(d.formatVersion >= 2 || g.workflows.isEmpty())
                g.workflows.forEach(::text)
            }
        }
    }
    internal fun observation(bytes: ByteArray): OperationObservation = guarded {
        require(bytes.size <= MAX_PAYLOAD)
        decode(bytes, OperationObservation::class.java).also { o ->
            require(o.formatVersion in 1..3 && id.matches(o.id) && id.matches(o.runId))
            // Optional fields must be absent in older formats. An explicit null is not an omitted field.
            val fields = mapper.readTree(BoundedIo.decodeUtf8(bytes))
            if (o.formatVersion == 1) require(!fields.has("invocationId"))
            require(if (o.formatVersion == 1) o.invocationId == null else o.invocationId != null)
            o.invocationId?.let { require(id.matches(it)) }
            if (o.formatVersion < 3) {
                require(!fields.has("resourceId") && !fields.has("instanceId"))
                require(o.kind != ObservationKind.ALLOCATION)
            } else {
                require(o.resourceId != null && id.matches(o.resourceId))
                require(!fields.path("instanceId").isNull)
                o.instanceId?.let(::text)
            }
            require(digestPattern.matches(o.graphDigest) && digestPattern.matches(o.contractSha256) && digestPattern.matches(o.sourceSha256))
            require(Regex("[A-Za-z0-9_-]{32,128}").matches(o.challenge))
            require(o.sourceSizeBytes in 1..MAX_PAYLOAD)
            identity(o.resource); Instant.parse(o.observedAt); facts(o.facts); path(o.path)
            o.nodeId?.let(::text)
            require(o.nodeId != null || o.kind == ObservationKind.BINDING)
            require((o.kind in setOf(ObservationKind.BINDING, ObservationKind.ALLOCATION)) == (o.binding != null))
            o.binding?.let { require(id.matches(it)) }
            if (o.component == null) require(!fields.has("component"))
            else {
                require(o.kind == ObservationKind.BINDING && fields.path("component").textValue() == o.component.name)
                if (o.nodeId == null) require(!fields.has("nodeId") && o.formatVersion < 3 && o.path.isEmpty())
            }
            require(o.path.isEmpty() || o.kind in setOf(ObservationKind.BINDING, ObservationKind.ALLOCATION))
            require(o.kind == ObservationKind.STATE || o.facts.isEmpty())
            if (o.presence == null) require(!fields.has("presence"))
            else {
                require(o.formatVersion >= 2 && o.kind == ObservationKind.STATE && fields.path("presence").textValue() == o.presence.name)
                require(o.presence == ResourceState.PRESENT || o.presence == ResourceState.ABSENT)
            }
            require((o.kind == ObservationKind.CREATION) == (o.created != null))
            require((o.kind == ObservationKind.OWNERSHIP) == (o.owner != null))
            o.owner?.let(::text)
        }
    }
    private fun envelope(o: SignedOperationObservation) {
        require(id.matches(o.keyId) && o.payload.length in 1..90000 && o.source.length in 1..90000 && o.signature.length == 88)
    }
    private fun legacyFields(bytes: ByteArray, rootField: String?, collection: String? = null, childField: String? = null) {
        val tree = mapper.readTree(BoundedIo.decodeUtf8(bytes))
        require(rootField == null || !tree.has(rootField))
        if (collection != null) require(tree.path(collection).none { it.has(requireNotNull(childField)) })
    }
    internal fun runObservation(bytes: ByteArray): OperationRunObservation = guarded {
        require(bytes.size <= MAX_PAYLOAD)
        decode(bytes, OperationRunObservation::class.java).also { o ->
            require(o.formatVersion in 2..3 && id.matches(o.id) && id.matches(o.runId))
            require(digestPattern.matches(o.graphDigest) && digestPattern.matches(o.contractSha256) && digestPattern.matches(o.sourceSha256))
            require(Regex("[A-Za-z0-9_-]{32,128}").matches(o.challenge) && o.sourceSizeBytes in 1..MAX_PAYLOAD)
            text(o.workflow); Instant.parse(o.startedAt); Instant.parse(o.completedAt)
            require((o.status == ObservationStatus.FAILED) == (o.errorId != null))
            o.errorId?.let { require(id.matches(it)) }
            require(o.invocations.size <= MAX_RECORDS && o.invocations.map { it.id }.distinct().size == o.invocations.size)
            val events = mapper.readTree(BoundedIo.decodeUtf8(bytes)).path("invocations")
            val cancelled = mutableSetOf<String>()
            o.invocations.forEachIndexed { index, invocation ->
                val fields = events[index]
                if (fields.has("branchIndex")) {
                    require(fields["branchIndex"].isIntegralNumber && invocation.status == ObservationStatus.SUCCEEDED)
                    require(requireNotNull(invocation.branchIndex) in 0 until MAX_RECORDS)
                }
                if (fields.has("cancelledNodeIds")) {
                    require(invocation.status == ObservationStatus.FAILED && invocation.cancelledNodeIds.isNotEmpty())
                    invocation.cancelledNodeIds.forEach { node ->
                        text(node)
                        require(cancelled.add(node) && cancelled.size <= MAX_RECORDS)
                    }
                }
                require(id.matches(invocation.id) && invocation.attempt in 1..100); text(invocation.nodeId)
                Instant.parse(invocation.startedAt); Instant.parse(invocation.completedAt)
                require((invocation.status == ObservationStatus.FAILED) == (invocation.errorId != null))
                invocation.errorId?.let { require(id.matches(it)) }
                invocation.causedBy?.let { require(id.matches(it)) }
            }
            require(o.invocations.none { it.nodeId in cancelled })
        }
    }
    private fun <T : Any> decode(bytes: ByteArray, type: Class<T>): T {
        val text = BoundedIo.decodeUtf8(bytes)
        ContractReadPolicy.validate(text, mapper.factory)
        return mapper.readValue(text, type)
    }
    private inline fun <T> guarded(action: () -> T): T = try { action() }
        catch (failure: OutcomeInputException) { throw failure }
        catch (failure: Exception) { throw OutcomeInputException(BoundedIo.limitFailure(failure)?.limitCode ?: "OUTCOME_INVALID_INPUT") }
}
