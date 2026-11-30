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
            val contract = assertNotNull(SourceGoalContract.parse(AiIntentRequest(text)))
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
