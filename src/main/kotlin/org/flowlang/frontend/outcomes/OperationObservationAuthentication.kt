// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.security.KeyFactory
import java.security.Signature
import java.security.interfaces.EdECPublicKey
import java.security.spec.X509EncodedKeySpec
import java.time.Instant
import java.util.Base64
import org.flowlang.compiler.*
import org.flowlang.effects.EffectOperation
import org.flowlang.frontend.CanonicalAssignment

internal class UnresolvedOutcome(val code: String) : RuntimeException()

/** Authentication establishes attribution to a caller-authorized observer, never observation truth. */
object OperationObservationAuthentication {
    /** Public signing protocol. The producer signs its original strict-UTF-8 JSON bytes. */
    fun signingBytes(keyId: String, payload: ByteArray, formatVersion: Int = 1): ByteArray {
        require(formatVersion in 1..3)
        return signingBytes("Horistum operation observation\u0000v$formatVersion\u0000", keyId, payload)
    }
    fun runSigningBytes(keyId: String, payload: ByteArray): ByteArray = runSigningBytes(keyId, payload, 2)
    fun runSigningBytes(keyId: String, payload: ByteArray, formatVersion: Int): ByteArray {
        require(formatVersion in 2..3)
        return signingBytes("Horistum operation run observation\u0000v$formatVersion\u0000", keyId, payload)
    }

    internal fun signingBytes(domain: String, keyId: String, payload: ByteArray): ByteArray {
        require(keyId.matches(Regex("[A-Za-z][A-Za-z0-9_.-]{0,127}")) && payload.size <= OperationOutcomeReader.MAX_PAYLOAD)
        val output = ByteArrayOutputStream()
        DataOutputStream(output).use { stream ->
            stream.write(domain.toByteArray(Charsets.UTF_8))
            val key = keyId.toByteArray(Charsets.UTF_8)
            stream.writeInt(key.size); stream.write(key); stream.write(payload)
        }
        return output.toByteArray()
    }

    internal fun verify(bundle: OperationObservationBundle, trust: OperationObservationTrust,
                        requirements: OperationOutcomeRequirements, contractSha: String,
                        graph: CanonicalExecutionGraph, now: Instant): List<OperationObservation> {
        if (bundle.formatVersion != requirements.formatVersion || trust.formatVersion != requirements.formatVersion)
            throw UnresolvedOutcome("OUTCOME_EVIDENCE_VERSION")
        val keys = try {
            trust.grants.associate { grant ->
                val key = KeyFactory.getInstance("Ed25519").generatePublic(X509EncodedKeySpec(Base64.getDecoder().decode(grant.publicKey)))
                require(key is EdECPublicKey && key.params.name == "Ed25519")
                grant.keyId to (grant to key)
            }
        } catch (_: Exception) { throw OutcomeInputException("OUTCOME_INVALID_TRUST") }
        val nodes = graph.nodes.associateBy { it.id.value }
        val addresses = requirements.resources.map { it.identity }.toSet()
        val observations = bundle.observations.map { signed ->
            try {
                val (grant, key) = keys[signed.keyId] ?: throw UnresolvedOutcome("OUTCOME_UNTRUSTED_OBSERVER")
                val payload = Base64.getDecoder().decode(signed.payload)
                val signature = Base64.getDecoder().decode(signed.signature)
                require(payload.size <= OperationOutcomeReader.MAX_PAYLOAD && signature.size == 64)
                val verifier = Signature.getInstance("Ed25519")
                verifier.initVerify(key); verifier.update(signingBytes(signed.keyId, payload, requirements.formatVersion))
                if (!verifier.verify(signature)) throw UnresolvedOutcome("OUTCOME_INVALID_SIGNATURE")
                val observation = OperationOutcomeReader.observation(payload)
                if (observation.formatVersion != requirements.formatVersion) throw UnresolvedOutcome("OUTCOME_EVIDENCE_VERSION")
                val source = Base64.getDecoder().decode(signed.source)
                if (source.size != observation.sourceSizeBytes || source.size > OperationOutcomeReader.MAX_PAYLOAD ||
                    OperationOutcomeReader.sha256(source) != observation.sourceSha256) throw UnresolvedOutcome("OUTCOME_SOURCE_CHANGED")
                if (observation.kind !in grant.kinds || observation.resource.scope !in grant.scopes ||
                    observation.resource.type !in grant.resourceTypes) throw UnresolvedOutcome("OUTCOME_OBSERVER_SCOPE")
                if (observation.contractSha256 != contractSha || observation.graphDigest != requirements.graphDigest ||
                    observation.runId != requirements.runId || observation.challenge != requirements.challenge)
                    throw UnresolvedOutcome("OUTCOME_OBSERVATION_CONTEXT")
                if (requirements.formatVersion == 3 && requirements.resources.none { it.id == observation.resourceId })
                    throw UnresolvedOutcome("OUTCOME_UNDECLARED_RESOURCE")
                if (requirements.formatVersion < 3 && observation.resource !in addresses) throw UnresolvedOutcome("OUTCOME_UNDECLARED_RESOURCE")
                val at = Instant.parse(observation.observedAt)
                if (at < Instant.parse(requirements.startedAt) || at > now) throw UnresolvedOutcome("OUTCOME_OBSERVATION_TIME")
                val node = observation.nodeId?.let { nodes[it] ?: throw UnresolvedOutcome("OUTCOME_UNKNOWN_NODE") }
                if (observation.kind == ObservationKind.BINDING) {
                    if (observation.component != null) {
                        val supported = when (node) {
                            null -> graph.inputs.singleOrNull { it.name == observation.binding }?.supportsComponent() == true
                            is CanonicalTaskNode -> node.exposesComponent(observation.binding, observation.path)
                            else -> false
                        }
                        if (!supported) throw UnresolvedOutcome("OUTCOME_UNKNOWN_BINDING")
                    } else {
                        if (requirements.formatVersion >= 2 && node !is CanonicalTaskNode)
                            throw UnresolvedOutcome("OUTCOME_ATTEMPT_RESOURCE_BINDING_UNSUPPORTED")
                        val outputs = node?.let { outputBindings(graph, it) } ?: graph.inputs.map { it.name }.toSet()
                        if (observation.binding !in outputs) throw UnresolvedOutcome("OUTCOME_UNKNOWN_BINDING")
                    }
                } else if (node !is CanonicalTaskNode) throw UnresolvedOutcome("OUTCOME_NOT_OPERATION")
                if (observation.kind == ObservationKind.CREATION && node!!.semantics.effects.none {
                    it.operation in setOf(EffectOperation.CREATE, EffectOperation.UPSERT)
                }) throw UnresolvedOutcome("OUTCOME_INVALID_CREATOR")
                observation
            } catch (failure: UnresolvedOutcome) { throw failure }
              catch (_: Exception) { throw UnresolvedOutcome("OUTCOME_INVALID_OBSERVATION") }
        }
        if (observations.map { it.id }.distinct().size != observations.size || (requirements.formatVersion < 3 && observations.map {
            // A whole output is unique. One scalar can participate in several addresses.
            val wholeOutput = requirements.formatVersion == 2 && it.kind == ObservationKind.BINDING && it.component == null
            listOf(it.kind, it.nodeId, if (wholeOutput) null else it.resource, it.binding, it.path, it.invocationId, it.component)
        }.distinct().size != observations.size)) throw UnresolvedOutcome("OUTCOME_AMBIGUOUS_OBSERVATIONS")
        // An immutable workflow input has one scalar value even across multiple consumers.
        observations.filter { it.nodeId == null && it.component != null }.groupBy { it.binding }.values.forEach { uses ->
            if (uses.map { it.componentValue() }.distinct().size > 1)
                throw UnresolvedOutcome("OUTCOME_CONFLICTING_INPUT_COMPONENT")
        }
        return observations
    }

    internal fun verifyRun(signed: SignedOperationObservation, trust: OperationObservationTrust,
                           requirements: OperationOutcomeRequirements, contractSha: String, now: Instant): OperationRunObservation = try {
        if (requirements.formatVersion !in 2..3 || trust.formatVersion != requirements.formatVersion) throw UnresolvedOutcome("OUTCOME_EVIDENCE_VERSION")
        val grant = trust.grants.singleOrNull { it.keyId == signed.keyId } ?: throw UnresolvedOutcome("OUTCOME_UNTRUSTED_OBSERVER")
        val key = KeyFactory.getInstance("Ed25519").generatePublic(X509EncodedKeySpec(Base64.getDecoder().decode(grant.publicKey)))
        val payload = Base64.getDecoder().decode(signed.payload)
        val verifier = Signature.getInstance("Ed25519")
        verifier.initVerify(key); verifier.update(runSigningBytes(signed.keyId, payload, requirements.formatVersion))
        if (!verifier.verify(Base64.getDecoder().decode(signed.signature))) throw UnresolvedOutcome("OUTCOME_INVALID_SIGNATURE")
        val observation = OperationOutcomeReader.runObservation(payload)
        if (observation.formatVersion != requirements.formatVersion) throw UnresolvedOutcome("OUTCOME_EVIDENCE_VERSION")
        val source = Base64.getDecoder().decode(signed.source)
        if (source.size != observation.sourceSizeBytes || source.size > OperationOutcomeReader.MAX_PAYLOAD ||
            OperationOutcomeReader.sha256(source) != observation.sourceSha256) throw UnresolvedOutcome("OUTCOME_SOURCE_CHANGED")
        if (observation.workflow !in grant.workflows || requirements.resources.any {
            (it.identity?.scope ?: it.allocation?.scope) !in grant.scopes || (it.identity?.type ?: it.allocation?.type) !in grant.resourceTypes
        }) throw UnresolvedOutcome("OUTCOME_OBSERVER_SCOPE")
        if (observation.contractSha256 != contractSha || observation.graphDigest != requirements.graphDigest ||
            observation.runId != requirements.runId || observation.challenge != requirements.challenge ||
            observation.workflow != requirements.execution?.workflow || observation.startedAt != requirements.startedAt)
            throw UnresolvedOutcome("OUTCOME_OBSERVATION_CONTEXT")
        if (Instant.parse(observation.completedAt) < Instant.parse(observation.startedAt) || Instant.parse(observation.completedAt) > now)
            throw UnresolvedOutcome("OUTCOME_OBSERVATION_TIME")
        observation
    } catch (failure: UnresolvedOutcome) { throw failure }
      catch (_: Exception) { throw UnresolvedOutcome("OUTCOME_INVALID_RUN_OBSERVATION") }

    internal fun outputBindings(graph: CanonicalExecutionGraph, node: CanonicalExecutionNode): Set<String> =
        node.semantics.outputs.toSet() + graph.valueMerges.filter { it.targetNodeId == node.id }.map { it.resultBinding } +
            if (node is CanonicalControlOperationNode && node.operation == CanonicalControlOperationKind.SET)
                setOfNotNull(CanonicalAssignment.read(node.detail)?.binding) else emptySet()
}
