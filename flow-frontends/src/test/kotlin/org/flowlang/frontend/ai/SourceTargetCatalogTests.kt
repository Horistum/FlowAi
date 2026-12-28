// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.cli.Json

class SourceTargetCatalogTests {
    private val checkout = "fetch branch Canary-9 from https://example.org/R.git."
    private val request = AiIntentRequest("Write a Nimbus.plan to $checkout")

    private fun partial(text: String, catalog: SourceTargetCatalog) {
        val result = SourceGoalContract.inspect(AiIntentRequest(text), catalog)
        assertTrue(result.partial, text)
        assertNull(result.contract, text)
        assertNull(result.infrastructure, text)
        assertTrue(result.unconsumedClauses.isNotEmpty(), text)
    }

    @Test fun changingTheInstallationCannotRelabelCapturedOperations() {
        val declarations = mutableListOf("north")
        val outputs = mutableMapOf("north" to "Nimbus.plan")
        val original = SourceTargetCatalog.of(declarations, outputs)
        val contract = assertNotNull(SourceGoalContract.parse(request, original))
        val snapshot = RequestRequirementsReader.fromSource(contract, original)
        declarations.clear()
        outputs.clear()
        val alternate = SourceTargetCatalog.of(listOf("south"), mapOf("south" to "Nimbus.plan"))
        assertEquals("south", SourceGoalContract.parse(request, alternate)?.target)
        assertEquals("north", SourceGoalContract.parse(request, original)?.target)
        assertEquals(contract.requirements, snapshot.document())
        assertFailsWith<RequestRequirementsException> { RequestRequirementsReader.fromSource(contract, alternate) }
        val bytes = Json.mapper.writeValueAsBytes(contract.requirements)
        assertEquals(contract.requirements, RequestRequirementsReader.decode(bytes, original))
        assertFailsWith<RequestRequirementsException> { RequestRequirementsReader.decode(bytes) }
        partial(request.userText, SourceTargetCatalog.EMPTY)
        val portable = assertNotNull(SourceGoalContract.parse(AiIntentRequest(checkout)))
        assertNull(portable.target)
        assertEquals((contract as SourceGoalContract.Checkout).operation,
            assertIs<SourceGoalContract.Checkout>(portable).operation)
    }

    @Test fun ambiguousAliasesStayUnresolvedInBothRegistrationOrders() {
        val files = mapOf("north-bay" to "Nimbus.plan", "north_bay" to "nimbus.PLAN",
            "west" to "west.bin", "south" to "west pipeline", "the-west" to "The west.bin")
        for (ids in listOf(files.keys.toList(), files.keys.reversed())) {
            val catalog = SourceTargetCatalog.of(ids, files)
            for (label in listOf("north bay workflow", "Nimbus.plan", "west pipeline",
                "the west workflow", "the west.bin")) {
                partial("Write $label to $checkout", catalog)
            }
            assertEquals("west", SourceGoalContract.parse(AiIntentRequest("Write west.bin to $checkout"), catalog)?.target)
            partial("Create a Lost pipeline to deploy service to existing Lab using tool.", catalog)
        }
    }

    @Test fun verbatimHeadingsChangeOnlyTheTargetAndPreserveEvidence() {
        val ids = listOf("north-bay", "north_bay", "verify", "then", "a", "Build-X", "配布")
        val catalog = SourceTargetCatalog.of(ids)
        val steps = "1. Verify resource A\n2. Backup A to B"
        val portable = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(steps)))
        for (id in ids) {
            val request = AiIntentRequest("$id:\n$steps")
            val resolved = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(request, catalog))
            assertEquals(id, resolved.target)
            assertEquals(portable.operations, resolved.operations)
            assertEquals(portable.requirements.requirements.map { it.check }, resolved.requirements.requirements.map { it.check })
            assertTrue(resolved.requirements.requirements.all { it.sourceQuote in request.userText })
            assertEquals(resolved.requirements, RequestRequirementsReader.fromSource(resolved, catalog).document())
            partial(request.userText, SourceTargetCatalog.EMPTY)
        }
        val collision = SourceTargetCatalog.of(ids, mapOf("then" to "verify"))
        partial("verify:\n$steps", collision)
        partial("north bay:\n$steps", catalog)
        partial("Build-X:\n$steps\n3. Unresolved", catalog)
    }

    @Test fun anUninstalledNameCannotDropTheActionOrTurnIntoTheExplicitTool() {
        val catalog = SourceTargetCatalog.of(listOf("north"), mapOf("north" to "North Report.plan"))
        for (request in listOf(
            "Write a North Report.plan to $checkout",
            "Write North Report.plan with one checkout. Branch is Canary-9 and source is https://example.org/R.git."
        )) {
            assertEquals("north", SourceGoalContract.parse(AiIntentRequest(request), catalog)?.target)
            partial(request, SourceTargetCatalog.EMPTY)
        }
        for (prefix in listOf("North pipeline", "Write a North Report.plan", "North Report.plan")) {
            for (body in listOf("to deploy service to existing Lab using Tool", "for existing Lab with Tool",
                "on a new Lab using Tool")) {
                val placement = "$prefix $body."
                val active = assertNotNull(SourceGoalContract.inspect(AiIntentRequest(placement), catalog).infrastructure)
                assertEquals("north", active.orchestrationTarget)
                assertEquals("Tool", active.implementation)
                partial(placement, SourceTargetCatalog.EMPTY)
            }
        }
        for (body in listOf("Deploy service to existing Lab using Tool.", "Create a workflow for existing Lab with Tool.")) {
            val request = AiIntentRequest(body)
            val portable = assertNotNull(SourceGoalContract.inspect(request).infrastructure)
            assertNull(portable.orchestrationTarget)
            assertEquals(portable, SourceGoalContract.inspect(request, catalog).infrastructure)
        }
        for (note in listOf("Read the North Report.plan with colleagues.",
            "Write a memo about a pipeline.", "North pipeline status for the weekly meeting.",
            "Write a memo for the team with Alex.", "Take a note on maintenance with Alex.",
            "Write a report to discuss service on existing Lab using Tool.")) {
            val ordinary = SourceGoalContract.inspect(AiIntentRequest(note), catalog)
            assertFalse(ordinary.partial, note)
            assertNull(ordinary.contract)
            assertNull(ordinary.infrastructure)
        }
    }

    @Test fun anArtifactNamedAfterAContainerCannotClaimAGenericScope() {
        for (noun in listOf("pipeline", "workflow")) {
            val catalog = SourceTargetCatalog.of(listOf("north"), mapOf("north" to noun))
            for (prefix in listOf("Create a", "Create", "Prepare the")) {
                val request = AiIntentRequest("$prefix $noun for AKS with Terraform.")
                val portable = assertNotNull(SourceGoalContract.inspect(request).infrastructure)
                assertNull(portable.orchestrationTarget)
                assertEquals(portable, SourceGoalContract.inspect(request, catalog).infrastructure)
            }
            assertEquals("north", SourceGoalContract.parse(AiIntentRequest("Write north $noun to $checkout"), catalog)?.target)
        }
    }

    @Test fun grammaticalArticlesDoNotSelectTargetsWithTheSameSpelling() {
        val ids = listOf("a", "an", "the", "our")
        val catalog = SourceTargetCatalog.of(ids)
        for (id in ids) {
            val goal = AiIntentRequest("Create $id pipeline for AKS with Terraform.")
            val scope = assertNotNull(SourceGoalContract.inspect(goal, catalog).infrastructure, id)
            assertNull(scope.orchestrationTarget, id)
            assertEquals("Terraform", scope.implementation)
            assertEquals(id, SourceGoalContract.parse(AiIntentRequest("Write an $id pipeline to $checkout"), catalog)?.target)
        }
    }

    @Test fun listHeadingMustHaveOneConsistentReading() {
        val steps = "1. Verify resource A\n2. Backup A to B"
        val heading = "Write west pipeline:\n$steps"
        for (id in listOf("write-west", "west")) {
            val only = SourceTargetCatalog.of(listOf(id))
            assertEquals(id, SourceGoalContract.parse(AiIntentRequest(heading), only)?.target)
        }
        for (ids in listOf(listOf("west", "write-west"), listOf("write-west", "west"))) {
            partial(heading, SourceTargetCatalog.of(ids))
        }
        partial("west pipeline:\n$steps", SourceTargetCatalog.of(listOf("west", "west pipeline")))
    }

    @Test fun badInventoryCannotAttachAnUndeclaredOrUnsafeName() {
        assertFailsWith<IllegalArgumentException> { SourceTargetCatalog.of(listOf("x", "x")) }
        assertFailsWith<IllegalArgumentException> { SourceTargetCatalog.of(listOf("x"), mapOf("y" to "x")) }
        for (bad in listOf("", " ", ".", "..", " name", "name ", "a\nb", "a/b", "a\\b")) {
            assertFailsWith<IllegalArgumentException>(bad) { SourceTargetCatalog.of(listOf("x"), mapOf("x" to bad)) }
        }
    }
}
