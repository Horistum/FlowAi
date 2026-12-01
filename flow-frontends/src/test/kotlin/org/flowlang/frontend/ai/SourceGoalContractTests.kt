package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.cli.Json

class SourceGoalContractTests {
    private val url = "https://example.org/Stone/Watershed.git"
    private val branch = "Release/Ridge-32"
    private val goal = "Write a Jenkinsfile to fetch branch $branch from $url."

    @Test fun theWholeSentenceDeterminesTargetScopeAndCaseSensitiveLiterals() {
        for ((text, target) in listOf(
            goal to "jenkins",
            "Create a GitHub Actions workflow containing one Git checkout. The branch is $branch and the source is $url." to "github-actions",
            "Check out $url on branch $branch." to null
        )) {
            val contract = assertIs<SourceGoalContract.Checkout>(SourceGoalContract.parse(AiIntentRequest(text)))
            assertEquals(target, contract.target)
            assertEquals(mapOf("branch" to branch, "url" to url), contract.operation.parameters)
            assertEquals(listOf("checkout-scope", "checkout-url", "checkout-branch"), contract.requirements.requirements.map { it.id })
            assertTrue(contract.requirements.requirements.all { it.sourceQuote in text })
        }
    }

    @Test fun incompleteAmbiguousOrQualifiedGoalsRemainUnassessed() {
        for (text in listOf("$goal Then deploy to staging.", "Do not $goal", goal.replace(branch, "bad..ref"),
            goal.replace(branch, "stable/.lock"), goal.replace("example.org", "user@example.org"),
            goal.replace("https:", "ssh:"), goal.replace("Jenkinsfile", "deployment report"), "Create a pipeline for AKS with Terraform", goal + " ".repeat(4096))) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(text)), text)
        }
        assertNull(SourceGoalContract.parse(AiIntentRequest(goal, AiIntentContext(repositoryUrl = "other"))))
        assertNull(SourceGoalContract.parse(AiIntentRequest(goal, mode = NormalizationMode.EXPLAIN)))
    }

    @Test fun repeatedCapabilitiesAreIdentifiedByLiteralsAndEdgesAreIndependentOfCandidateIds() {
        val text = "Prepare a Jenkinsfile to fetch branch Canary-8 from $url, then fetch branch Upper/Then from $url. Never deploy."
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(AiIntentRequest(text)))
        val (first, second) = sequence.operations
        assertEquals("Canary-8", first.parameters["branch"])
        assertEquals("Upper/Then", second.parameters["branch"])
        val requirements = sequence.requirements
        assertEquals(7, requirements.formatVersion)
        assertTrue(requirements.requirements.all { it.sourceQuote in text })
        val edge = requirements.requirements.single { it.id == "order-1-2" }
        assertEquals(RequiredOrdering(first, second), edge.check)
        assertTrue(edge.sourceQuote.startsWith(", then "))
        assertIs<ForbiddenCapability>(requirements.requirements.last().check)
        fun decode(doc: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(doc))
        assertEquals(requirements, decode(requirements))
        assertFailsWith<RequestRequirementsException> { decode(requirements.copy(requirements = requirements.requirements.dropLast(1))) }
        assertFailsWith<RequestRequirementsException> { decode(requirements.copy(formatVersion = 6)) }
    }

    @Test fun coveragePreservesUnconsumedTextAndNeverQuotesNormalizedWhitespace() {
        val prefix = "Verify  resource Basin-8"
        val backup = "back up Basin-8 to Vault-9"
        val request = AiIntentRequest("$prefix, then $backup. Do not deploy.")
        val sequence = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(request))
        assertEquals(listOf("VERIFY", "BACKUP"), sequence.operations.map { it.capability.name })
        assertTrue(sequence.requirements.requirements.all { it.sourceQuote in request.userText })
        for (unknown in listOf("unless the owner objects", "only if the backup fails", "do not deploy except on Fridays")) {
            val coverage = SourceGoalContract.inspect(AiIntentRequest("$prefix, then $unknown, then $backup."))
            assertNull(coverage.contract)
            assertTrue(coverage.partial)
            assertEquals(listOf(unknown), coverage.unconsumedClauses)
        }
        for (text in listOf("$prefix, then $prefix.", "$prefix. Never deploy, then $backup.",
                "$prefix or $backup.", "$prefix, then build image test:rc from directory ../outside.",
                "$prefix, then build image invalid/../name:rc.", "$prefix, then build image Upper/Image:rc.")) {
            assertNull(SourceGoalContract.parse(AiIntentRequest(text)), text)
        }
    }

    @Test fun sourceProvenanceRequiresTheExactObligationsDerivedFromTheOriginalRequest() {
        val contract = assertNotNull(SourceGoalContract.parse(AiIntentRequest(goal))).requirements
        fun decode(document: RequestRequirementsDocument) = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(document))
        assertEquals(contract, decode(contract))
        for (weaker in listOf(contract.copy(requirements = contract.requirements.dropLast(1)),
            contract.copy(request = AiIntentRequest(goal.replace(branch, "other"))),
            contract.copy(requirements = contract.requirements.reversed()), contract.copy(reviewerId = "operator"),
            contract.copy(confirmation = RequirementConfirmation.CONFIRMED), contract.copy(formatVersion = 5))) {
            assertFailsWith<RequestRequirementsException> { decode(weaker) }
        }
    }
}
