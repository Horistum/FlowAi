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
import kotlin.test.*
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalDependencyEdge
import org.flowlang.compiler.CanonicalDependencyEvidence
import org.flowlang.compiler.CanonicalDependencyKind
import org.flowlang.compiler.CanonicalDependencyResolution
import org.flowlang.compiler.CanonicalNodeId
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.requireAccepted

/** Compare signed operation-local and invocation-aware evidence against the same graph. */
class ModuleResourceOutcomeTests {
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private val keys = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    private fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)
    private fun ago(seconds: Long) = now.minusSeconds(seconds).toString()

    private fun ModuleResourceFixture.contract(unit: CompilationUnit, version: Int): OperationOutcomeRequirements {
        val evidence = if (version >= 2) AttemptOutcomePolicy(ExpectedOperationStatus.SUCCEEDED) else null
        return OperationOutcomeRequirements(
            version, unit.graphDigest.value, "sample", "a".repeat(32), ago(60), "reviewer",
            resources = listOf(
                OutcomeResource("origin", upstream, ResourceDisposition.SHARED),
                OutcomeResource("archive", downstream, ResourceDisposition.MANAGED, owner = "curators")
            ),
            operations = listOf(
                OperationOutcomeRequirement("capture", selector, "origin", input, postconditions = facts, evidence = evidence),
                OperationOutcomeRequirement("store", selector, "archive", output, postconditions = facts, evidence = evidence)
            ),
            execution = if (version >= 2) RunEvidenceRequirement("route", ExpectedOperationStatus.SUCCEEDED) else null
        )
    }

    private fun review(
        unit: CompilationUnit,
        contract: OperationOutcomeRequirements,
        observe: (List<OperationObservation>) -> List<OperationObservation> = { it }
    ): OperationOutcomeReview {
        val root = createTempDirectory("module-outcomes-").toFile()
        fun file(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        try {
            val requests = OperationOutcomeReader.requirements(file("review.json", contract))
            val node = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
            val version = contract.formatVersion
            val capture = "synthetic field reading".toByteArray()
            val sha = OperationOutcomeReader.sha256(capture)
            fun sign(data: Any): SignedOperationObservation {
                val payload = Json.mapper.writeValueAsBytes(data)
                val signer = Signature.getInstance("Ed25519").apply {
                    initSign(keys.private)
                    update(if (data is OperationRunObservation)
                        OperationObservationAuthentication.runSigningBytes("reader", payload, version)
                    else OperationObservationAuthentication.signingBytes("reader", payload, version))
                }
                return SignedOperationObservation("reader", encode(payload), encode(signer.sign()), encode(capture))
            }
            val event = ObservedInvocation("turn", node.id.value, 1, ago(40), ago(30), ObservationStatus.SUCCEEDED)
            val history = if (version >= 2) sign(OperationRunObservation(
                version, "trace", requests.source.sha256, contract.graphDigest, contract.runId, contract.challenge,
                "route", contract.startedAt, ago(20), true, ObservationStatus.SUCCEEDED,
                sourceSha256 = sha, sourceSizeBytes = capture.size, invocations = listOf(event)
            )) else null
            val claims = contract.resources.filter { it.identity != null }.flatMap { resource ->
                val result = OperationObservation(
                    version, "result-" + resource.id, requests.source.sha256, contract.graphDigest, contract.runId,
                    contract.challenge, ObservationKind.RESULT, event.status, event.nodeId, requireNotNull(resource.identity),
                    event.completedAt, sha, capture.size, invocationId = if (version >= 2) event.id else null
                )
                val state = result.copy(id = "state-" + resource.id, kind = ObservationKind.STATE, observedAt = ago(10),
                    facts = mapOf("available" to Json.mapper.nodeFactory.booleanNode(true)))
                listOfNotNull(result, state, resource.owner?.let {
                    result.copy(id = "owner-" + resource.id, kind = ObservationKind.OWNERSHIP, owner = it, observedAt = ago(45))
                })
            }
            val bundle = OperationObservationBundle(version, observe(claims).map(::sign), history)
            val grant = ObservationGrant("reader", encode(keys.public.encoded), listOf("north", "south"),
                contract.resources.map { it.identity?.type ?: requireNotNull(it.allocation).type }.distinct(),
                listOf(ObservationKind.RESULT, ObservationKind.STATE, ObservationKind.OWNERSHIP, ObservationKind.BINDING,
                    ObservationKind.CREATION),
                if (version >= 2) listOf("route") else emptyList())
            return OperationOutcomeReviewer.evaluate(unit, requests,
                OperationOutcomeReader.observations(file("observations.json", bundle)),
                OperationOutcomeReader.trust(file("trust.json", OperationObservationTrust(version, listOf(grant)))), now)
                .also { assertFalse(it.executionAuthorized) }
        } finally {
            root.deleteRecursively()
        }
    }

    @Test fun aNodePinNarrowsSelectionWithoutReplacingTheRequiredOperation() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile().requireAccepted()
        val nodeId = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single().id.value
        for (version in 1..2) {
            val base = fixture.contract(unit, version)
            fun select(id: String, workflow: String) = review(unit, base.copy(
                operations = base.operations.map { it.copy(selector = it.selector.copy(nodeId = id, workflow = workflow)) }
            ))
            assertEquals(OperationOutcomeState.SATISFIED, select(nodeId, "route").state)
            assertEquals(OperationOutcomeState.UNRESOLVED, select(nodeId + "other", "route").state)
            assertEquals(OperationOutcomeState.UNRESOLVED, select(nodeId, "other").state)
        }
    }

    @Test fun anUnresolvedLocalValueCannotFallBackToAnInputOfTheSameName() {
        val fixture = ModuleResourceFixture()
        val graph = fixture.compile(fromInput = true).requireAccepted().graph
        val node = graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val local = CanonicalDependencyEdge(targetNodeId = node.id, kind = CanonicalDependencyKind.VALUE,
            channel = "incoming", evidence = CanonicalDependencyEvidence.DATA_REFERENCE,
            resolution = CanonicalDependencyResolution.UNRESOLVED)
        val ambiguous = local.copy(resolution = CanonicalDependencyResolution.AMBIGUOUS,
            candidates = listOf(CanonicalNodeId("first"), CanonicalNodeId("second")))
        for (edge in listOf(local, ambiguous)) {
            val inspector = ResourceInspector(graph.copy(dependencyEdges = listOf(edge)), emptyList(), now)
            val failure = assertFailsWith<UnresolvedOutcome> {
                inspector.operand(node, fixture.input, emptyList(), inputType = "map")
            }
            assertEquals("OUTCOME_RESOURCE_VALUE_EDGE", failure.code)
        }
    }

    @Test fun changingOneResourceDoesNotMakeAnUnrelatedReadRequireOwnership() {
        val fixture = ModuleResourceFixture(7)
        val unit = fixture.compile().requireAccepted()
        for (version in 1..2) {
            val contract = fixture.contract(unit, version)
            val accepted = review(unit, contract)
            assertEquals(OperationOutcomeState.SATISFIED, accepted.state, accepted.toString())
            assertEquals(listOf(fixture.upstream, fixture.downstream), accepted.results.map { it.resource })
            assertFalse("owner-archive" in accepted.results.first().observationIds)
            assertContains(accepted.results.last().observationIds, "owner-archive")
            if (version == 1) {
                assertTrue(accepted.lifecycle.isEmpty())
            } else {
                assertEquals(OperationOutcomeState.SATISFIED, accepted.execution?.state)
                val addresses = accepted.lifecycle.associateBy { it.parameters.single() }
                assertEquals(setOf(fixture.input, fixture.output), addresses.keys)
                assertEquals(fixture.upstream, addresses.getValue(fixture.input).resource)
                assertEquals(fixture.downstream, addresses.getValue(fixture.output).resource)
                assertTrue(accepted.lifecycle.all { it.generation == 1 && it.instanceId == null })
            }
            val drift = review(unit, contract) { claims ->
                claims.map { if (it.kind == ObservationKind.OWNERSHIP) it.copy(owner = "stranger") else it }
            }
            assertEquals(OperationOutcomeState.SATISFIED, drift.results.first().state)
            assertEquals(OperationOutcomeState.VIOLATED, drift.state)
            assertEquals("OUTCOME_OWNER_MISMATCH", drift.results.last().code)
        }
    }

    @Test fun aSuccessfulInvocationCannotHideTheWriteOrSubstituteAnEqualValuedField() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile().requireAccepted()
        for (version in 1..2) {
            val contract = fixture.contract(unit, version)
            val read = contract.operations.first()
            val write = contract.operations.last()
            for (roles in listOf(listOf(read), listOf(read, write.copy(parameter = "alternateKey")),
                    listOf(read, write.copy(path = listOf("key"))))) {
                val result = review(unit, contract.copy(operations = roles))
                assertEquals(OperationOutcomeState.UNRESOLVED, result.state, result.toString())
                assertEquals(OperationOutcomeState.SATISFIED, result.results.first().state)
                assertContains(result.diagnostics, "OUTCOME_UNCOVERED_EFFECT_RESOURCE")
                if (version >= 2) assertEquals(OperationOutcomeState.SATISFIED, result.execution?.state)
            }
        }
    }

    @Test fun aSharedReadCannotMaskAWritingAliasOrSubstituteAnotherResourceType() {
        val fixture = ModuleResourceFixture()
        val aliased = fixture.compile(scopeValue = "north").requireAccepted()
        assertIs<CompilationResult.Rejected>(fixture.compile(addressType = "other"))
        for (version in 1..2) {
            val contract = fixture.contract(aliased, version)
            val result = review(aliased, contract.copy(resources = contract.resources.take(1),
                operations = contract.operations.map { it.copy(resource = "origin") }))
            assertEquals(OperationOutcomeState.VIOLATED, result.state, result.toString())
            assertTrue(result.results.all { it.code == "OUTCOME_SHARED_RESOURCE_CHANGE" })
        }
    }

    @Test fun creationRequiresTheRightOperandAndMustPrecedeConsumption() {
        val fixture = ModuleResourceFixture()
        fun created(unit: CompilationUnit, version: Int, alias: Boolean, seconds: Long, target: String = "origin"): OperationOutcomeReview {
            val contract = fixture.contract(unit, version)
            val resources = if (alias) contract.resources.take(1) else contract.resources
            val request = contract.copy(
                resources = resources.map { if (it.id == target)
                    it.copy(disposition = ResourceDisposition.CREATED_IN_RUN, creator = fixture.selector, owner = null) else it },
                operations = contract.operations.map { if (alias) it.copy(resource = "origin") else it }
            )
            return review(unit, request) { claims ->
                claims + claims.single { it.id == "result-$target" }.copy(kind = ObservationKind.CREATION, id = "creation", created = true,
                    observedAt = ago(seconds))
            }
        }
        val distinct = fixture.compile().requireAccepted()
        val alias = fixture.compile(scopeValue = "north").requireAccepted()
        for (version in 1..2) {
            val invalid = created(distinct, version, false, 35)
            assertEquals("OUTCOME_CREATOR_RESOURCE_MISMATCH", invalid.results.first().code)
            val accepted = created(distinct, version, false, 35, target = "archive")
            assertEquals(OperationOutcomeState.SATISFIED, accepted.state, accepted.toString())
            val shared = created(alias, version, true, 35)
            if (version == 2) {
                // A proven creation requires absence. A simultaneous read of
                // the same address needs presence. The effects have no order.
                assertEquals(OperationOutcomeState.VIOLATED, shared.state)
                assertEquals(listOf("OUTCOME_RESOURCE_INCOMPATIBLE_EFFECTS"), shared.diagnostics)
                val event = accepted.lifecycle.single { it.parameters == listOf(fixture.output) }
                assertEquals("ABSENT", event.before.name)
                assertEquals(listOf("UPSERT"), event.operations.map { it.name })
            } else {
                // Version 1 has no invocation history or lifecycle proof.
                assertEquals(OperationOutcomeState.SATISFIED, shared.state)
            }
            val late = created(alias, version, true, 25)
            assertEquals(OperationOutcomeState.UNRESOLVED, late.state, late.toString())
            assertEquals(if (version == 1) "OUTCOME_CREATION_AFTER_CONSUMPTION" else "OUTCOME_CREATION_TIME",
                late.results.first().code)
        }
    }

    @Test fun aSecondClaimForTheSameRoleCannotChooseTheGenerationByOrder() {
        val fixture = ModuleResourceFixture(35)
        val unit = fixture.compile().requireAccepted()
        val contract = fixture.contract(unit, 2)
        val duplicate = contract.operations.first().copy(id = "duplicate")
        for (operations in listOf(contract.operations + duplicate, listOf(duplicate) + contract.operations)) {
            val result = review(unit, contract.copy(operations = operations))
            assertEquals(OperationOutcomeState.UNRESOLVED, result.state)
            assertContains(result.diagnostics, "OUTCOME_AMBIGUOUS_RESOURCE_ROLE")
            assertTrue(result.lifecycle.isEmpty())
        }
    }

    @Test fun anInputRoleCannotAssertTheAllocationOfAnUnknownOutput() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile().requireAccepted()
        val base = fixture.contract(unit, 3)
        val contract = base.copy(resources = base.resources.map { resource ->
            val address = requireNotNull(resource.identity)
            OutcomeResource(resource.id, disposition = ResourceDisposition.CREATED_IN_RUN, creator = fixture.selector,
                owner = "curators", allocation = ResourceAllocation(address.scope, address.type, resource.id, keyPrefix = ""))
        })
        val result = review(unit, contract)
        assertEquals(OperationOutcomeState.SATISFIED, result.execution?.state, result.toString())
        assertEquals(OperationOutcomeState.UNRESOLVED, result.state)
        assertTrue(result.results.all { it.code == "OUTCOME_ALLOCATION_CREATOR_UNBOUND" }, result.toString())
    }

    @Test fun aDynamicMapNeedsAUniqueBindingToItsActualInput() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile(fromInput = true).requireAccepted()
        val contract = fixture.contract(unit, 1)
        val missing = review(unit, contract)
        assertEquals(OperationOutcomeState.UNRESOLVED, missing.state)
        assertTrue(missing.results.any { it.code == "OUTCOME_RESOURCE_BINDING_MISSING_OR_AMBIGUOUS" }, missing.toString())
        fun bound(name: String, request: OperationOutcomeRequirements = contract) = review(unit, request) { claims ->
            claims + claims.first().copy(kind = ObservationKind.BINDING, nodeId = null, id = "source-input",
                binding = name, observedAt = ago(50))
        }
        assertEquals(OperationOutcomeState.UNRESOLVED, bound("runtimeValue").state)
        val otherType = contract.copy(resources = contract.resources.map {
            if (it.id == "origin") it.copy(identity = fixture.upstream.copy(type = "other")) else it
        })
        val mismatch = bound("incoming", otherType)
        assertEquals(OperationOutcomeState.VIOLATED, mismatch.state, mismatch.toString())
        assertTrue(mismatch.results.any { it.code == "OUTCOME_RESOURCE_TYPE_MISMATCH" })
        val accepted = bound("incoming")
        assertEquals(OperationOutcomeState.SATISFIED, accepted.state, accepted.toString())
        assertContains(accepted.results.first().observationIds, "source-input")
    }
}
