// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*
import org.flowlang.cli.Json
import org.flowlang.compiler.CompilationResult
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.modules.ModuleRegistry

class OperationRegionTests {
    private val corpus = File("conformance/operation-regions")
    private val requirements = File(corpus, "observations.requirements.json")
    private val contract = RequestRequirementsReader.decode(requirements.readBytes())
    private val ops = contract.requirements.map { it.check as OperationOccurrence }
    private fun read(steps: List<OperationOccurrence>, version: Int = 10): RequestRequirementsDocument {
        val document = contract.copy(formatVersion = version,
            requirements = contract.requirements.mapIndexed { i, row -> row.copy(check = steps[i]) })
        return RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(document))
    }

    @Test fun regionTreeHasClosedArmsAndNoImplicitJoins() {
        assertEquals(contract, read(ops))
        val (a, b, c) = ops
        val attempt = a.regionPath[0] as AttemptArm
        val condition = a.regionPath[1] as ConditionArm
        val retry = a.regionPath[2] as RetryBody
        val body = listOf(attempt, condition)
        for (path in listOf(
                body + retry.copy(delay = "05s"), body + retry.copy(max = 101),
                body + retry.copy(backoff = "variable"), body + retry.copy(node = 2),
                body + retry + retry, body + condition, listOf(attempt.copy(node = 2)),
                listOf(attempt, condition.copy(arm = "otherwise")), listOf(attempt.copy(propagate = false), condition))) {
            assertFailsWith<RequestRequirementsException> { read(listOf(a.copy(regionPath = path), b, c)) }
        }
        for (name in listOf("true", "false", "null", "not")) {
            val changed = ops.map { op ->
                op.copy(regionPath = op.regionPath.map { if (it is ConditionArm) it.copy(condition = name) else it })
            }
            assertFailsWith<RequestRequirementsException> { read(changed) }
        }
        val ref = mapOf("body" to OccurrenceOutput(1, "ok"))
        for (invalid in listOf(listOf(a, b.copy(valueFrom = ref), c), listOf(a, b, c.copy(valueFrom = ref)),
                listOf(a, b, c.copy(regionPath = emptyList())), listOf(c, b, a))) {
            assertFailsWith<RequestRequirementsException> { read(invalid) }
        }
        assertFailsWith<RequestRequirementsException> { read(ops, 9) }
        val flat = ops.map { it.copy(regionPath = emptyList()) }
        assertFailsWith<RequestRequirementsException> { read(flat) }
        assertEquals(9, read(flat, 9).formatVersion)
    }

    @Test fun nestedConsumersMayReadEarlierUnconditionalOutputs() {
        val (a, b, c) = ops
        val body = AttemptArm(2, "body", false)
        val ref = mapOf("body" to OccurrenceOutput(1, "ok"))
        val steps = listOf(a.copy(regionPath = emptyList()), b.copy(regionPath = listOf(body), valueFrom = ref),
            c.copy(regionPath = listOf(body.copy(arm = "errorHandler")), valueFrom = ref))
        assertEquals(steps, read(steps).requirements.map { it.check })
        val escaped = steps.last().copy(valueFrom = mapOf("body" to OccurrenceOutput(2, "ok")))
        assertFailsWith<RequestRequirementsException> { read(steps.dropLast(1) + escaped) }
    }

    @Test fun canonicalControlsAndObservedOperandsAreIndependentOfCandidateLabels() {
        val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDirectory(File("modules")))
        val original = File(corpus, "observations.proposal.json").readText()
        val folder = createTempDirectory("regions-").toFile()
        try {
            fun evaluate(proposal: String): RequestFidelityReview {
                val file = File(folder, "proposal.json").apply { writeText(proposal) }
                val compiled = ReviewedAiProposalFrontend(compiler).compile(ExternalAiProposalReader.read(file).proposal)
                val unit = assertIs<CompilationResult.Accepted>(compiled, compiled.toString()).unit
                return RequestFidelityEvaluator.evaluate(RequestRequirementsReader.read(requirements), unit)
            }
            for (p in listOf(original, original.replace("\"select\"", "\"renamed\"").replace("\"active\"", "\"another\""))) {
                val review = evaluate(p)
                assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review.state, review.requirements.toString())
            }
            for ((before, after) in listOf("\"propagate\"" to "\"recover\"", "\"maxAttempts\": 3" to "\"maxAttempts\": 4",
                    "\"delaySeconds\": 5" to "\"delaySeconds\": 6", "\"ref:window\"" to "true",
                    "\"path\": \"/queued\"" to "\"path\": \"/active\"")) {
                val changed = original.replace(before, after)
                assertNotEquals(original, changed)
                assertEquals(RequestFidelityState.VIOLATED, evaluate(changed).state, before)
            }
        } finally { folder.deleteRecursively() }
    }
}
