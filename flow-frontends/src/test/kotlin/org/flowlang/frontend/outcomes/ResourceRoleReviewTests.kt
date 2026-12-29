// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.io.File
import java.time.Instant
import kotlin.test.*
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CompilationUnit
import org.flowlang.compiler.requireAccepted
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceState
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.intent.StandardCapability
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

/** Compare the same selection in historical, exact and aliased contracts. */
class ResourceRoleReviewTests {
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private val source = ResourceIdentity("west", "token", "x")
    private val selector = RequirementSelector(StandardCapability.DATA_SYNC)
    private val read = OperationOutcomeRequirement("read", selector, "input", "source",
        postconditions = emptyMap(), evidence = AttemptOutcomePolicy(ExpectedOperationStatus.SUCCEEDED))
    private val write = read.copy(id = "write", resource = "output", parameter = "destination")

    private fun compile(destination: String) = compile(StandardCapability.DATA_SYNC,
        """{source: {scope: west, type: token, key: x}, destination: {scope: west, type: token, key: "$destination"}}""")

    private fun compile(capability: StandardCapability, parameters: String): CompilationUnit {
        val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDirectory(File("modules")),
            StandardEnvironmentSafetyPolicyNotes.policy(File(".")))
        return IntentYamlFrontend(compiler).compileText("""
            intentVersion: "3.0"
            kind: FlowIntentDocument
            name: relay
            workflows:
              - name: main
                kind: CUSTOM
                body:
                  - {kind: operation, id: allow, capability: APPROVE}
                  - kind: operation
                    id: transfer
                    capability: ${capability.name}
                    requires: [allow]
                    params: $parameters
        """.trimIndent()).requireAccepted()
    }

    private fun contract(unit: CompilationUnit) = OperationOutcomeRequirements(2, unit.graphDigest.value,
        "run", "a".repeat(32), now.toString(), "observer",
        listOf(OutcomeResource("input", source, ResourceDisposition.SHARED),
            OutcomeResource("output", source.copy(key = "y"), ResourceDisposition.MANAGED, owner = "writer")),
        listOf(read, write), RunEvidenceRequirement("main", ExpectedOperationStatus.SUCCEEDED))

    private fun inspector(unit: CompilationUnit) = ResourceInspector(unit.graph, emptyList(), now)

    @Test fun exactReviewSelectsPortableRolesByDeclarationAndCombinesOnlyRuntimeAliases() {
        for (destination in listOf("x", "y")) {
            val unit = compile(destination)
            val task = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
            val review = ResourceEffectReview(inspector(unit), PortableResourceRoles(unit))
            fun effects(op: OperationOutcomeRequirement, address: ResourceIdentity) =
                review.effectsAt(task, op, address) { (it as ResourceOperand.Literal).identity }.map { it.operation }
            val both = listOf(EffectOperation.READ, EffectOperation.UPSERT)
            assertEquals(if (destination == "x") both else listOf(EffectOperation.READ), effects(read, source))
            assertEquals(if (destination == "x") both else listOf(EffectOperation.UPSERT),
                effects(write, source.copy(key = destination)))
            assertEquals("OUTCOME_CREATOR_RESOURCE_MISMATCH", assertFailsWith<Violation> {
                review.checkCreator(task, listOf(read))
            }.code)
            review.checkCreator(task, listOf(write))
            for (bad in listOf(read.copy(parameter = "other"), read.copy(path = listOf("key")))) {
                assertEquals("OUTCOME_UNBOUND_RESOURCE_OPERAND", assertFailsWith<UnresolvedOutcome> {
                    review.checkRole(task, bad)
                }.code)
            }
        }
    }

    @Test fun aPresenceClaimRequiresCompleteUnambiguousPortableRolesEvenWithoutModuleCalls() {
        val unit = compile("y")
        val task = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val contract = contract(unit)
        val state = OperationObservation(2, "state", "0".repeat(64), unit.graphDigest.value, "run", contract.challenge,
            ObservationKind.STATE, ObservationStatus.SUCCEEDED, task.id.value, source, now.toString(),
            "0".repeat(64), 1, invocationId = "observed", presence = ResourceState.PRESENT)
        fun review(vararg evidence: OperationObservation) =
            ResourceEffectReview.forRun(unit, contract, inspector(unit), evidence.toList()) { _, _ -> error("No allocations") }
        val historical = review()
        assertFalse(historical.exact)
        assertEquals(task.semantics.effects, historical.portableEffects(task))
        for (legacy in listOf(historical, ResourceEffectReview.forHistorical(unit, inspector(unit)))) {
            legacy.checkRole(task, read.copy(path = listOf("nested")))
            assertEquals("OUTCOME_CREATOR_RESOURCE_MISMATCH", assertFailsWith<Violation> {
                legacy.checkCreator(task, listOf(read))
            }.code)
            legacy.checkCreator(task, listOf(write.copy(path = listOf("nested"))))
        }
        val exact = review(state)
        assertTrue(exact.exact)
        assertNull(exact.portableEffects(task))
        fun diagnostics(vararg ops: OperationOutcomeRequirement) = exact.coverage(unit.graph,
            contract.copy(operations = ops.toList()), ops.map {
                OperationOutcomeResult(it.id, task.id.value, null, OperationOutcomeState.SATISFIED, "OUTCOME_NOT_REACHED")
            })
        assertTrue(diagnostics(write, read).isEmpty())
        assertEquals(listOf("OUTCOME_UNCOVERED_EFFECT_RESOURCE"), diagnostics(write))
        assertEquals(listOf("OUTCOME_AMBIGUOUS_RESOURCE_ROLE"), diagnostics(read, write, read.copy(id = "again")))
    }

    @Test fun anUnboundCreationCannotTurnItsDeclaredInputIntoAnAllocation() {
        val unit = compile(StandardCapability.BACKUP, "{subject: database, destination: repository}")
        val node = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val claim = read.copy(selector = RequirementSelector(StandardCapability.BACKUP), parameter = "subject")
        val historical = ResourceEffectReview.forHistorical(unit, inspector(unit))
        assertEquals(listOf(EffectOperation.READ), historical.roleEffects(node, claim).map { it.operation })
        assertEquals("OUTCOME_CREATOR_RESOURCE_MISMATCH", assertFailsWith<Violation> {
            historical.checkCreator(node, listOf(claim))
        }.code)
        val exact = ResourceEffectReview(inspector(unit), PortableResourceRoles(unit))
        assertEquals("OUTCOME_EFFECT_BINDING_UNRESOLVED", assertFailsWith<UnresolvedOutcome> {
            exact.checkRole(node, claim)
        }.code)
    }

    @Test fun skippedModuleRolesNeedADeclarationButNoBindingEvidence() {
        val fixture = ModuleResourceFixture(61)
        val unit = fixture.compile(fromInput = true).requireAccepted()
        val task = unit.graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val review = ResourceEffectReview.forRun(unit, contract(unit), inspector(unit), emptyList()) { _, _ ->
            error("Checking an unreached call must not resolve an allocation")
        }
        assertTrue(review.exact)
        val role = read.copy(selector = fixture.selector, parameter = fixture.input)
        review.checkRole(task, role)
        for (field in listOf("alternate", fixture.scope)) {
            assertEquals("OUTCOME_UNBOUND_RESOURCE_OPERAND", assertFailsWith<UnresolvedOutcome> {
                review.checkRole(task, role.copy(parameter = field))
            }.code)
        }
    }
}
