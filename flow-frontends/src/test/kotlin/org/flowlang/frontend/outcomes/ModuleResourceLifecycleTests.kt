// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.databind.JsonNode
import java.io.File
import java.security.KeyPairGenerator
import java.security.Signature
import java.time.Instant
import java.util.Base64
import kotlin.io.path.createTempDirectory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalApprovalNode
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CanonicalTryNode
import org.flowlang.compiler.requireAccepted
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceState
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.RequiredFailureDisposition
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.ModuleCapability
import org.flowlang.modules.ModuleRegistry

/** Two independent modules, one observer and an address learned only after compilation. */
class ModuleResourceLifecycleTests {
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private val key = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    private val capture = "synthetic history of a borrowed folio".toByteArray()
    private val address = ResourceIdentity("gallery", "folio", "shelf-712")
    private val issuer = """
        kind: FlowModule
        name: lending
        version: "1.0"
        description: Issue folios
        systemTypes:
          desk: {input: {}}
        actions:
          issue:
            kind: action
            operation: {name: ISSUE, description: Allocate a folio}
            targetTypes: [desk]
            input:
              request: {type: map, required: true}
            output:
              address: {type: map, required: true}
              sibling: {type: map, required: true}
            effects: {creates: [{resource: folio, parameter: request, output: address}]}
            safety: {destructive: false}
    """.trimIndent()

    private fun action(name: String, bucket: String, safety: String = "destructive: false", output: String = "{}", preserve: Boolean = false) = """
        $name:
          kind: action
          operation: {name: ${name.uppercase()}, description: Handle a folio}
          targetTypes: [vault]
          input:
            locator: {type: map, required: true}
          output: $output
          effects: {$bucket: [{resource: folio, parameter: locator${if (preserve) ", preservesAs: address" else ""}}]}
          safety: {$safety}
    """.trimIndent().prependIndent("  ")

    private val archive = """
        kind: FlowModule
        name: library
        version: "1.0"
        description: Manage folios
        systemTypes:
          vault: {input: {}}
        actions:
    """.trimIndent() + "\n" + listOf(
        action("consult", "reads", output = "{address: {type: map, required: true}}"),
        action("relay", "reads", output = "{address: {type: map, required: true}, spare: {type: map, required: true}}", preserve = true),
        action("revise", "updates"), action("store", "writes"),
        action("retire", "deletes", "destructive: true, requires: [safety]")
    ).joinToString("\n")

    // Keep the reviewed logical resource independent from the producer named in source.
    private data class Call(
        val id: String,
        val action: String,
        val resource: String,
        val from: String = resource,
        val failed: Boolean = false,
        val result: String? = null
    ) {
        val expected get() = if (failed) ExpectedOperationStatus.FAILED else ExpectedOperationStatus.SUCCEEDED
        val status get() = if (failed) ObservationStatus.FAILED else ObservationStatus.SUCCEEDED
        val errorId get() = if (failed) "observation-failed" else null
        val allocating get() = action == "issue"
        val parameter get() = if (allocating) "request" else "locator"
        fun source() = if (allocating)
            """lending.issue counter { request: {scope: "gallery", type: "folio"} } -> $resource"""
        else "library.$action stacks { locator: $from.address }" + result?.let { " -> $it" }.orEmpty()
    }

    private val first = Call("lend", "issue", "emitted")
    private val read = Call("open", "consult", "emitted")
    private val change = Call("edit", "revise", "emitted")
    private val remove = Call("close", "retire", "emitted")
    private val second = Call("replace", "issue", "reissued")
    private val reread = Call("reopen", "consult", "reissued")
    private fun at(offset: Int) = now.minusSeconds(100L - offset).toString()
    private fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)

    private fun sign(data: Any): SignedOperationObservation {
        val bytes = Json.mapper.writeValueAsBytes(data)
        val signer = Signature.getInstance("Ed25519").apply {
            initSign(key.private)
            update(if (data is OperationRunObservation) OperationObservationAuthentication.runSigningBytes("reader", bytes, 3)
                else OperationObservationAuthentication.signingBytes("reader", bytes, 3))
        }
        return SignedOperationObservation("reader", encode(bytes), encode(signer.sign()), encode(capture))
    }

    private fun review(
        vararg itinerary: Call,
        output: String = "address",
        tamperRun: Boolean = false,
        compensations: List<CompensationRequirement> = emptyList(),
        postconditions: Map<String, Map<String, JsonNode>> = emptyMap(),
        recover: Boolean = false,
        mutate: (List<OperationObservation>) -> List<OperationObservation> = { it }
    ): OperationOutcomeReview {
        val root = createTempDirectory("folio-").toFile()
        fun save(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        val calls = itinerary.toList()
        val failure = if (recover) calls.single { it.failed } else null
        val handler = if (failure != null) calls.drop(calls.indexOf(failure) + 1) else emptyList()
        val steps = calls.filterNot(handler::contains).joinToString("\n") { call ->
            if (call == failure) "try { ${call.source()} } on error { ${handler.joinToString("\n") { it.source() }} }"
            else call.source()
        }
        try {
            val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDescriptors(listOf(archive, issuer)))
            val source = File(root, "itinerary.flow").apply {
                writeText("""
                    version "1.0"
                    use module "lending" version "1.0"
                    use module "library" version "1.0"
                    flow "visit" {
                      systems {
                        system "counter" { type: desk }
                        system "stacks" { type: vault }
                      }
                      steps {
                        approve manual { message: "Approve folio handling" }
                        $steps
                      }
                    }
                """.trimIndent())
            }
            val unit = FlowSourceFrontend(compiler).compile(source).requireAccepted()
            val workflow = unit.graph.workflows.single()
            val nodes = unit.graph.nodes.associateBy { it.id }
            val tasks = workflow.rootNodeIds.map(nodes::getValue).flatMap {
                if (it is CanonicalTryNode) it.structuralChildren().map(nodes::getValue) else listOf(it)
            }.filterIsInstance<CanonicalTaskNode>()
            assertEquals(calls.size, tasks.size)
            val actual = calls.zip(tasks).toMap()
            fun selector(call: Call): RequirementSelector {
                val module = if (call.allocating) "lending" else "library"
                return RequirementSelector(ModuleCapability("$module:${call.action.uppercase()}"), workflow.name,
                    nodeId = actual.getValue(call).id.value)
            }

            // Neither declaration order nor ledger order is the order of effects.
            val recoveries = if (failure != null) listOf(RecoveryEvidenceRequirement("handler",
                listOf(selector(failure)), handler.map(::selector), RequiredFailureDisposition.RECOVER,
                ExpectedRecoveryPath.RECOVERED, listOf(handler.last().id))) else emptyList()
            val contract = OperationOutcomeRequirements(3, unit.graphDigest.value, "visit", "a".repeat(32), at(0), "curator",
                resources = calls.filter { it.allocating }.reversed().map { call ->
                    OutcomeResource(call.resource, disposition = ResourceDisposition.CREATED_IN_RUN,
                        creator = selector(call), owner = "museum",
                        allocation = ResourceAllocation("gallery", "folio", call.resource, listOf(output), "shelf-"))
                },
                operations = calls.reversed().map { call ->
                    OperationOutcomeRequirement(call.id, selector(call), call.resource, call.parameter, postconditions = postconditions[call.id].orEmpty(),
                        evidence = AttemptOutcomePolicy(call.expected))
                },
                execution = RunEvidenceRequirement(workflow.name, calls.last().expected, recoveries, compensations))
            val requests = OperationOutcomeReader.requirements(save("requirements.json", contract))
            val approval = ObservedInvocation("gate", unit.graph.nodes.filterIsInstance<CanonicalApprovalNode>().single().id.value,
                1, at(1), at(2), ObservationStatus.SUCCEEDED)
            val events = calls.mapIndexed { index, call ->
                ObservedInvocation(call.id, actual.getValue(call).id.value, 1, at(3 + 2 * index), at(4 + 2 * index), call.status, call.errorId,
                    causedBy = if (call in handler) failure?.id else null)
            }
            val digest = OperationOutcomeReader.sha256(capture)
            val run = OperationRunObservation(3, "history", requests.source.sha256, contract.graphDigest, contract.runId,
                contract.challenge, workflow.name, contract.startedAt, at(50), true, events.last().status, events.last().errorId,
                sourceSha256 = digest, sourceSizeBytes = capture.size, invocations = listOf(approval) + events)
            val claims = calls.zip(events).flatMap { (call, event) ->
                val result = OperationObservation(3, "result-${call.id}", requests.source.sha256, contract.graphDigest,
                    contract.runId, contract.challenge, ObservationKind.RESULT, event.status, event.nodeId, address,
                    event.completedAt, digest, capture.size, invocationId = event.id, resourceId = call.resource,
                    instanceId = "instance-${call.resource}")
                buildList {
                    add(result)
                    if (call.allocating) {
                        val slot = result.copy(binding = call.resource, path = listOf(output))
                        add(slot.copy(id = "allocation-${call.id}", kind = ObservationKind.ALLOCATION))
                        add(slot.copy(id = "binding-${call.id}", kind = ObservationKind.BINDING))
                        add(result.copy(id = "creation-${call.id}", kind = ObservationKind.CREATION, created = true))
                    }
                    if (call.action == "relay") add(result.copy(id = "binding-${call.id}", kind = ObservationKind.BINDING,
                        binding = call.result, path = listOf("address")))
                    if (call.action !in setOf("consult", "relay")) add(result.copy(id = "owner-${call.id}", kind = ObservationKind.OWNERSHIP,
                        owner = "museum", status = ObservationStatus.SUCCEEDED, observedAt = if (call.allocating) event.completedAt else event.startedAt))
                }
            }
            val signed = sign(run)
            val history = if (tamperRun) signed.copy(payload = encode(Json.mapper.writeValueAsBytes(run.copy(id = "changed")))) else signed
            val bundle = OperationObservationBundle(3, mutate(claims).reversed().map(::sign), history)
            val grant = ObservationGrant("reader", encode(key.public.encoded), listOf("gallery"), listOf("folio"),
                ObservationKind.entries, listOf(workflow.name))
            return OperationOutcomeReviewer.evaluate(unit, requests,
                OperationOutcomeReader.observations(save("bundle.json", bundle)),
                OperationOutcomeReader.trust(save("trust.json", OperationObservationTrust(3, listOf(grant)))), now)
        } finally {
            root.deleteRecursively()
        }
    }

    private fun OperationOutcomeReview.expectCode(code: String, expected: OperationOutcomeState = OperationOutcomeState.VIOLATED) {
        assertEquals(expected, state, toString())
        assertTrue(results.any { it.code == code } || code in diagnostics, toString())
    }

    @Test fun everyRelayMustProveItsOwnInputAndOutputEvenWhenTheFinalAddressMatches() {
        val hop = Call("forward", "relay", "emitted", result = "forwarded")
        val next = hop.copy(id = "again", from = "forwarded", result = "next")
        val last = read.copy(from = "next")
        val valid = review(first, hop, next, last)
        assertEquals(OperationOutcomeState.SATISFIED, valid.state, valid.toString())
        assertEquals(listOf("lend", "forward", "again"), listOf(hop, next, last).map { call ->
            valid.results.single { it.id == call.id }.resourceLineage.single().producerInvocationId
        })
        assertTrue(valid.lifecycle.all { it.instanceId == "instance-emitted" && it.generation == 1 })
        for (binding in listOf("binding-forward", "binding-again")) {
            for (alter in listOf<(OperationObservation) -> OperationObservation?>(
                { null }, { it.copy(path = listOf("spare")) }, { it.copy(instanceId = "other") },
                { it.copy(resource = address.copy(key = "other")) }
            )) {
                val bad = review(first, hop, next, last) { claims ->
                    claims.mapNotNull { if (it.id == binding) alter(it) else it }
                }
                assertTrue(bad.state != OperationOutcomeState.SATISFIED, bad.toString())
            }
        }
        // An unused output still has a proof obligation.
        review(first, hop) { events -> events.filterNot { it.id == "binding-forward" } }
            .expectCode("OUTCOME_PRESERVED_OUTPUT_MISSING_OR_AMBIGUOUS", OperationOutcomeState.UNRESOLVED)
    }

    private val undo = change.copy(id = "undo")
    private val verify = read.copy(id = "verify")
    private val restore = CompensationRequirement("restore", CompensationKind.RESTORE,
        change.id, undo.id, read.id, verify.id, listOf("version", "locked"))
    private val initial = mapOf("version" to Json.mapper.readTree("19"), "locked" to Json.mapper.readTree("true"))
    private fun snapshots(
        claims: List<OperationObservation>, final: Map<String, JsonNode> = initial,
        baselineTime: String = at(6), restoredTime: String = at(51)
    ): List<OperationObservation> {
        fun state(call: Call, time: String, data: Map<String, JsonNode>) =
            claims.single { it.id == "result-${call.id}" }.copy(id = "state-${call.id}",
                kind = ObservationKind.STATE, presence = ResourceState.PRESENT, facts = data, observedAt = time)
        return claims + state(read, baselineTime, initial) + state(verify, restoredTime, final)
    }

    @Test fun restorationComparesIndependentTypedSnapshotsAndRejectsInterveningWrites() {
        fun run(vararg changes: Call, mutate: (List<OperationObservation>) -> List<OperationObservation>) =
            review(first, read, change, *changes, verify, compensations = listOf(restore), mutate = mutate)
        fun OperationOutcomeReview.proof() = requireNotNull(execution).compensations.single()
        val ok = run(undo) { snapshots(it) }
        assertEquals(OperationOutcomeState.SATISFIED, ok.state, ok.toString())
        assertEquals(listOf("open", "edit", "undo", "verify"), ok.proof().invocationIds)
        assertEquals(listOf("state-open", "state-verify"), ok.proof().observationIds)
        for (value in listOf("18", "\"19\"")) {
            val altered = run(undo) { snapshots(it, initial + ("version" to Json.mapper.readTree(value))) }
            assertEquals(OperationOutcomeState.VIOLATED, altered.state)
            assertEquals("OUTCOME_COMPENSATION_NOT_RESTORED", altered.proof().code)
        }
        assertEquals("OUTCOME_COMPENSATION_FACT_MISSING", run(undo) { snapshots(it, initial - "locked") }.proof().code)
        assertEquals("OUTCOME_COMPENSATION_STATE_TIME", run(undo) { snapshots(it, baselineTime = at(8)) }.proof().code)
        assertEquals("OUTCOME_COMPENSATION_STATE_TIME", run(undo) { snapshots(it, restoredTime = at(12)) }.proof().code)
        assertEquals("OUTCOME_COMPENSATION_INTERFERENCE", run(change.copy(id = "third"), undo) { snapshots(it) }.proof().code)
        assertEquals("OUTCOME_COMPENSATION_EFFECT", run(read.copy(id = "undo")) { snapshots(it) }.proof().code)
        assertEquals(OperationOutcomeState.UNRESOLVED, run(undo) { it }.state)
        assertEquals("OUTCOME_COMPENSATION_ORDER",
            review(first, read, undo, change, verify, compensations = listOf(restore)) { snapshots(it) }.proof().code)
        for (pairs in listOf(listOf(restore.copy(facts = emptyList())), listOf(restore.copy(baseline = verify.id)),
            listOf(restore, restore.copy(id = "duplicate")), listOf(restore.copy(recovery = "missing")))) {
            assertFailsWith<OutcomeInputException> { review(first, read, change, undo, verify, compensations = pairs) }
        }
    }

    @Test fun aFailedMutationNeedsItsExactRecoveryAndRestorationEvidence() {
        fun recovered(pair: CompensationRequirement, facts: Map<String, JsonNode> = initial) =
            review(first, read, change.copy(failed = true), undo, verify, recover = true,
                postconditions = mapOf(verify.id to initial.filterKeys { it == "locked" }),
                compensations = listOf(pair)) { snapshots(it, facts) }
        val link = restore.copy(recovery = "handler")
        val ok = recovered(link)
        assertEquals(OperationOutcomeState.SATISFIED, ok.state, ok.toString())
        assertEquals(ObservationStatus.FAILED, ok.results.single { it.id == "edit" }.observedStatus)
        assertEquals(OperationOutcomeState.SATISFIED, ok.execution!!.compensations.single().state)
        assertTrue(recovered(restore).state != OperationOutcomeState.SATISFIED)
        assertEquals(OperationOutcomeState.VIOLATED, recovered(link, initial + ("version" to Json.mapper.readTree("2"))).state)
    }

    @Test fun removalRequiresProofOfCreationAndDeclaredFinalState() {
        val cleanup = CompensationRequirement("cleanup", CompensationKind.REMOVE_CREATED, first.id, remove.id)
        val absent = mapOf("live" to Json.mapper.readTree("false"))
        assertEquals(OperationOutcomeState.UNRESOLVED, review(first, remove, compensations = listOf(cleanup)).state)
        fun check(live: Boolean, presence: ResourceState? = ResourceState.ABSENT) =
            review(first, remove, compensations = listOf(cleanup), postconditions = mapOf(remove.id to absent)) { claims ->
            claims + claims.single { it.id == "result-close" }.copy(id = "final", kind = ObservationKind.STATE,
                facts = mapOf("live" to Json.mapper.readTree(live.toString())), presence = presence, observedAt = at(51))
        }
        val ok = check(false)
        assertEquals(OperationOutcomeState.SATISFIED, ok.state, ok.toString())
        assertEquals(listOf("final"), ok.execution!!.compensations.single().observationIds)
        assertEquals(OperationOutcomeState.VIOLATED, check(true).state)
        assertEquals(OperationOutcomeState.VIOLATED, check(false, ResourceState.PRESENT).state)
        assertEquals(OperationOutcomeState.UNRESOLVED, check(false, null).state)
    }

    @Test fun signedExecutionOrderLinksDifferentModulesAndKeepsOneGenerationThroughRemoval() {
        val result = review(first, read, change, remove)
        assertEquals(OperationOutcomeState.SATISFIED, result.state, result.toString())
        assertFalse(result.executionAuthorized)
        val history = result.lifecycle
        assertEquals(listOf("lend", "open", "edit", "close"), history.map { it.invocationId })
        assertEquals(listOf(EffectOperation.CREATE, EffectOperation.READ, EffectOperation.UPDATE, EffectOperation.DELETE),
            history.map { it.operations.single() })
        assertEquals(listOf("request", "locator", "locator", "locator"), history.map { it.parameters.single() })
        assertEquals(ResourceState.ABSENT, history.first().before)
        assertTrue(history.drop(1).all { it.before == ResourceState.PRESENT })
        assertTrue(history.dropLast(1).all { it.after == ResourceState.PRESENT })
        assertEquals(ResourceState.ABSENT, history.last().after)
        assertTrue(history.all { it.resource == address && it.instanceId == "instance-emitted" && it.generation == 1 })
        for (call in result.results.filter { it.id != first.id }) {
            val edge = call.resourceLineage.single()
            assertEquals("lend", edge.producerInvocationId)
            assertEquals(listOf("address"), edge.path)
            assertEquals("binding-lend", edge.observationId)
        }
    }

    @Test fun matchingClaimsCannotReplaceTheDeclaredCreatorOutputOrItsProducer() {
        // The second output exists and has exactly the same type as the real one.
        review(first, read, output = "sibling").expectCode("OUTCOME_ALLOCATION_OUTPUT")
        review(first, read) { claims ->
            val decoy = claims.single { it.id == "result-open" }
            claims.map { if (it.kind == ObservationKind.ALLOCATION) it.copy(
                nodeId = decoy.nodeId, invocationId = decoy.invocationId, observedAt = decoy.observedAt) else it }
        }.expectCode("OUTCOME_ALLOCATION_PRODUCER_SLOT")
        review(first, read) { claims ->
            claims.filter { it.kind != ObservationKind.BINDING }
        }.expectCode("OUTCOME_RESOURCE_BINDING_MISSING_OR_AMBIGUOUS", OperationOutcomeState.UNRESOLVED)
        review(first, read) { claims ->
            claims.map { if (it.id == "result-open") it.copy(instanceId = "someone-else") else it }
        }.expectCode("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
    }

    @Test fun aSuccessfulResultCannotReviveADeletedGeneration() {
        for (call in listOf(read, change, remove.copy(id = "again"))) {
            val result = review(first, remove, call)
            result.expectCode("OUTCOME_RESOURCE_NOT_PRESENT")
            assertEquals("OUTCOME_RESOURCE_NOT_PRESENT", result.results.single { it.id == call.id }.code)
        }
    }

    @Test fun aSiblingProducerCannotReassertTheCreatorsSlotWithMatchingIdentity() {
        val lookup = read.copy(result = "sibling")
        fun assessment(source: String) = review(first, lookup, change.copy(from = source)) { claims ->
            val same = claims.single { it.id == "result-open" }
            claims + same.copy(id = "sibling-binding", kind = ObservationKind.BINDING, binding = "sibling", path = listOf("address"))
        }
        val original = assessment("emitted")
        assertEquals(OperationOutcomeState.SATISFIED, original.state, original.toString())
        assessment("sibling").expectCode("OUTCOME_ALLOCATION_PRODUCER_SLOT")
    }

    @Test fun aBindingCannotTransferOneAllocationSlotToAnotherResource() {
        // The signed identity now agrees with the second allocation, but the
        // actual value edge still points to the first allocation's output.
        review(first, second, reread.copy(from = first.resource)) { rows ->
            rows.map { claim ->
                if (claim.resourceId == second.resource || claim.id == "binding-lend")
                    claim.copy(resource = address.copy(key = "shelf-713"), resourceId = second.resource,
                        instanceId = "instance-${second.resource}")
                else claim
            }
        }.expectCode("OUTCOME_ALLOCATION_SLOT_ALIAS")
    }

    @Test fun finalPresenceBelongsToTheExactGenerationEvenWhenTheKeyWasReused() {
        fun run(state: ResourceState) = review(first, remove, second, reread) { claims ->
            claims + claims.single { it.id == "result-close" }.copy(id = "last", kind = ObservationKind.STATE,
                presence = state, observedAt = at(51))
        }
        val valid = run(ResourceState.ABSENT)
        assertEquals(OperationOutcomeState.SATISFIED, valid.state, valid.toString())
        run(ResourceState.PRESENT).expectCode("OUTCOME_PRESENCE_CONFLICT")
    }

    @Test fun anUpsertCannotAllocateANewGenerationThroughARetiredHandle() {
        val store = Call("record", "store", "emitted")
        val live = review(first, store)
        assertEquals(OperationOutcomeState.SATISFIED, live.state, live.toString())
        assertEquals(listOf(1, 1), live.lifecycle.map { it.generation })
        review(first, remove, store).expectCode("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
    }

    @Test fun anExpectedFailureDoesNotEstablishThatRemovalSucceeded() {
        val result = review(first, read, remove.copy(failed = true))
        result.expectCode("OUTCOME_RESOURCE_CHANGE_UNCONFIRMED", OperationOutcomeState.UNRESOLVED)
        assertEquals(ObservationStatus.FAILED, result.execution?.status)
        assertTrue(result.lifecycle.none { EffectOperation.DELETE in it.operations })
    }

    @Test fun authenticLocalObservationsDoNotEstablishAnUnauthenticatedHistory() {
        val result = review(first, read, change, remove, tamperRun = true)
        result.expectCode("OUTCOME_INVALID_SIGNATURE", OperationOutcomeState.UNRESOLVED)
        assertTrue(result.lifecycle.isEmpty())
    }

    @Test fun reuseRequiresAClosedGenerationANewInstanceAndItsOwnDataEdge() {
        val result = review(first, remove, second, reread)
        assertEquals(OperationOutcomeState.SATISFIED, result.state, result.toString())
        assertEquals(listOf(1, 1, 2, 2), result.lifecycle.map { it.generation })
        assertEquals("replace", result.results.single { it.id == reread.id }.resourceLineage.single().producerInvocationId)
        review(first, second, reread).expectCode("OUTCOME_RESOURCE_ALREADY_PRESENT")
        review(first, remove, second, reread) { claims ->
            claims.map { it.copy(instanceId = "replayed-instance") }
        }.expectCode("OUTCOME_ALLOCATION_ALIAS")
        // An old handle can still match all local claims for the original instance.
        review(first, remove, second, read).expectCode("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
        review(first, remove, second, reread.copy(from = first.resource)).expectCode("OUTCOME_RESOURCE_INSTANCE_MISMATCH")
    }
}
