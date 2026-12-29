// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import java.io.File
import kotlin.test.*
import org.flowlang.ai.normalization.*
import org.flowlang.frontend.ai.*
import org.flowlang.modules.*

class CompatibilitySuggestionTests {
    private val catalog = ModuleRegistry.fromDirectory(File("modules"))
    private val portable = "Verify resource cleanup, then back up Basin-8 to Vault-9, then verify resource Basin-8. Never deploy."

    private fun assertBlocked(draft: NormalizationDraft) {
        val response = draft.response
        assertNull(response.report.scenarioSelection)
        assertTrue(response.report.openQuestions.any { it.severity == ClarificationSeverity.REQUIRED })
        assertTrue(response.normalizedIntent.workflows.isEmpty())
        assertIs<IntentProposalDecision.Rejected>(IntentProposalReview(catalog).review(response))
    }

    @Test fun completeSourceUsesTheIndependentFrontendAndNeverAnAdvisorySuggestion() {
        val request = AiIntentRequest(portable)
        val draft = ScenarioPackIntentNormalizer().draft(request)
        assertEquals(draft.response, ScenarioPackRegistry.normalize(request))
        assertNotNull(draft.sourceRequirements)
        assertNull(draft.response.report.scenarioSelection)
    }

    @Test fun incompleteOrAmbiguousRequestsCannotBecomeTemplateWork() {
        val provider = ScenarioPackIntentNormalizer()
        for (text in listOf(
                "Verify resource backup, then deploy application samples.",
                "Verify resource backup, then verify resource backup.",
                "1. Back up Lake to Vault.\n3. Verify resource Lake.",
                "Run missing on the existing Lab to verify resource cleanup.",
                "Run missing on the existing Lab to verify resource cleanup, then approve this.",
                "Run missing on the existing Lab to transform source=@1.invalid.")) {
            assertBlocked(provider.draft(AiIntentRequest(text)))
        }
        assertBlocked(provider.draft(AiIntentRequest(portable, AiIntentContext(defaultEnvironment = "other"))))
        assertEquals("build-test", provider.normalize(AiIntentRequest("Build and test the repo.")).report.scenarioSelection?.selectedPack)
    }

    @Test fun aRecognizedOperandWithAnUnsupportedTailNeverSelectsATemplate() {
        val provider = ScenarioPackIntentNormalizer()
        for (prefix in listOf(
                "Verify resource cleanup", "Back up lake to vault", "Build image river:v5",
                "Build image river:v5 from directory src", "Check out https://example.org/a.git on branch West",
                "Fetch branch West from https://example.org/a.git", "Use https://example.org/a.git at ref West")) {
            for (tail in listOf(" and then deploy application samples.", " and deploy application samples.", ", then.")) {
                val request = AiIntentRequest(prefix + tail)
                val coverage = SourceGoalContract.inspect(request)
                assertTrue(coverage.partial, request.userText)
                assertNull(coverage.contract, request.userText)
                assertBlocked(provider.draft(request))
            }
        }
    }

    @Test fun anUnresolvedPlacementCannotLoseItsImplementationOrRole() {
        val provider = ScenarioPackIntentNormalizer()
        for (text in listOf(
                "Deploy application samples to the existing Lab using missing.",
                "Verify resource cleanup on the existing Lab using missing.",
                "Verify the existing Lab using missing.",
                "Create backup using missing.",
                "Provision infrastructure with missing.",
                "Provision sample using terraform.",
                "Run missing on the existing Lab to verify resource cleanup.")) {
            assertBlocked(provider.draft(AiIntentRequest(text)))
        }
        val legacy = provider.draft(AiIntentRequest("Provision infrastructure with terraform."))
        assertEquals("provision", legacy.response.report.scenarioSelection?.selectedPack)
        assertNull(legacy.sourceRequirements)
    }

    @Test fun aFragmentInFreeProseCannotChooseAPackOrClaimTheWholeRequest() {
        val request = AiIntentRequest("Wait for a technician. Verify resource cleanup after release.")
        val coverage = SourceGoalContract.inspect(request)
        assertNull(coverage.contract)
        assertFalse(coverage.partial)
        assertBlocked(ScenarioPackIntentNormalizer().draft(request))
    }

    @Test fun anUnownedDeliverableCannotSelectAnAdvisoryTemplate() {
        val request = AiIntentRequest("Write observations.note to verify resource alert.", AiIntentContext(target = "river"))
        assertBlocked(ScenarioPackIntentNormalizer().draft(request))
    }
}
