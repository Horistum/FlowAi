// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.tests

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.ScenarioPackIntentNormalizer
import org.flowlang.intent.StandardCapability

/**
 * Regression guard for negation-blind rollback synthesis.
 *
 * The token "rollback" occurs in both "rollback on failure" (wanted) and "deploy without rollback"
 * (explicitly refused). A bare substring test enabled a ROLLBACK handler the author asked NOT to
 * have, silently inverting the request. These tests pin both directions so the negation stays honest.
 */
class FlowRollbackNegationTests {

    private fun normalize(text: String) = ScenarioPackIntentNormalizer().normalize(AiIntentRequest(text))

    @Test
    fun deployWithoutRollbackDoesNotSynthesizeRollback() {
        val intent = normalize("Deploy billing-api to production without rollback.").normalizedIntent
        assertFalse(intent.failure.rollback)
        assertTrue(intent.workflows.flatMap { it.steps }.none { it.capability == StandardCapability.ROLLBACK })
    }

    @Test
    fun deployWithRollbackStillSynthesizesRollback() {
        val intent = normalize("Deploy billing-api to production and rollback on failure.").normalizedIntent
        assertTrue(intent.failure.rollback)
        assertTrue(intent.workflows.flatMap { it.steps }.none { it.capability == StandardCapability.ROLLBACK })
    }

    @Test
    fun standaloneRollbackRetainsItsOwnExecutionPath() {
        val intent = normalize("Rollback application checkout-api to the previous version and verify health afterwards.").normalizedIntent
        assertFalse(intent.failure.rollback)
        assertTrue(intent.workflows.flatMap { it.steps }.count { it.capability == StandardCapability.ROLLBACK } == 1)
    }

    @Test
    fun unresolvedRollbackTimingRequiresAChoiceBeforePlanning() {
        for (qualifier in listOf("", " on success")) {
            val response = normalize("Deploy application Nova and rollback$qualifier.")
            assertTrue(response.report.openQuestions.any { it.id == "rollback-path" })
            assertFalse(response.normalizedIntent.failure.rollback)
        }
    }
}
