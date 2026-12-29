// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.io.File
import java.security.KeyPairGenerator
import java.security.Signature
import java.time.Instant
import java.util.Base64
import kotlin.io.path.createTempDirectory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalApprovalNode
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.requireAccepted
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceState
import org.flowlang.frontend.FrontendCompilerComposition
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

    private fun action(name: String, bucket: String, safety: String = "destructive: false", output: String = "{}") = """
        $name:
          kind: action
          operation: {name: ${name.uppercase()}, description: Handle a folio}
          targetTypes: [vault]
          input:
            locator: {type: map, required: true}
          output: $output
          effects: {$bucket: [{resource: folio, parameter: locator}]}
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
        mutate: (List<OperationObservation>) -> List<OperationObservation> = { it }
    ): OperationOutcomeReview {
        val root = createTempDirectory("folio-").toFile()
        fun save(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        val calls = itinerary.toList()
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
                        ${calls.joinToString("\n") { it.source() }}
                      }
                    }
                """.trimIndent())
            }
            val unit = FlowSourceFrontend(compiler).compile(source).requireAccepted()
            val workflow = unit.graph.workflows.single()
            val nodes = unit.graph.nodes.associateBy { it.id }
            val tasks = workflow.rootNodeIds.map(nodes::getValue).filterIsInstance<CanonicalTaskNode>()
            assertEquals(calls.size, tasks.size)
            val actual = calls.zip(tasks).toMap()
            fun selector(call: Call): RequirementSelector {
                val module = if (call.allocating) "lending" else "library"
                return RequirementSelector(ModuleCapability("$module:${call.action.uppercase()}"), workflow.name,
                    nodeId = actual.getValue(call).id.value)
            }

            // Neither declaration order nor ledger order is the order of effects.
            val contract = OperationOutcomeRequirements(3, unit.graphDigest.value, "visit", "a".repeat(32), at(0), "curator",
                resources = calls.filter { it.allocating }.reversed().map { call ->
                    OutcomeResource(call.resource, disposition = ResourceDisposition.CREATED_IN_RUN,
                        creator = selector(call), owner = "museum",
                        allocation = ResourceAllocation("gallery", "folio", call.resource, listOf(output), "shelf-"))
                },
                operations = calls.reversed().map { call ->
                    OperationOutcomeRequirement(call.id, selector(call), call.resource, call.parameter, postconditions = emptyMap(),
                        evidence = AttemptOutcomePolicy(call.expected))
                },
                execution = RunEvidenceRequirement(workflow.name, calls.last().expected))
            val requests = OperationOutcomeReader.requirements(save("requirements.json", contract))
            val approval = ObservedInvocation("gate", unit.graph.nodes.filterIsInstance<CanonicalApprovalNode>().single().id.value,
                1, at(1), at(2), ObservationStatus.SUCCEEDED)
            val events = calls.mapIndexed { index, call ->
                ObservedInvocation(call.id, actual.getValue(call).id.value, 1, at(3 + 2 * index), at(4 + 2 * index), call.status, call.errorId)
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
                    if (call.action != "consult") add(result.copy(id = "owner-${call.id}", kind = ObservationKind.OWNERSHIP,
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
