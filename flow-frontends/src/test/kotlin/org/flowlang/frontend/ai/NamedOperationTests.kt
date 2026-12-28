// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.OperationIntentNormalizer
import org.flowlang.ai.normalization.OperationScopeHint
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.intent.*
import org.flowlang.modules.*
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class NamedOperationTests {
    private val policy = StandardEnvironmentSafetyPolicyNotes.policy()
    private val text = SchemaField(SchemaType.TEXT, required = true)
    private val sensor = ModuleActionContract("observe", targetTypes = setOf("meter"),
        implementedCapabilities = setOf("VERIFY"), output = mapOf("reading" to text, "limit" to text))
    private val receiver = ModuleActionContract("fold", targetTypes = setOf("recorder"),
        implementedCapabilities = setOf("TRANSFORM"), input = mapOf(
            "value" to SchemaField(SchemaType.ANY, required = true), "label" to text,
            "count" to SchemaField(SchemaType.NUMBER), "keep" to SchemaField(SchemaType.BOOLEAN)))
    private fun catalog(source: ModuleActionContract = sensor, sink: ModuleActionContract = receiver) =
        ModuleCatalogIndex.fromModules(listOf(
            FlowModule("lumen", "1.0", systemTypes = mapOf("meter" to SystemTypeContract("meter")),
                actions = mapOf("alternate" to source.copy(name = "alternate"), source.name to source)),
            FlowModule("osier", "1.0", systemTypes = mapOf("recorder" to SystemTypeContract("recorder")),
                actions = mapOf(sink.name to sink))))
    private val read = "Use lumen.observe VERIFY"
    private val write = "Use osier.fold transform value=@1.reading label=Město count=3 keep=false"

    @Test fun exactActionsDisambiguateIdenticalSignaturesAndPreserveOccurrenceAndField() {
        val modules = catalog()
        val request = AiIntentRequest("$read, then $read, then $write. Never deploy.")
        val draft = OperationIntentNormalizer(policy, modules).draft(request)
        assertNull(draft.response.report.scenarioSelection)
        val intent = draft.response.normalizedIntent
        assertEquals(setOf("meter", "recorder"), intent.systems.map { it.type }.toSet())
        val workflow = intent.workflows.single()
        val (first, second, last) = workflow.steps
        assertEquals(listOf("lumen.observe", "lumen.observe", "osier.fold"), workflow.steps.map { it.uses })
        assertEquals(setOf("system"), first.params.keys)
        assertEquals(listOf(second.id), last.requires)
        assertEquals(IntentRef(listOf(first.id, "reading")), last.params["value"])
        assertEquals(IntentString("Město"), last.params["label"])
        assertEquals(IntentNumber(3.0, true), last.params["count"])
        assertEquals(IntentBoolean(false), last.params["keep"])

        val frontend = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(modules))
        fun verdict(vararg steps: IntentStep): RequestFidelityState {
            val changed = intent.copy(workflows = listOf(workflow.copy(steps = steps.toList())))
            val proposal = ReviewedAiProposal(OperationIntentNormalizer.PROVIDER_ID, request,
                draft.response.copy(normalizedIntent = changed), "test:named")
            val unit = frontend.compile(proposal).requireAccepted()
            return RequestFidelityEvaluator.evaluate(assertNotNull(draft.sourceRequirements), unit).state
        }
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, verdict(first, second, last))
        assertEquals(RequestFidelityState.VIOLATED, verdict(first.copy(uses = "lumen.alternate"), second, last))
        for (path in listOf(listOf(second.id, "reading"), listOf(first.id, "limit"))) {
            val redirected = last.copy(params = last.params + ("value" to IntentRef(path)))
            assertEquals(RequestFidelityState.VIOLATED, verdict(first, second, redirected))
        }
    }

    @Test fun selectionCannotSupplyAMissingGuaranteeOrInventAnOwner() {
        fun blocked(modules: ModuleCatalog, goal: String) {
            val draft = OperationIntentNormalizer(policy, modules).draft(AiIntentRequest(goal))
            assertNull(draft.sourceRequirements, goal)
            assertTrue(draft.response.normalizedIntent.workflows.isEmpty(), goal)
            assertTrue(draft.response.report.openQuestions.isNotEmpty(), goal)
        }
        val goal = "$read, then $write"
        for (bad in listOf("Lumen.observe", "lumen.Observe", "lumen.unknown", "unknown.observe"))
            blocked(catalog(), goal.replace("lumen.observe", bad))
        blocked(catalog(), goal.replace("VERIFY", "TRANSFORM"))
        blocked(catalog(), "$goal. Never transform.")
        blocked(catalog(), "$read, then Use osier.fold TRANSFORM")
        blocked(catalog(source = sensor.copy(implementedCapabilities = setOf("APPROVE"))), "Use lumen.observe APPROVE")
        for (bad in listOf(text.copy(required = false), text.copy(sensitive = true), text.copy(type = SchemaType.ANY)))
            blocked(catalog(source = sensor.copy(output = mapOf("reading" to bad))), goal)
    }

    @Test fun mixedPlacementAndPartialDeclarationsCannotFallThroughToSuggestions() {
        val placed = "Run lumen on the existing Lab to verify resource Basin"
        for (bad in listOf(
                "$read, then $placed", "$placed, then $read", "$read, then verify resource Basin",
                "$read, then deploy application Delta", "Use lumen.observe", "Use lumen.observe verify extra",
                "Use lumen..observe verify", "Use lumen.observe.more verify", "Use lumen.observe VERIFY system=Test",
                "Use lumen.observe VERIFY executionEnvironment=West", "Use lumen.observe VERIFY workloadEnvironment=East",
                "$read, then ${write.replace("@1.", "@2.")}", "$read, then $write LABEL=Other", "$read, then $write count=4",
                "$read. $write", "$read. Never transform, then $write", "$read, then $write if ready",
                "$read, then $write receipt=secret:alias", "$read, then $write receipt=expr:other")) {
            val request = AiIntentRequest(bad)
            val coverage = SourceGoalContract.inspect(request)
            assertNull(coverage.contract, bad)
            assertTrue(coverage.partial, bad)
            val draft = OperationIntentNormalizer.draftWithSuggestions(request, policy, catalog(), SourceTargetCatalog.EMPTY) {
                fail("A partial declaration reached a suggestion provider for $bad")
            }
            assertTrue(draft.response.normalizedIntent.workflows.isEmpty(), bad)
        }
    }

    @Test fun dottedDataDoesNotClaimAnOperatorReviewedScope() {
        val context = AiIntentContext(operationScope = OperationScopeHint("Lake", "lumen"))
        for (data in listOf("label=site.abc", "path=/active.csv", "https://sample.org/a.csv", "3.25", "'lumen.observe'")) {
            val request = AiIntentRequest("Use $data for the observation.", context)
            assertNotNull(SourceGoalContract.inspect(request).infrastructure, data)
        }
        assertNull(SourceGoalContract.inspect(AiIntentRequest(read, context)).infrastructure)
    }

    @Test fun namedRequestsKeepTheTargetAndDoNotCaptureRepositorySources() {
        val targets = SourceTargetCatalog.of(listOf("observation"))
        val request = AiIntentRequest("observation:\n1. uSE lumen.observe vERifY\n2. $write",
            AiIntentContext(target = "observation"))
        val contract = assertIs<SourceGoalContract.Scoped>(SourceGoalContract.parse(request, targets))
        assertEquals("observation", contract.target)
        assertEquals(9, contract.requirements.formatVersion)
        assertNotNull(OperationIntentNormalizer(policy, catalog(), targets).draft(request).sourceRequirements)
        val workspace = AiIntentRequest("Use https://example.org/a.git at ref West. Build image river:v5 from directory src.")
        assertIs<SourceGoalContract.Sequence>(SourceGoalContract.parse(workspace))
    }
}
