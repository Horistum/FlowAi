// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import com.fasterxml.jackson.databind.node.ArrayNode
import com.fasterxml.jackson.databind.node.ObjectNode
import java.io.File
import kotlin.test.*
import org.flowlang.adapters.contract.StaticAdapterCatalog
import org.flowlang.adapters.yaml.TargetRegistryYamlLoader
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.cli.Json
import org.flowlang.distribution.reference.ContractResourceResolver
import org.flowlang.distribution.reference.ReferenceTargetProjections
import org.flowlang.frontend.ai.SourceGoalContract
import org.flowlang.frontend.ai.SourceGoalCoverage
import org.flowlang.generators.manifest.*
import org.flowlang.targets.TargetDescriptor

class SourceTargetCompositionTests {
    private val url = "https://example.org/Orders/Inventory.git"
    private val branch = "Feature-71"

    private fun request(name: String) = AiIntentRequest("Write a $name to fetch branch $branch from $url.")

    private fun inspect(root: File, name: String, vararg options: String): SourceGoalCoverage {
        val input = File(root, "request.json")
        Json.mapper.writeValue(input, request(name))
        val result = executeCli(arrayOf("goal-contract", input.path, "--explain", *options))
        assertIs<CliExecutionResult.Completed>(result, result.diagnostics.toString())
        assertTrue(result.artifacts.isEmpty())
        val sections = result.presentation.items.filterIsInstance<CliPresentationItem.Section>()
        assertEquals("FLOW CONTRACT RESOURCE PROVENANCE", sections.first().title)
        val coverage = sections.single { it.title == "FLOW SOURCE GOAL COVERAGE" }
        return assertIs<SourceGoalCoverage>(assertIs<List<*>>(coverage.value).single())
    }

    private fun proposal(root: File, name: String, vararg options: String): ProposalCliResult =
        proposal(root, request(name), *options)

    private fun proposal(root: File, request: AiIntentRequest, vararg options: String): ProposalCliResult {
        val proposal = Json.mapper.readTree(File(root, "examples/proposals/accepted.json"))
        (proposal.path("request") as ObjectNode).put("userText", request.userText)
        val intent = proposal.path("response").path("normalizedIntent") as ObjectNode
        intent.putArray("inputs")
        val steps = intent.path("workflows")[0].path("steps") as ArrayNode
        val checkout = steps.single { it.path("capability").asText() == "CHECKOUT" }
        (checkout.path("params") as ObjectNode).put("url", url).put("branch", branch)
        steps.removeAll().add(checkout)
        val input = File(root, "proposal.json")
        Json.mapper.writeValue(input, proposal)
        val result = executeCli(arrayOf("proposal", input.path, "--render", *options))
        return assertIs<ProposalCliResult>(result, result.diagnostics.toString())
    }

    @Test fun allComposedProvidersContributeTheirActualOutputNames() {
        ContractResourceResolver().open().use { resources ->
            val root = resources.root
            val providers = ReferenceTargetProjections.fromContracts(root)
            val declared = targetRegistry(root).keys
            assertTrue(providers.targetIds.isNotEmpty())
            for (id in providers.targetIds) {
                val artifact = providers.requireProvider(id).artifactFileName
                assertEquals(id, inspect(root, artifact).contract?.target, artifact)
                val different = declared.first { it != id }
                val conflict = proposal(root, artifact, "--target", different)
                assertEquals(CliProcessExit.INVALID_INPUT, conflict.review.outcome)
                assertEquals("PROPOSAL_TARGET_CONFLICT", conflict.review.diagnostics.single().code)
                assertFalse(conflict.review.renderAuthorized)
            }
        }
    }

    @Test fun aFreshExplicitTargetCannotReplaceAMissingArtifactInAPlacement() {
        ContractResourceResolver().open().use { resources ->
            val root = resources.root
            val removed = provider("north", "North Report.plan")
            val before = sourceTargetCatalog(listOf(removed.target), TargetProjectionRegistry.of(removed))
            val replacement = ReferenceTargetProjections.fromContracts(root).targetIds.first { it != removed.target }
            for (text in listOf("North Report.plan to deploy service to existing Lab using Tool.",
                "Write a North Report.plan for existing Lab with Tool.")) {
                val request = AiIntentRequest(text)
                assertEquals(removed.target, SourceGoalContract.inspect(request, before).infrastructure?.orchestrationTarget)
                val rejected = proposal(root, request, "--target", replacement)
                assertEquals(CliProcessExit.INVALID_INPUT, rejected.review.outcome)
                assertEquals("PROPOSAL_SOURCE_CLAUSE_UNREVIEWED", rejected.review.diagnostics.single().code)
                assertFalse(rejected.review.renderAuthorized)
                assertTrue(rejected.artifacts.none { it.role == CliArtifactRole.RENDERED_TARGET })
            }
        }
    }

    @Test fun externalDescriptorIsRecognizedOnlyInItsSnapshotAndCannotInventARenderer() {
        ContractResourceResolver().open().use { resources ->
            val root = resources.root
            val registry = File(root, "targets/builtin-targets.yaml")
            val template = TargetRegistryYamlLoader.load(registry).targets.first { it.topology != null }
            val descriptor = TargetDescriptor(name = "evaluation-region-83",
                expressionProfile = template.expressionProfile, topology = template.topology)
            registry.appendText("\n  - ${Json.mapper.valueToTree<ObjectNode>(descriptor)}\n")
            val label = descriptor.name.replace('-', ' ') + " pipeline"
            val contract = assertNotNull(inspect(root, label, "--contracts", root.path).contract)
            assertEquals(descriptor.name, contract.target)
            val requirements = File(root, "requirements.json")
            Json.mapper.writeValue(requirements, contract.requirements)
            for (options in listOf(emptyArray<String>(), arrayOf("--requirements", requirements.path))) {
                val blocked = proposal(root, label, "--contracts", root.path, *options)
                assertEquals(descriptor.name, blocked.review.target)
                assertEquals("requirements-satisfied", blocked.review.requestFidelity)
                assertEquals("PROPOSAL_TARGET_PROJECTION_UNAVAILABLE", blocked.review.diagnostics.last().code)
                assertFalse(blocked.review.renderAuthorized)
                assertTrue(blocked.artifacts.none { it.role == CliArtifactRole.RENDERED_TARGET })
            }
            assertNull(inspect(root, label).contract)
            val stale = proposal(root, label, "--requirements", requirements.path)
            assertEquals(CliProcessExit.INVALID_INPUT, stale.review.outcome)
            assertFalse(stale.review.renderAuthorized)
        }
    }

    private fun provider(id: String, file: String) = TargetProjectionProvider(
        object : TargetManifestGenerator {
            override val target = id
            override fun generate(authorization: TargetProjectionAuthorization): TargetManifest =
                error("Inspecting source must not generate a manifest")
        },
        object : TargetManifestRenderer {
            override val target = id
            override val artifactFileName = file
            override fun render(manifest: TargetManifest): String = error("Inspecting source must not render")
        }
    )

    @Test fun alternateCatalogsDoNotLeakOrRelabelProviders() {
        val file = "Inventory.42.flow"
        val providers = listOf(provider("north-2", file), provider("east-8", file.lowercase()))
        val registry = TargetProjectionRegistry.of(providers)
        fun inspectOnly(ids: Collection<String>) =
            SourceGoalContract.inspect(request(file), sourceTargetCatalog(ids, registry))
        for (provider in providers) {
            assertEquals(provider.target, inspectOnly(listOf(provider.target)).contract?.target)
        }
        val ambiguous = inspectOnly(registry.targetIds)
        assertTrue(ambiguous.partial)
        assertNull(ambiguous.contract)
        assertNull(inspectOnly(emptyList()).contract)
        val alias = StaticAdapterCatalog.of(listOf("other" to providers.first()))
        assertFailsWith<IllegalArgumentException> { sourceTargetCatalog(listOf("other"), alias) }
    }
}
