// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.io.File
import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.compiler.CompilationResult
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.intent.*
import org.flowlang.modules.ModuleRegistry

/** The same action can change the effective arguments without modifying an authored step. */
class SourceOperationScopeTests {
    private val url = "https://example.org/Meadow.git"
    private val fixture = ExternalAiProposalReader.read(File("examples/proposals/accepted.json")).proposal
    private val descriptor = """
        kind: FlowModule
        name: orchard
        version: "1.0"
        description: Repository reader
        systemTypes:
          orchard:
            input:
              mirror: {type: text}
        actions:
          fetch:
            kind: action
            implements: [CHECKOUT]
            targetTypes: [orchard]
            input:
              url: {type: text, required: true}
              branch: {type: text}
              depth: {type: number}
            output: {ok: {type: boolean}}
            effects: {reads: [repo.state]}
            safety: {destructive: false}
    """.trimIndent()
    private val regular = ModuleRegistry.fromDescriptors(listOf(descriptor))
    private val defaulted = ModuleRegistry.fromDescriptors(listOf(
        descriptor.replace("depth: {type: number}", "depth: {type: number, default: 3}")))
    private val installed = ModuleRegistry.fromDirectory(File("modules"))

    private fun review(version: Int, modules: ModuleRegistry? = null, configure: Boolean = false,
                       edit: (IntentStep) -> IntentStep = { it }): List<String> {
        val branches = if (version == 6) listOf("West") else listOf("West", "East")
        val request = AiIntentRequest(branches.joinToString(", then ", postfix = ".") { "fetch branch $it from $url" })
        val contract = assertNotNull(SourceGoalContract.parse(request))
        assertEquals(version, contract.requirements.formatVersion)
        val system = IntentSystem("src", "orchard", config = if (configure) mapOf("mirror" to IntentString("alt")) else emptyMap())
        val steps = branches.mapIndexed { i, branch ->
            val params = mapOf("url" to IntentString(url), "branch" to IntentString(branch))
            val step = IntentStep("fetch$i", StandardCapability.CHECKOUT,
                requires = if (i == 0) emptyList() else listOf("fetch0"),
                uses = if (modules == null) null else "orchard.fetch",
                params = if (modules == null) params else params + ("system" to IntentString(system.name)))
            if (i == 0) edit(step) else step
        }
        val intent = IntentDocument(name = "reading", systems = if (modules == null) emptyList() else listOf(system),
            workflows = listOf(IntentWorkflow("main", IntentWorkflowKind.CUSTOM, steps)))
        return evaluate(contract, intent, modules ?: installed)
    }

    private fun evaluate(contract: SourceGoalContract, intent: IntentDocument, modules: ModuleRegistry): List<String> {
        val proposal = fixture.copy(request = contract.requirements.request,
            response = fixture.response.copy(normalizedIntent = intent))
        val compiler = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(modules))
        val result = compiler.compile(proposal)
        val unit = assertIs<CompilationResult.Accepted>(result, result.toString()).unit
        val review = RequestFidelityEvaluator.evaluate(RequestRequirementsReader.fromSource(contract), unit)
        return review.requirements.filter { it.state != FidelityRequirementState.SATISFIED }.map { it.id }
    }

    @Test fun aDeclaredManualApprovalRetainsItsMessageAndPosition() {
        val request = AiIntentRequest("validate operation=Width, then approve message=Delta, then verify resource=Bank.")
        val contract = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(request))
        fun verdict(message: String, predecessor: String): List<String> {
            val steps = listOf(
                IntentStep("measure", StandardCapability.VALIDATE, params = mapOf("operation" to IntentString("Width"))),
                IntentStep("gate", StandardCapability.APPROVE, requires = listOf("measure"),
                    params = mapOf("message" to IntentString(message))),
                IntentStep("inspect", StandardCapability.VERIFY, requires = listOf(predecessor),
                    params = mapOf("resource" to IntentString("Bank"))))
            return evaluate(contract, IntentDocument(name = "work",
                workflows = listOf(IntentWorkflow("w", IntentWorkflowKind.CUSTOM, steps))), installed)
        }
        assertEquals(emptyList(), verdict("Delta", "gate"))
        assertContains(verdict("Other", "gate"), "operation-scope")
        assertContains(verdict("Delta", "measure"), "order-2-3")
    }

    @Test fun portableMetadataDoesNotCountAsAnExtraOperationArgument() {
        for (version in 6..7) {
            assertEquals(emptyList(), review(version, regular))
            assertEquals(emptyList(), review(version))
        }
        assertEquals(listOf("checkout-branch"), review(6, regular) { it.copy(params = it.params - "branch") })
    }

    @Test fun aModuleDefaultCannotExpandAClosedArgumentList() {
        assertEquals(listOf("checkout-scope"), review(6, defaulted))
        assertEquals(listOf("operation-scope"), review(7, defaulted))
        val metadata = ModuleRegistry.fromDescriptors(listOf(
            descriptor.replace("depth: {type: number}", "description: {type: text, default: extra}")))
        assertEquals(listOf("operation-scope"), review(7, metadata))
    }

    @Test fun anExplicitLocalImageBuildCanKeepTheExistingNeutralOptions() {
        val request = AiIntentRequest("Fetch branch West from $url, then build image meadow/reader:v2. Do not push the image.")
        val contract = assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(request))
        val intent = fixture.response.normalizedIntent
        val workflow = intent.workflows.single()
        val (checkout, build) = workflow.steps
        val steps = listOf(
            checkout.copy(params = checkout.params + mapOf("url" to IntentString(url), "branch" to IntentString("West"))),
            build.copy(params = build.params + ("image" to IntentString("meadow/reader:v2"))))
        val proposal = intent.copy(inputs = emptyList(), workflows = listOf(workflow.copy(steps = steps)))
        assertEquals(emptyList(), evaluate(contract, proposal, installed))
    }

    @Test fun systemConfigurationCannotAddAnUnrequestedInput() {
        assertEquals(listOf("checkout-scope"), review(6, regular, configure = true))
        assertEquals(listOf("operation-scope"), review(7, regular, configure = true))
    }

    @Test fun aSingleOperationCannotIntroduceExtraArguments() {
        assertEquals(listOf("checkout-scope"), review(6, regular) {
            it.copy(params = it.params + ("depth" to IntentNumber(3.0, true)))
        })
    }
}
