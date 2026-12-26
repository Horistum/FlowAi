// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.random.Random
import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.OperationScopeHint
import org.flowlang.cli.Json

class ScopedSourceCoverageTests {
    private val checkout = "Run Git on the existing Build-West to check out https://example.org/A/Book.git on branch Audit/X"
    private val publish = "Using Quill, deploy release=Lake-4 chart=charts/a on the existing Bay-8"

    @Test fun rolesFollowEachOccurrenceAndCriteriaCannotBeRewritten() {
        val text = "Create a GitHub Actions workflow to $checkout, then $publish."
        val coverage = SourceGoalContract.inspect(AiIntentRequest(text), exampleTargets)
        val source = assertIs<SourceGoalContract.Scoped>(coverage.contract)
        assertFalse(coverage.partial)
        assertTrue(coverage.unconsumedClauses.isEmpty())
        assertEquals("github-actions", source.target)
        assertEquals(9, source.requirements.formatVersion)
        val (first, last) = source.requirements.requirements.map { assertIs<OperationOccurrence>(it.check) }
        assertEquals("Git", first.implementation)
        assertEquals("Quill", last.implementation)
        assertEquals(mapOf<String, Any>("executionEnvironment" to "Build-West", "url" to "https://example.org/A/Book.git",
            "branch" to "Audit/X"), first.inputs)
        assertEquals(mapOf<String, Any>("workloadEnvironment" to "Bay-8", "chart" to "charts/a", "release" to "Lake-4"), last.inputs)
        val original = source.requirements
        assertTrue(original.requirements.all { it.sourceQuote in text })
        assertEquals(listOf(1, 2), listOf(first.position, last.position))
        fun decode(doc: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(doc), exampleTargets)
        assertEquals(original, decode(original))
        for (i in original.requirements.indices) {
            assertFailsWith<RequestRequirementsException> {
                decode(original.copy(requirements = original.requirements.filterIndexed { pos, _ -> pos != i }))
            }
        }
    }

    @Test fun generatedOrderedOccurrencesRemainDisjointWithUnknownToolsAndRepeatedCapabilities() {
        val random = Random(410)
        repeat(40) {
            val resources = List(random.nextInt(2, 11)) { i -> "Lake-$i-" + random.nextInt(100000) }.shuffled(random)
            val lines = resources.mapIndexed { i, name ->
                "${i + 1}. Run tool$i on the existing Pool-$i to verify resource $name."
            }
            val text = lines.joinToString("\n")
            val result = SourceGoalContract.inspect(AiIntentRequest(text), exampleTargets)
            val contract = assertIs<SourceGoalContract.Scoped>(result.contract)
            val steps = contract.requirements.requirements.map { assertIs<OperationOccurrence>(it.check) }
            assertEquals(resources.indices.map { "tool$it" }, steps.map { it.implementation })
            assertEquals(resources, steps.map { it.inputs.getValue("resource") as String })
            assertEquals(resources.indices.map { "Pool-$it" }, steps.map { it.inputs.getValue("executionEnvironment") as String })
            assertEquals((1..resources.size).toList(), steps.map { it.position })
            assertTrue(contract.requirements.requirements.all { it.sourceQuote in text })
        }
    }

    @Test fun repeatedProducersRetainDistinctIdentitiesAndTypedReferences() {
        val consumer = "Run Ledger on the existing Lab to transform source=@1.path other=@2.path keep=false retries=3"
        val text = "$checkout, then $checkout, then $consumer"
        val doc = assertNotNull(SourceGoalContract.parse(AiIntentRequest(text), exampleTargets)).requirements
        assertEquals(doc, RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(doc), exampleTargets))
        val (a, b, c) = doc.requirements.map { assertIs<OperationOccurrence>(it.check) }
        assertEquals(a.copy(position = 2), b)
        assertEquals(false, c.inputs["keep"])
        assertEquals(3, c.inputs["retries"])
        assertEquals(mapOf("source" to OccurrenceOutput(1, "path"), "other" to OccurrenceOutput(2, "path")), c.valueFrom)
        for (replacement in listOf("@0.path", "@3.path", "@4.path", "@1.", "@01.path", "@1.path.x")) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(text.replace("@1.path", replacement)), exampleTargets)
            assertTrue(coverage.partial)
            assertNull(coverage.contract)
        }
    }

    @Test fun independentReviewsCoverEveryCharacterInAnyLanguageAndCannotChooseTheirOwnProvenance() {
        for (quotes in listOf(listOf("Zapiš vzorek. ", "Potvrď výsledek."), listOf("Sichere die Messung. ", "Prüfe das Ergebnis."),
                listOf("保存測定値。", "結果を確認。"))) {
            val request = AiIntentRequest(quotes.joinToString(""))
            val rows = quotes.mapIndexed { i, quote ->
                RequestRequirement("row-$i", quote, OperationOccurrence(i + 1,
                    org.flowlang.intent.StandardCapability.VERIFY, "meter", "inspect", mapOf("rail" to "Å-$i")))
            }
            val doc = RequestRequirementsDocument(9, request, RequirementOrigin.REVIEWER_AUTHORED,
                RequirementConfirmation.CONFIRMED, "operator", rows)
            fun decode(value: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(value), exampleTargets)
            assertEquals(doc, decode(doc))
            for (bad in listOf(doc.copy(requirements = rows.take(1)), doc.copy(requirements = rows.reversed()),
                    doc.copy(origin = RequirementOrigin.MODEL_EXTRACTED), doc.copy(origin = RequirementOrigin.SOURCE_DECLARED),
                    doc.copy(confirmation = RequirementConfirmation.PROVISIONAL), doc.copy(reviewerId = ""))) {
                assertFailsWith<RequestRequirementsException> { decode(bad) }
            }
            for (v in 1..8) assertFailsWith<RequestRequirementsException> { decode(doc.copy(formatVersion = v)) }
        }
    }

    @Test fun unknownClausesMixedScopesAndDuplicateOrDynamicInputsStayOutsideAutomaticExport() {
        val prefix = "Run relay on the existing Bay to notify "
        for (text in listOf(
            "$checkout, then verify resource Extra", "Verify resource Other, then $publish",
            "$checkout only if approved", "$checkout, then check operator permission, then $publish",
            "$checkout. $publish", "$publish unless stopped", "Do not $checkout", "$checkout, then $publish, then stop",
            prefix + "channel=ops Channel=quiet", prefix + "channel=ops system=other",
            prefix + "channel=ref:step.out", prefix + "channel=ops executionEnvironment=West",
            prefix + "channel=ops workloadEnvironment=West", prefix + "channel=secret:key",
            prefix + "channel=ops if accepted", prefix + "channel=ops, and notify again"
        )) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(text), exampleTargets)
            assertNull(coverage.contract, text)
            assertTrue(coverage.partial && coverage.unconsumedClauses.isNotEmpty(), text)
        }
        for (context in listOf(AiIntentContext(operationScope = OperationScopeHint("Build-West", "git")),
                AiIntentContext(defaultEnvironment = "other"))) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(checkout, context), exampleTargets)
            assertNull(coverage.contract)
            assertTrue(coverage.partial)
        }
    }
}
