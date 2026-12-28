// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.ai.normalization

import org.flowlang.frontend.ai.CapturedRequestRequirements
import org.flowlang.frontend.ai.SourceTargetCatalog
import org.flowlang.modules.ModuleCatalog
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.scenarios.ScenarioPackRegistry

/** A source contract travels next to the proposal for post-compilation fidelity checks. */
class NormalizationDraft internal constructor(
    val response: AiIntentResponse,
    val sourceRequirements: CapturedRequestRequirements?
)

/**
 * Deterministic scenario-pack normalizer.
 *
 * This provider is intentionally not an LLM adapter. It is the reproducible
 * reference implementation used by tests and conformance vectors.
 */
class ScenarioPackIntentNormalizer @JvmOverloads constructor(
    private val environmentPolicy: EnvironmentSafetyPolicy? = null,
    private val modules: ModuleCatalog? = null,
    private val targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY
) : AiIntentProvider {
    override fun normalize(request: AiIntentRequest): AiIntentResponse = draft(request).response

    fun draft(request: AiIntentRequest): NormalizationDraft =
        ScenarioPackRegistry.draft(request, environmentPolicy, modules, targets)

    companion object {
        const val PROVIDER_ID: String = "scenario-pack"
    }
}

/**
 * Backward-compatible alias retained for existing tests and examples.
 * Prefer [ScenarioPackIntentNormalizer] in new code.
 */
@Deprecated("Use ScenarioPackIntentNormalizer. Scenario packs now own the deterministic normalization logic.")
class RuleBasedIntentNormalizer : AiIntentProvider {
    private val delegate = ScenarioPackIntentNormalizer()
    override fun normalize(request: AiIntentRequest): AiIntentResponse = delegate.normalize(request)
}
