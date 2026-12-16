// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import org.flowlang.adapters.testing.AdapterRuntimeTestFixtures
import org.flowlang.frontend.FrontendCompilerComposition
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue
import org.flowlang.adapters.continuity.AdapterContinuityDecision
import org.flowlang.adapters.rendering.AdapterRenderedArtifactKind
import org.flowlang.adapters.yaml.IntentYamlLoader
import org.flowlang.cli.honest.CliTargetEvidenceAuthority
import org.flowlang.cli.honest.CliTargetEvidenceOutcome
import org.flowlang.generators.manifest.TargetRenderMode
import org.flowlang.intent.IntentCapabilityValidator
import org.flowlang.intent.IntentToAstPlanner
import org.flowlang.materialization.TargetSelectionAuthority
import org.flowlang.modules.ModuleRegistry
import org.flowlang.planner.FlowPlanner
import org.flowlang.targets.TargetRegistryYamlLoader
import org.flowlang.targets.builtin.BuiltInTargetProjections

class AdapterContinuityCliEvidenceTests {
    private val root = File(".")
    private val targets = TargetRegistryYamlLoader.loadDirectory(File(root, "targets"))
    private val modules = ModuleRegistry.fromDirectory(File(root, "modules"))
    private val cli = CliTargetEvidenceAuthority(targets, BuiltInTargetProjections.registry, root)

    @Test
    fun provenJenkinsWorkspaceContinuityRemainsExecutable() {
        val plan = planFor("examples/intent/checkout-build-image.intent.yaml")
        val selection = AdapterRuntimeTestFixtures.fromTestFixture(
            value = "jenkins",
            fixtureId = "a0.5-jenkins-workspace",
            targets = targets
        )

        val result = cli.evaluate(plan, selection, strict = false, renderRequested = true)

        assertFalse(result.diagnosticFallbackUsed)
        assertEquals(AdapterContinuityDecision.MATCHED.name, result.manifest.metadata["adapterContinuityDecision"])
        assertEquals(CliTargetEvidenceOutcome.EXECUTABLE, result.outcome)
        assertEquals(TargetRenderMode.EXECUTABLE, result.renderReadiness.mode)
        assertNotNull(result.renderedArtifact)
        assertEquals(AdapterRenderedArtifactKind.EXECUTABLE_TARGET, result.renderedArtifact?.kind)
        assertEquals("Jenkinsfile", result.renderedArtifact?.fileName)
    }

    @Test
    fun unsupportedJenkinsValueContinuityProducesReviewEvidenceAndNoJenkinsfile() {
        val plan = planFor("conformance/corpus/real-world/cases/C06-artifact-transfer/canonical.intent.yaml")
        val selection = AdapterRuntimeTestFixtures.fromTestFixture(
            value = "jenkins",
            fixtureId = "a0.5-jenkins-value-blocker",
            targets = targets
        )

        val result = cli.evaluate(plan, selection, strict = false, renderRequested = true)

        assertTrue(result.diagnosticFallbackUsed)
        assertEquals(AdapterContinuityDecision.BLOCKED.name, result.manifest.metadata["adapterContinuityDecision"])
        assertEquals(CliTargetEvidenceOutcome.REVIEW_ONLY, result.outcome)
        assertEquals(TargetRenderMode.REVIEW_ONLY, result.renderReadiness.mode)
        val rendered = requireNotNull(result.renderedArtifact)
        assertEquals(AdapterRenderedArtifactKind.REVIEW_EVIDENCE, rendered.kind)
        assertEquals("flow-jenkins-review.yaml", rendered.fileName)
        assertTrue(rendered.content.contains("kind: TargetProjectionReview"))
        assertTrue(rendered.content.contains("executable: false"))
        assertEquals(TargetRenderMode.REVIEW_ONLY, rendered.evidence.renderMode)
        assertFalse(result.compatibility.executable)
        assertTrue(result.compatibility.issues.any { it.feature == "continuity.data.value.adapter" })
        assertTrue(result.diagnostics.any { it.code == "CLI_RENDER_NOT_AUTHORIZED" })
    }

    private fun planFor(path: String) = IntentYamlLoader.load(File(root, path)).let { intent ->
        IntentCapabilityValidator(modules).validate(intent).assertValid()
        FlowPlanner(modules).plan(FrontendCompilerComposition.intentPlanner(modules).plan(intent))
    }
}
