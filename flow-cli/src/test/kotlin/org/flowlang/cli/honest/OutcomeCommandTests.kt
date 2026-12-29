// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import com.fasterxml.jackson.databind.node.ObjectNode
import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*
import org.flowlang.artifacts.ArtifactPublicationVerifier
import org.flowlang.cli.Json
import org.flowlang.distribution.reference.ContractResourceResolver

class OutcomeCommandTests {
    private fun fixture(name: String) = requireNotNull(javaClass.getResourceAsStream(
        "/flow/reference-contracts/conformance/operation-outcomes/$name.json")).bufferedReader().use { it.readText() }
    private fun workspace(block: (File) -> Unit) {
        val root = createTempDirectory("outcome-cli-").toFile()
        try { block(root) } finally { root.deleteRecursively() }
    }
    @Test fun missingEvidencePublishesBoundedDiagnosticReportAtomically() = workspace { root ->
        val source = File(root, "proposal.json").apply { writeText(fixture("infrastructure.proposal")) }
        val compiled = assertIs<ProposalCliResult>(executeCli(arrayOf("proposal", source.path)))
        val contract = Json.mapper.readTree(fixture("infrastructure.requirements")) as ObjectNode
        contract.put("graphDigest", compiled.review.graphDigest)
        val requirements = File(root, "requirements.json").apply { writeText(contract.toString()) }
        val out = File(root, "result")
        val args = arrayOf("outcomes", source.path, "--source-kind", "proposal", "--requirements", requirements.path,
            "--evaluated-at", "2026-11-08T02:10:00Z", "--out", out.path)
        val result = assertIs<OutcomeCliResult>(executeCli(args))
        assertEquals(3, result.exitCode)
        assertFalse(result.review.executionAuthorized)
        assertTrue(result.artifacts.all { it.role in setOf(CliArtifactRole.DIAGNOSTIC_EVIDENCE, CliArtifactRole.TARGET_NEUTRAL_PLANNING) })
        val publication = assertNotNull(ArtifactPublicationVerifier().verify(out).publication)
        assertEquals("JSON_SCHEMA", publication.coveredFiles.single { it.path == "operation-outcome-review.json" }.validation)
        val before = out.listFiles()!!.associate { it.name to it.readBytes().toList() }
        assertEquals(2, executeCli(args).exitCode)
        assertEquals(before, out.listFiles()!!.associate { it.name to it.readBytes().toList() })
        assertEquals(2, executeCli(args + arrayOf("--target", "azure-devops")).exitCode)
        assertEquals(2, executeCli(args + "--render").exitCode)
        assertEquals(2, executeCli(arrayOf("outcomes", source.path, "--source-kind", "flow", "--requirements", requirements.path)).exitCode)
    }
    @Test fun nativeParallelWorkflowPublishesDigestBoundTargetsForTheObserver() = workspace { root ->
        ContractResourceResolver().open().use { resources ->
            val contracts = resources.root
            File(contracts, "modules/folio.yaml").writeText("""
                kind: FlowModule
                name: folio
                version: "1.0"
                description: Read a record
                systemTypes:
                  archive: {input: {}}
                actions:
                  open:
                    kind: action
                    operation: {name: INSPECT, description: Inspect a record}
                    targetTypes: [archive]
                    input: {record: {type: map, required: true}}
                    output: {}
                    effects: {reads: [{resource: sheet, parameter: record}]}
                    safety: {destructive: false}
            """.trimIndent())
            val source = File(root, "parallel.flow").apply {
                writeText("""
                    version "1.0"
                    use module "folio" version "1.0"
                    flow "visit" {
                      systems { system "site" { type: archive } }
                      steps {
                        parallel {
                          branch "one" { folio.open site { record: {scope: "east", type: "sheet", key: "a"} } }
                          branch "two" { folio.open site { record: {scope: "east", type: "sheet", key: "a"} } }
                        }
                      }
                    }
                """.trimIndent())
            }
            val compiled = executeCli(arrayOf("flow", source.path, "--contracts", contracts.path))
            assertEquals(0, compiled.exitCode, compiled.diagnostics.toString())
            val targets = compiled.presentation.items.filterIsInstance<CliPresentationItem.Section>()
                .single { it.title == "RESOURCE REVIEW TARGETS" }
            val metadata = Json.mapper.readTree(Json.mapper.writeValueAsBytes(targets.value))
            val operations = metadata["resourceTargets"].mapIndexed { index, task ->
                mapOf("id" to "read$index", "resource" to "document", "parameter" to "record",
                    "selector" to listOf("nodeId", "capability", "workflow").associateWith { task[it].asText() },
                    "postconditions" to emptyMap<String, Any>(), "evidence" to mapOf("status" to "SUCCEEDED"))
            }
            val request = mapOf("formatVersion" to 2, "graphDigest" to metadata["graphDigest"].asText(),
                "runId" to "history", "challenge" to "a".repeat(32), "startedAt" to "2026-01-01T00:00:00Z",
                "reviewerId" to "reader", "operations" to operations,
                "resources" to listOf(mapOf("id" to "document", "disposition" to "SHARED",
                    "identity" to mapOf("scope" to "east", "type" to "sheet", "key" to "a"))),
                "execution" to mapOf("workflow" to metadata["resourceTargets"][0]["workflow"].asText(), "status" to "SUCCEEDED"))
            val requirements = File(root, "requirements.json").apply { writeBytes(Json.mapper.writeValueAsBytes(request)) }
            val out = File(root, "review")
            val args = arrayOf("outcomes", source.path, "--source-kind", "flow", "--contracts", contracts.path,
                "--requirements", requirements.path, "--out", out.path)
            val reviewed = assertIs<OutcomeCliResult>(executeCli(args))
            assertEquals(3, reviewed.exitCode)
            assertFalse(reviewed.review.executionAuthorized)
            assertEquals(listOf("OUTCOME_RUN_MISSING"), reviewed.review.diagnostics)
            val paths = reviewed.review.execution!!.invocationTargets.map { it.parallelPath }
            assertEquals(1, paths.flatMap { it.keys }.distinct().size)
            assertEquals(listOf(0, 1), paths.map { it.values.single() }.sorted())
            assertNotNull(ArtifactPublicationVerifier().verify(out).publication)
            val original = requirements.readBytes()
            val mismatched = Json.mapper.readTree(original)
            (mismatched["execution"] as ObjectNode).put("workflow", "another")
            requirements.writeBytes(Json.mapper.writeValueAsBytes(mismatched))
            assertEquals(2, executeCli(args.dropLast(2).toTypedArray()).exitCode)
            requirements.writeBytes(original)
            source.writeText(source.readText().replace("\"a\"", "\"b\""))
            val changed = File(root, "changed")
            assertEquals(2, executeCli(args.dropLast(1).toTypedArray() + changed.path).exitCode)
            assertFalse(changed.exists())
        }
    }

    @Test fun invalidContractCannotPublishOrExposeItsContents() = workspace { root ->
        val file = File(root, "requirements.json").apply { writeText("{\"secret-do-not-echo\":true}") }
        val output = File(root, "out")
        val result = executeCli(arrayOf("outcomes", "missing.json", "--source-kind", "intent", "--requirements", file.path, "--out", output.path))
        assertEquals(2, result.exitCode)
        assertFalse(output.exists())
        assertFalse(result.toString().contains("secret-do-not-echo"))
        assertTrue(result.diagnostics.all { !it.toString().contains("secret-do-not-echo") })
    }
    @Test fun versionTwoPublishesItsOwnSchemaAndDigestBoundInvocationTargets() = workspace { root ->
        fun runFixture(name: String) = requireNotNull(javaClass.getResourceAsStream(
            "/flow/reference-contracts/conformance/run-evidence/service-readiness.$name.json")).bufferedReader().use { it.readText() }
        val source = File(root, "proposal.json").apply { writeText(runFixture("proposal")) }
        val compiled = assertIs<ProposalCliResult>(executeCli(arrayOf("proposal", source.path)))
        val contract = Json.mapper.readTree(runFixture("requirements")) as ObjectNode
        contract.put("graphDigest", compiled.review.graphDigest)
        val requirements = File(root, "requirements.json").apply { writeText(contract.toString()) }
        val output = File(root, "review")
        val result = assertIs<OutcomeCliResult>(executeCli(arrayOf("outcomes", source.path, "--source-kind", "proposal",
            "--requirements", requirements.path, "--evaluated-at", "2026-11-08T08:10:00Z", "--out", output.path)))
        assertEquals(3, result.exitCode)
        assertEquals(2, result.review.formatVersion)
        assertEquals(4, result.review.execution!!.invocationTargets.size)
        val receipt = assertNotNull(ArtifactPublicationVerifier().verify(output).publication)
        assertEquals("schemas/operation-outcome-review-v2.schema.json", receipt.coveredFiles.single { it.path == "operation-outcome-review.json" }.schema)
        assertFalse(result.review.executionAuthorized)
    }
    @Test fun allocatedResourceReviewPublishesVersionThreeWithoutInventingAnAddress() = workspace { root ->
        fun allocationFixture(name: String) = requireNotNull(javaClass.getResourceAsStream(
            "/flow/reference-contracts/conformance/runtime-allocation/database.$name.json")).bufferedReader().use { it.readText() }
        val source = File(root, "proposal.json").apply { writeText(allocationFixture("proposal")) }
        val compiled = assertIs<ProposalCliResult>(executeCli(arrayOf("proposal", source.path)))
        val contract = Json.mapper.readTree(allocationFixture("requirements")) as ObjectNode
        contract.put("graphDigest", compiled.review.graphDigest)
        val requirements = File(root, "requirements.json").apply { writeText(contract.toString()) }
        val output = File(root, "review")
        val result = assertIs<OutcomeCliResult>(executeCli(arrayOf("outcomes", source.path, "--source-kind", "proposal",
            "--requirements", requirements.path, "--evaluated-at", "2026-11-11T07:00:10Z", "--out", output.path)))
        assertEquals(3, result.exitCode)
        assertEquals(3, result.review.formatVersion)
        assertTrue(result.review.results.all { it.resource == null && it.instanceId == null })
        val receipt = assertNotNull(ArtifactPublicationVerifier().verify(output).publication)
        assertEquals("schemas/operation-outcome-review-v3.schema.json", receipt.coveredFiles.single { it.path == "operation-outcome-review.json" }.schema)
    }
}
