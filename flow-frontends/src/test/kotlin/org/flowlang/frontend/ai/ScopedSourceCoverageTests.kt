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
        val coverage = SourceGoalContract.inspect(AiIntentRequest(text))
        val source = assertIs<SourceGoalContract.Sequence>(coverage.contract)
        assertFalse(coverage.partial)
        assertTrue(coverage.unconsumedClauses.isEmpty())
        val scope = assertNotNull(coverage.infrastructure)
        assertEquals("github-actions", source.target)
        assertEquals(source.target, scope.orchestrationTarget)
        assertEquals("Git", scope.implementation)
        assertEquals("Quill", scope.following.single().implementation)
        val (first, last) = source.operations
        assertEquals(mapOf("executionEnvironment" to "Build-West", "url" to "https://example.org/A/Book.git",
            "branch" to "Audit/X"), first.parameters)
        assertEquals(mapOf("workloadEnvironment" to "Bay-8", "chart" to "charts/a", "release" to "Lake-4"), last.parameters)
        val original = source.requirements
        assertTrue(original.requirements.all { it.sourceQuote in text })
        assertEquals(RequiredOrdering(first, last), original.requirements.single { it.id == "order-1-2" }.check)
        fun decode(doc: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(doc))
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
            val result = SourceGoalContract.inspect(AiIntentRequest(text))
            val contract = assertIs<SourceGoalContract.Sequence>(result.contract)
            val first = assertNotNull(result.infrastructure)
            assertEquals(resources.indices.map { "tool$it" }, (listOf(first) + first.following).map { it.implementation })
            assertEquals(resources, contract.operations.map { it.parameters["resource"] })
            assertEquals(resources.indices.map { "Pool-$it" }, contract.operations.map { it.parameters["executionEnvironment"] })
            assertEquals(contract.operations.zipWithNext { a, b -> RequiredOrdering(a, b) },
                contract.requirements.requirements.map { it.check }.filterIsInstance<RequiredOrdering>())
            assertTrue(contract.requirements.requirements.all { it.sourceQuote in text })
        }
    }

    @Test fun unknownClausesMixedScopesAndDuplicateOrDynamicInputsStayOutsideAutomaticExport() {
        val prefix = "Run relay on the existing Bay to notify "
        for (text in listOf(
            "$checkout, then $checkout", "$checkout, then verify resource Extra", "Verify resource Other, then $publish",
            "$checkout only if approved", "$checkout, then check operator permission, then $publish",
            "$checkout. $publish", "$publish unless stopped", "Do not $checkout", "$checkout, then $publish, then stop",
            prefix + "channel=ops Channel=quiet", prefix + "channel=ops system=other",
            prefix + "channel=ref:step.out", prefix + "channel=ops executionEnvironment=West",
            prefix + "channel=ops workloadEnvironment=West", prefix + "channel=secret:key",
            prefix + "channel=ops if accepted", prefix + "channel=ops, and notify again"
        )) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(text))
            assertNull(coverage.contract, text)
            assertTrue(coverage.partial && coverage.unconsumedClauses.isNotEmpty(), text)
        }
        for (context in listOf(AiIntentContext(operationScope = OperationScopeHint("Build-West", "git")),
                AiIntentContext(defaultEnvironment = "other"))) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest(checkout, context))
            assertNull(coverage.contract)
            assertTrue(coverage.partial)
        }
    }
}
