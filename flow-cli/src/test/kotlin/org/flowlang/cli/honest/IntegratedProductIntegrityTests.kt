// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*
import org.flowlang.artifacts.ArtifactPublicationVerifier
import org.flowlang.distribution.reference.ContractResourceResolver
import org.flowlang.io.BoundedIo

class IntegratedProductIntegrityTests {
    @Test fun explicitContractSnapshotOptionsAndAtomicPublicationCompose() = workspace { root ->
        ContractResourceResolver().open().use { resources ->
            val source = File(resources.root, "examples/intent/checkout-build-image.intent.yaml")
            val destination = File(root, "result with spaces")
            val result = assertIs<CliExecutionResult.Targeted>(executeCli(arrayOf("intent",
                "--out=${destination.path}", "--contracts", resources.root.path, "--target=jenkins", "--render", "--", source.path)))
            assertEquals(0, result.exitCode)
            assertTrue(result.artifacts.all { it.persisted })
            val report = ArtifactPublicationVerifier().verify(destination)
            assertTrue(report.publication!!.coveredFiles.any { it.path == "Jenkinsfile" })
            assertContentEquals(File(destination, "execution-plan.json").readBytes(), File(destination, "canonical-execution-plan.json").readBytes())
            val before = bytes(destination)
            val rejected = assertIs<CliExecutionResult.Rejected>(executeCli(arrayOf("intent",
                "--contracts", resources.root.path, "--out", destination.path, "--target=jenkins", "--target=github-actions", source.path)))
            assertEquals(CliDiagnosticCode.INVALID_INPUT, rejected.diagnostic.code)
            assertEquals(before, bytes(destination))
        }
    }

    @Test fun pathologicalInputsPreserveExistingOutputAndLeaveNoStaging() = workspace { root ->
        val destination = File(root, "existing").apply { mkdir() }
        File(destination, "keep.txt").writeText("previous bytes")
        val before = bytes(destination)
        val source = File(root, "input.yaml")
        for (raw in listOf("x: &a [1]\ny: *a\n".toByteArray(),
            ("x: " + "[".repeat(70) + "0" + "]".repeat(70)).toByteArray(),
            "x: 1\nx: 2\n".toByteArray(), byteArrayOf(0xc3.toByte(), 0x28))) {
            source.writeBytes(raw)
            val result = assertIs<CliExecutionResult.Rejected>(executeCli(arrayOf("intent", "--out", destination.path, source.path)))
            assertEquals(CliDiagnosticCode.INVALID_INPUT, result.diagnostic.code)
            assertTrue(result.diagnostic.message.length <= 2048)
            assertTrue(result.artifacts.isEmpty())
            assertEquals(before, bytes(destination))
            assertFalse(root.list()!!.any { ".staging-" in it })
        }
    }

    @Test fun freeTextDoesNotImplicitlySelectAScenarioOrPublishItsPlan() = workspace { root ->
        val destination = File(root, "plan")
        val result = assertIs<CliExecutionResult.Rejected>(
            executeCli(arrayOf("normalize", "Retire my environment", "--out", destination.path))
        )
        assertEquals(CliDiagnosticCode.INVALID_INPUT, result.diagnostic.code)
        assertContains(result.diagnostic.message, "flow-author plan")
        assertFalse(destination.exists())
    }

    @Test fun explicitOperationsReachTheReviewedCompilerWithoutATemplate() = workspace { root ->
        val text = "VERIFY resource=Řeka, then validate operation=Sever, then verify resource=東京. Never notify."
        val destination = File(root, "declared")
        val normalized = assertIs<CliExecutionResult.TargetNeutral>(
            executeCli(arrayOf("normalize", text, "--lower", "--out", destination.path)))
        assertEquals(0, normalized.exitCode)
        val sections = normalized.presentation.items.filterIsInstance<CliPresentationItem.Section>()
        assertTrue(sections.single { it.title == "SOURCE OPERATION REVIEW" }.value.toString().contains("REQUIREMENTS_SATISFIED"))
        ArtifactPublicationVerifier().verify(destination)
        val intent = File(destination, "normalized-intent.json").readText()
        for (literal in listOf("Řeka", "Sever", "東京")) assertContains(intent, literal)
        val plan = File(destination, "canonical-execution-plan.json").readText()
        assertContains(plan, "standard.validate")
        assertContains(plan, "Sever")
        assertFalse("standard.Sever" in plan)

        for (bad in listOf("verify resource=East after approval", "notify subject=Test. Never notify.",
            "verify resource=East, then process envelope=North", "verify resource=East resource=West")) {
            val rejected = File(root, "rejected")
            assertIs<CliExecutionResult.Rejected>(executeCli(arrayOf("normalize", bad, "--lower", "--out", rejected.path)))
            assertFalse(rejected.exists(), bad)
        }
    }

    @Test fun normalizationOptionsPublishVerifiableBytesAndTamperingIsDetected() = workspace { root ->
        val source = File(root, "requirements.txt").apply { writeText("build and test") }
        val destination = File(root, "normalized")
        val result = assertIs<CliExecutionResult.Completed>(executeCli(arrayOf("normalize", "--scenario-pack",
            "--out", destination.path, "--app=shop", "--file", source.path)))
        assertEquals(0, result.exitCode)
        val report = ArtifactPublicationVerifier().verify(destination)
        val covered = report.publication!!.coveredFiles
        assertTrue(covered.isNotEmpty())
        val actual = File(destination, covered.first().path)
        actual.appendText("changed")
        assertFails { ArtifactPublicationVerifier().verify(destination) }
    }

    @Test fun fileInputsRejectDirectoriesAndMissingFilesBeforeOpening() = workspace { root ->
        for (file in listOf(root, File(root, "missing"))) {
            val failure = assertFailsWith<IllegalArgumentException> { BoundedIo.readBytes(file) }
            assertContains(failure.message.orEmpty(), "INPUT_FILE_TYPE")
        }
        val file = File(root, "regular").apply { writeText("bounded") }
        assertEquals("bounded", BoundedIo.readText(file))
    }

    private fun bytes(root: File) = root.walkTopDown().filter { it.isFile }
        .associate { it.relativeTo(root).invariantSeparatorsPath to it.readBytes().toList() }

    private fun workspace(action: (File) -> Unit) {
        val root = createTempDirectory("integrated-product-").toFile()
        try { action(root) } finally { root.deleteRecursively() }
    }
}
