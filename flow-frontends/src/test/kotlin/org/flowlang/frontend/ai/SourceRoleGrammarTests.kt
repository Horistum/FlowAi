// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.random.Random
import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.intent.StandardCapability

class SourceRoleGrammarTests {
    private fun inspect(text: String, catalog: SourceTargetCatalog = SourceTargetCatalog.EMPTY) =
        SourceGoalContract.inspect(AiIntentRequest(text), catalog)

    @Test fun checkoutFieldsOwnTheirOriginalOperandsRegardlessOfOrderAndWhitespace() {
        val random = Random(41301)
        repeat(64) { index ->
            val branch = "Then-$index/Mixed.Case"
            val url = "https://example.org/Branch-$index/If-Existing.git"
            val id = "build-" + random.nextInt(1_000_000)
            val file = "bundle-${random.nextInt(1_000_000)}.spec"
            val catalog = SourceTargetCatalog.of(listOf(id), mapOf(id to file))
            val target = listOf(file, "$id pipeline", id.replace('-', ' ') + " workflow").random(random)
            val action = listOf("Prepare", "Please generate", "Give me", "Write").random(random)
            val amount = listOf("one", "a single").random(random)
            val source = listOf("source", "repository", "repository URL").random(random)
            val operands = listOf("The $source is $url", "the branch is $branch").shuffled(random)
            val text = "$action a $target with $amount Git checkout. " + operands.joinToString(" and ") + "."
            val original = text.replace(" ", listOf(" ", "\t", "   ").random(random))
            val contract = assertIs<SourceGoalContract.Checkout>(inspect(original, catalog).contract)
            assertEquals(id, contract.target)
            assertNull(inspect(original).contract)
            assertEquals(mapOf("url" to url, "branch" to branch), contract.operation.parameters)
            assertTrue(contract.requirements.requirements.all { it.sourceQuote in original })
            for (bad in listOf(text.replace("and", "or"), "$text Only after approval.",
                "$text Then verify resource Other.", "$text This checkout is the only step. Then deploy.",
                text.removeSuffix(".") + " and the branch is Other.", text.replace(branch, "HEAD"))) {
                assertNull(inspect(bad, catalog).contract, bad)
            }
        }
    }

    @Test fun anExclusiveScopeIdentifiesTheSameActivityOnEitherSide() {
        val catalog = SourceTargetCatalog.of(listOf("rehearsal"), mapOf("rehearsal" to "out.spec"))
        val base = "Generate an out.spec with one checkout. Branch is topic and source is https://example.org/R.git."
        val reference = assertIs<SourceGoalContract.Checkout>(inspect(base, catalog).contract)
        for (activity in listOf("this checkout", "that Git checkout", "retrieving the repository")) {
            for (bound in listOf("the whole workflow", "the only operation", "the sole task")) {
                for (tail in listOf("$activity is $bound", "$bound is $activity")) {
                    val contract = assertIs<SourceGoalContract.Checkout>(inspect("$base $tail.", catalog).contract, tail)
                    assertEquals(reference.operation, contract.operation)
                }
            }
        }
        for (tail in listOf("The only task is deployment", "This checkout is the first step",
            "The sole task is the entire job", "The only step is this checkout unless it fails")) {
            assertNull(inspect("$base $tail.", catalog).contract, tail)
        }
    }

    @Test fun optionalPurposeMustOnlyConfirmTheSameWork() {
        val build = "Build the image project/if:v5 from directory ./then."
        val reference = assertIs<SourceGoalContract.Sequence>(inspect("$build Keep the image local.").contract)
        val checks = reference.requirements.requirements.map { it.check }
        assertTrue(checks.contains(ForbiddenCapability(StandardCapability.PUSH_IMAGE)))
        assertTrue(checks.contains(DisabledOption(StandardCapability.BUILD_IMAGE, "push")))
        for (restriction in listOf(
            "Never push", "Keep it local", "Keep this build local",
            "Keep the build local, we only want to check that it builds",
            "Keep the image local, I need to just verify the image builds"
        )) {
            val contract = assertIs<SourceGoalContract.Sequence>(inspect("$build $restriction.").contract)
            assertEquals(checks, contract.requirements.requirements.map { it.check })
        }
        for (extra in listOf("deploy it", "I want to verify it builds", "we only want to check that it deploys",
                "we only want to check that it builds and ships", "then push the image")) {
            val coverage = inspect("$build Keep it local, $extra.")
            assertNull(coverage.contract, extra)
            assertTrue(coverage.partial)
        }
        for (bad in listOf("from using ./a as build context", "using ./a as context",
                "from directory ./a unless approved", "from directory ../escape")) {
            assertNull(inspect("Build image project/one:1 $bad.").contract)
        }
    }

    @Test fun aSingleLetterOperandCannotDisappearAsAnArticle() {
        val goal = assertNotNull(inspect("Verify A on B using Relay.").infrastructure)
        assertEquals("A", goal.managedResource)
        assertEquals("B", goal.cluster)
        assertEquals("A", assertNotNull(inspect("Verify B on A using Relay.").infrastructure).cluster)
    }

    @Test fun aLocationAlwaysBelongsToTheCorrectToolOccurrence() {
        val random = Random(41302)
        repeat(32) { index ->
            val tool = "Relay-" + random.nextInt(100000)
            val place = "Depot-$index"
            val where = listOf("on", "inside", "in").random(random)
            val name = "If-$index"
            val action = "verify resource $name"
            val host = "the existing $place"
            val runner = "Run $tool $where $host to $action"
            val target = "Using $tool, $action $where $host"
            val text = "$runner, then $target."
            val document = assertIs<SourceGoalContract.Scoped>(inspect(text).contract).requirements
            val operations = document.requirements.map { assertIs<OperationOccurrence>(it.check) }
            assertEquals(listOf(1, 2), operations.map { it.position })
            assertEquals(mapOf<String, Any>("resource" to name, "executionEnvironment" to place), operations[0].inputs)
            assertEquals(mapOf<String, Any>("resource" to name, "workloadEnvironment" to place), operations[1].inputs)
            for (bad in listOf("Do not $runner", "$runner if status=ok", "$target when approved",
                    "$runner, then $target and", "$target or $runner")) {
                val coverage = inspect(bad)
                assertTrue(coverage.partial, bad)
                assertNull(coverage.contract, bad)
                assertNull(coverage.infrastructure, bad)
            }
        }
    }
}
