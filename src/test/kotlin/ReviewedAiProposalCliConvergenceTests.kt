// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.tests

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue
import org.flowlang.cli.honest.CliExecutionResult
import org.flowlang.cli.honest.CliPresentationItem
import org.flowlang.cli.honest.executeCli

class ReviewedAiProposalCliConvergenceTests {
    @Test
    fun normalizeLowerUsesTheConvergedCompilerAndReturnsTargetNeutralPlanning() {
        val result = executeCli(
            arrayOf(
                "normalize", "--scenario-pack",
                "Verify resource=Delta, then validate operation=North.",
                "--lower"
            )
        )
        val targetNeutral = assertIs<CliExecutionResult.TargetNeutral>(result)
        val sections = targetNeutral.presentation.items
            .filterIsInstance<CliPresentationItem.Section>()
            .map { it.title }

        assertEquals(0, targetNeutral.exitCode)
        assertTrue("AI INTENT NORMALIZATION REPORT" in sections)
        assertTrue("INTENT CAPABILITY VALIDATION REPORT" in sections)
        assertTrue("GENERATED FLOW AST JSON" in sections)
        assertTrue("EXECUTION PLAN JSON" in sections)
        assertTrue("CANONICAL EXECUTION PLAN JSON" in sections)
        assertTrue("SOURCE OPERATION REVIEW" in sections)
        assertTrue("TARGET-NEUTRAL PLANNING EVIDENCE" in sections)
    }

    @Test
    fun aRankedSuggestionCannotEnterPlanningOrMaterialization() {
        val root = createTempDirectory("legacy-preview").toFile()
        try {
            val command = arrayOf("normalize", "--scenario-pack", "Build and test the orders service.")
            val preview = assertIs<CliExecutionResult.Completed>(executeCli(command))
            val sections = preview.presentation.items.filterIsInstance<CliPresentationItem.Section>().map { it.title }
            assertTrue("AI INTENT NORMALIZATION REPORT" in sections)
            assertFalse("EXECUTION PLAN JSON" in sections)
            for (option in listOf("--lower", "--pipeline", "--render")) {
                val out = File(root, option.drop(2))
                val args = command + arrayOf(option, "--target", "jenkins", "--out", out.path)
                val result = assertIs<CliExecutionResult.Rejected>(executeCli(args))
                assertTrue(result.diagnostic.message.contains("complete ordered operation declaration"), option)
                assertFalse(out.exists(), option)
                assertTrue(result.presentation.items.filterIsInstance<CliPresentationItem.Section>()
                    .none { it.title == "NORMALIZED INTENT JSON" || it.title == "EXECUTION PLAN JSON" })
            }
        } finally {
            root.deleteRecursively()
        }
    }
}
