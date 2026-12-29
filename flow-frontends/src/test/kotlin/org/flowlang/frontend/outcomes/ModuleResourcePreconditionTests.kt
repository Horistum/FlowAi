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
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.intent.ModuleCapability

/** The reviewer and observer know the intended addresses independently of the installed effect declarations. */
class ModuleResourcePreconditionTests {
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private val keys = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
    private fun encode(bytes: ByteArray) = Base64.getEncoder().encodeToString(bytes)

    private fun ModuleResourceFixture.contract(unit: CompilationUnit) = OperationPreconditionRequirements(
        1, unit.graphDigest.value, "reading", "a".repeat(32), now.minusSeconds(15).toString(),
        now.plusSeconds(60).toString(), "reviewer",
        resources = listOf(
            PreconditionResource("origin", upstream, "first", PreconditionResourceDisposition.SHARED),
            PreconditionResource("archive", downstream, "second", PreconditionResourceDisposition.MANAGED, "curators")
        ),
        operations = listOf(
            OperationPrecondition("capture", selector, "origin", input, facts = facts, maxAgeSeconds = 15),
            OperationPrecondition("store", selector, "archive", output, facts = facts)
        )
    )

    private fun review(
        unit: CompilationUnit,
        contract: OperationPreconditionRequirements,
        observe: (PreconditionObservation) -> PreconditionObservation = { it }
    ): OperationPreconditionReview {
        val root = createTempDirectory("module-resources-").toFile()
        fun file(name: String, data: Any) = File(root, name).apply { writeBytes(Json.mapper.writeValueAsBytes(data)) }
        try {
            val requests = OperationPreconditionReader.requirements(file("review.json", contract))
            val node = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
            val signed = contract.operations.reversed().map { op ->
                val expected = contract.resources.single { it.id == op.resource }
                val source = Json.mapper.writeValueAsBytes(expected)
                val claim = PreconditionObservation(
                    1, "proof-" + op.id, requests.source.sha256, contract.graphDigest, contract.assessmentId,
                    contract.challenge, op.id, node.id.value, expected.identity, ObservationStatus.SUCCEEDED,
                    now.minusSeconds(5).toString(), OperationOutcomeReader.sha256(source), source.size,
                    expected.instanceId, expected.owner, op.facts
                )
                val payload = Json.mapper.writeValueAsBytes(observe(claim))
                val signer = Signature.getInstance("Ed25519").apply {
                    initSign(keys.private)
                    update(OperationPreconditionAuthentication.signingBytes("reader", payload))
                }
                SignedOperationObservation("reader", encode(payload), encode(signer.sign()), encode(source))
            }
            val grant = PreconditionObservationGrant("reader", encode(keys.public.encoded),
                listOf("north", "south"), contract.resources.map { it.identity.type }.distinct())
            return OperationPreconditionReviewer.evaluate(unit, requests,
                OperationPreconditionReader.observations(file("proof.json", PreconditionObservationBundle(1, signed))),
                OperationPreconditionReader.trust(file("trust.json", PreconditionObservationTrust(1, listOf(grant)))), now)
                .also { assertFalse(it.executionAuthorized) }
        } finally {
            root.deleteRecursively()
        }
    }

    private fun assertInvalidOperand(
        result: CompilationResult,
        parameter: String,
        code: String = "BINDING_RESOURCE_OPERAND_INVALID"
    ) {
        val rejection = assertIs<CompilationResult.Rejected>(result).rejection
        assertTrue(rejection.diagnostics.any { it.code == code && "'$parameter'" in it.message },
            rejection.diagnostics.toString())
    }

    @Test fun aMapMustSpecifyExactlyOnePublicAddressOfTheDeclaredType() {
        val fixture = ModuleResourceFixture(5)
        val type = fixture.category
        for (address in listOf(
            "{type: $type, key: item}",
            "{scope: north, type: $type, key: item, extra: other}",
            "{scope: north, type: 'ref:runtimeValue', key: item}",
            "{scope: north, type: $type, key: 12}",
            "{scope: north, type: $type, key: 'secret:TOKEN'}",
            "{scope: 'secret:TOKEN', type: $type, key: item}",
            "{scope: ' ', type: $type, key: item}",
            "{scope: north, type: $type, key: 'ref:runtimeValue.bad-name'}",
            "'ref:runtimeValue[0]'"
        )) {
            assertInvalidOperand(fixture.compile(addressLiteral = address), fixture.input)
        }
    }

    @Test fun splitKeysAndScopesShareTheSamePublicScalarAndReferenceRules() {
        val fixture = ModuleResourceFixture()
        val limit = "x".repeat(1000)
        fixture.compile(keyValue = limit, scopeValue = limit).requireAccepted()
        for (value in listOf(" ", limit + "x", "secret:TOKEN", "ref:runtimeValue.1key", "ref:runtimeValue?.key")) {
            assertInvalidOperand(fixture.compile(keyValue = value), fixture.output)
            assertInvalidOperand(fixture.compile(scopeValue = value), fixture.scope)
        }
    }

    @Test fun rawFlowCannotBypassTheAddressChecksBySkippingIntentValidation() {
        val fixture = ModuleResourceFixture(8)
        val address = """{scope: "north", type: "${fixture.category}", key: "item"}"""
        fixture.compileSource(address).requireAccepted()
        val code = "RESOURCE_OPERAND_INVALID"
        for (invalid in listOf(address.replace(fixture.category, "another"), address.replace("\"item\"", "false"),
                address.replace("\"north\"", "secret(\"TOKEN\")"), "site?.value")) {
            assertInvalidOperand(fixture.compileSource(invalid), fixture.input, code)
        }
        for (invalid in listOf("\" \"", "secret(\"TOKEN\")", "site?.area", "site[0]")) {
            assertInvalidOperand(fixture.compileSource(address, invalid), fixture.scope, code)
        }
    }

    @Test fun signedSnapshotsResolveTheTwoAddressesDespiteEqualKeysAndRenamedFields() {
        repeat(4) { tag ->
            val fixture = ModuleResourceFixture(tag)
            val unit = fixture.compile().requireAccepted()
            val result = review(unit, fixture.contract(unit))
            assertEquals(OperationOutcomeState.SATISFIED, result.state, result.toString())
            assertEquals(listOf("north", "south"), result.results.map { it.resource.scope })
            assertEquals(listOf("proof-capture", "proof-store"), result.results.map { it.observationIds.single() })
            assertEquals(now.plusSeconds(10).toString(), result.validUntil)
        }
    }

    @Test fun graphIdentityCommitsToReadKeyAndScopeRolesEvenForIdenticalValues() {
        val fixture = ModuleResourceFixture()
        val original = fixture.compile().requireAccepted()
        val contract = fixture.contract(original)
        assertEquals(original.graphDigest, fixture.compile().requireAccepted().graphDigest)
        val variants = listOf(
            fixture.compile(read = "alternate").requireAccepted(),
            fixture.compile(write = "alternateKey").requireAccepted(),
            fixture.compile(zone = "alternateArea").requireAccepted()
        )
        for (changed in variants) {
            assertEquals(original.executionPlan.tasks.single().params, changed.executionPlan.tasks.single().params)
            assertNotEquals(original.graphDigest, changed.graphDigest)
            val failure = assertFailsWith<PreconditionInputException> { review(changed, contract) }
            assertEquals("PRECONDITION_GRAPH_MISMATCH", failure.code)
        }
    }

    @Test fun aSignedObservationForTheSameKeyInAnotherScopeCannotProveTheWrite() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile().requireAccepted()
        val contract = fixture.contract(unit)
        val drift = review(unit, contract) { observation ->
            if (observation.requirementId == "store") observation.copy(resource = observation.resource.copy(scope = "north"))
            else observation
        }
        assertEquals(OperationOutcomeState.SATISFIED, drift.results.first().state)
        assertEquals("PRECONDITION_RESOURCE_MISMATCH", drift.results.last().code)
        assertEquals(OperationOutcomeState.VIOLATED, drift.state)
        assertNull(drift.validUntil)
        val other = RequirementSelector(ModuleCapability("different-owner:RELAY_0"))
        val wrongOwner = review(unit, contract.copy(operations = contract.operations.map { it.copy(selector = other) }))
        assertEquals(OperationOutcomeState.UNRESOLVED, wrongOwner.state)
        assertTrue(wrongOwner.results.all { it.code == "PRECONDITION_NONUNIQUE_OPERATION" })
    }

    @Test fun evenAuthenticatedDecoysAndIncompleteCoverageCannotDischargeTheActualWrite() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile().requireAccepted()
        val contract = fixture.contract(unit)
        val capture = contract.operations.first()
        val store = contract.operations.last()
        for (decoy in listOf(store.copy(parameter = "alternateKey"), store.copy(path = listOf("key")))) {
            val result = review(unit, contract.copy(operations = listOf(capture, decoy)))
            assertEquals(OperationOutcomeState.UNRESOLVED, result.state, result.toString())
            assertEquals("PRECONDITION_UNBOUND_RESOURCE_OPERAND", result.results.last().code)
            assertContains(result.diagnostics, "PRECONDITION_UNCOVERED_EFFECT_RESOURCE")
        }
        val onlyRead = contract.copy(resources = contract.resources.take(1), operations = listOf(capture))
        val partial = review(unit, onlyRead)
        assertEquals(OperationOutcomeState.SATISFIED, partial.results.single().state)
        assertEquals(OperationOutcomeState.UNRESOLVED, partial.state)
        assertContains(partial.diagnostics, "PRECONDITION_UNCOVERED_EFFECT_RESOURCE")
    }

    @Test fun aSecondReadOfTheSameTypeAndAddressStillRequiresItsOwnOperandEvidence() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile(anotherRead = true).requireAccepted()
        val contract = fixture.contract(unit)
        val partial = review(unit, contract)
        assertEquals(OperationOutcomeState.UNRESOLVED, partial.state, partial.toString())
        assertContains(partial.diagnostics, "PRECONDITION_UNCOVERED_EFFECT_RESOURCE")
        val second = contract.operations.first().copy(id = "again", parameter = "alternate")
        val full = review(unit, contract.copy(operations = contract.operations + second))
        assertEquals(OperationOutcomeState.SATISFIED, full.state, full.toString())
    }

    @Test fun addressesAliasAcrossRepresentationsAndSharedWritesAreViolations() {
        val fixture = ModuleResourceFixture()
        val unit = fixture.compile(scopeValue = "north").requireAccepted()
        val expected = fixture.contract(unit)
        val redirected = review(unit, expected)
        assertEquals(OperationOutcomeState.VIOLATED, redirected.state)
        assertEquals("PRECONDITION_RESOURCE_MISMATCH", redirected.results.last().code)
        val aliased = expected.copy(resources = expected.resources.take(1),
            operations = expected.operations.map { it.copy(resource = "origin") })
        val result = review(unit, aliased)
        assertEquals(OperationOutcomeState.VIOLATED, result.state)
        assertTrue(result.results.all { it.code == "PRECONDITION_SHARED_RESOURCE_CHANGE" }, result.toString())
    }

    @Test fun labelsOnlyAndUnresolvedRuntimeValuesRemainUnprovenWithMatchingSnapshots() {
        val fixture = ModuleResourceFixture()
        val cases = listOf(
            fixture.compile(labelsOnly = true),
            fixture.compile(scopeValue = "ref:runtimeValue"),
            fixture.compile(keyValue = "ref:runtimeValue")
        )
        for (compiled in cases) {
            val unit = compiled.requireAccepted()
            val result = review(unit, fixture.contract(unit))
            assertEquals(OperationOutcomeState.UNRESOLVED, result.state, result.toString())
            assertNull(result.validUntil)
            assertTrue(result.diagnostics.isNotEmpty())
        }
    }
}
