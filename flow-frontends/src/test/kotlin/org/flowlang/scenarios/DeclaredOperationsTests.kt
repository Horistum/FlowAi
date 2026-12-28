// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import java.io.File
import kotlin.test.*
import org.flowlang.ai.normalization.*
import org.flowlang.compiler.CompilationResult
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.*
import org.flowlang.intent.*
import org.flowlang.modules.*

class DeclaredOperationsTests {
    private val catalog = ModuleRegistry.fromDirectory(File("modules"))
    private val portable = "Verify resource cleanup, then back up Basin-8 to Vault-9, then verify resource Basin-8. Never deploy."

    private fun assertBlocked(draft: NormalizationDraft) {
        val response = draft.response
        assertNull(response.report.scenarioSelection)
        assertTrue(response.report.openQuestions.any { it.severity == ClarificationSeverity.REQUIRED })
        assertTrue(response.normalizedIntent.workflows.isEmpty())
        assertIs<IntentProposalDecision.Rejected>(IntentProposalReview(catalog).review(response))
    }

    private fun review(modules: ModuleCatalog, request: AiIntentRequest, draft: NormalizationDraft,
                       intent: IntentDocument = draft.response.normalizedIntent): RequestFidelityState {
        val frontend = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(modules))
        val proposal = ReviewedAiProposal("test", request, draft.response.copy(normalizedIntent = intent), "source")
        val result = frontend.compile(proposal)
        val unit = assertIs<CompilationResult.Accepted>(result, result.toString()).unit
        return RequestFidelityEvaluator.evaluate(assertNotNull(draft.sourceRequirements), unit).state
    }

    @Test fun exactSequenceWinsEvenWhenAResourceNamesAnotherScenario() {
        val request = AiIntentRequest(portable)
        val draft = ScenarioPackIntentNormalizer().draft(request)
        assertEquals(draft.response, ScenarioPackRegistry.normalize(request))
        assertNull(draft.response.report.scenarioSelection)
        val steps = draft.response.normalizedIntent.workflows.single().steps
        assertEquals(listOf(StandardCapability.VERIFY, StandardCapability.BACKUP, StandardCapability.VERIFY),
            steps.map { it.capability })
        assertEquals(IntentString("cleanup"), steps.first().params["resource"])
        assertEquals(IntentString("Vault-9"), steps[1].params["destination"])
        assertEquals(listOf(emptyList(), listOf(steps[0].id), listOf(steps[1].id)), steps.map { it.requires })
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(catalog, request, draft))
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
                "Run missing on the existing Lab to verify resource cleanup.")) {
            assertBlocked(provider.draft(AiIntentRequest(text)))
        }
        val legacy = provider.normalize(AiIntentRequest("Provision infrastructure with terraform."))
        assertEquals("provision", legacy.report.scenarioSelection?.selectedPack)
    }

    @Test fun aFragmentInFreeProseCannotChooseAPackOrClaimTheWholeRequest() {
        val request = AiIntentRequest("Wait for a technician. Verify resource cleanup after release.")
        val coverage = SourceGoalContract.inspect(request)
        assertNull(coverage.contract)
        assertFalse(coverage.partial)
        assertTrue(coverage.embeddedOperand)
        assertBlocked(ScenarioPackIntentNormalizer().draft(request))
    }

    @Test fun deliveryNameNeedsAnUnambiguousOwnerAndConsistentSelection() {
        val targets = SourceTargetCatalog.of(listOf("river"), mapOf("river" to "observations.note"))
        val provider = ScenarioPackIntentNormalizer(targets = targets)
        val request = AiIntentRequest("Write observations.note to verify resource alert.", AiIntentContext(target = "river"))
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(catalog, request, provider.draft(request)))
        assertBlocked(provider.draft(request.copy(context = AiIntentContext(target = "coast"))))
        assertBlocked(ScenarioPackIntentNormalizer().draft(request))
    }

    private val textField = SchemaField(SchemaType.TEXT, required = true)
    private val emit = ModuleActionContract("measure", targetTypes = setOf("gauge"),
        implementedCapabilities = setOf("VERIFY"),
        input = mapOf("executionEnvironment" to textField, "resource" to textField),
        output = mapOf("reading" to textField, "limit" to textField))
    private val record = ModuleActionContract("record", targetTypes = setOf("gauge"),
        implementedCapabilities = setOf("TRANSFORM"),
        input = mapOf("executionEnvironment" to textField, "sample" to textField,
            "keep" to SchemaField(SchemaType.BOOLEAN), "batch" to SchemaField(SchemaType.NUMBER)))
    private fun inventory(vararg actions: ModuleActionContract) = ModuleCatalogIndex.fromModules(listOf(
        FlowModule("station", "1.0", systemTypes = mapOf("gauge" to SystemTypeContract("gauge")),
            actions = actions.associateBy { it.name })))
    private val read = "Run station on the existing Lab to verify resource East"
    private val observations = AiIntentRequest("$read, then $read, then run station on the existing Lab " +
        "to transform sample=@1.reading keep=false batch=3.")

    @Test fun repeatedOccurrencesHaveSeparateDataAndOrderEdges() {
        val modules = inventory(record, emit)
        val draft = ScenarioPackIntentNormalizer(modules = modules).draft(observations)
        val intent = draft.response.normalizedIntent
        val workflow = intent.workflows.single()
        val (first, second, last) = workflow.steps
        assertEquals("station.record", last.uses)
        assertEquals(listOf(second.id), last.requires)
        assertEquals(IntentRef(listOf(first.id, "reading")), last.params["sample"])
        assertEquals(IntentBoolean(false), last.params["keep"])
        assertEquals(IntentNumber(3.0, true), last.params["batch"])
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, observations, draft))
        for (path in listOf(listOf(first.id, "limit"), listOf(second.id, "reading"))) {
            val altered = last.copy(params = last.params + ("sample" to IntentRef(path)))
            val changed = intent.copy(workflows = listOf(workflow.copy(steps = listOf(first, second, altered))))
            assertEquals(RequestFidelityState.VIOLATED, review(modules, observations, draft, changed))
        }
    }

    @Test fun onlyAnUnambiguousSignatureCanChooseAmongImplementations() {
        val different = emit.copy(name = "other", input = mapOf("location" to textField))
        for (modules in listOf(inventory(record, different, emit), inventory(emit, record, different))) {
            val draft = ScenarioPackIntentNormalizer(modules = modules).draft(observations)
            assertEquals("station.measure", draft.response.normalizedIntent.workflows.single().steps.first().uses)
            assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, observations, draft))
        }
        val restricted = emit.copy(name = "another", safety = emit.safety.copy(destructive = true))
        assertBlocked(ScenarioPackIntentNormalizer(modules = inventory(emit, restricted, record)).draft(observations))
    }

    @Test fun missingAmbiguousHiddenOrSensitiveBindingsWithholdTheWholeDraft() {
        for (modules in listOf(inventory(emit), inventory(record), inventory(record, emit, emit.copy(name = "other")),
            inventory(emit, record.copy(input = record.input + ("extra" to textField.copy(defaultValue = "auto")))),
            inventory(emit.copy(output = mapOf("reading" to textField.copy(sensitive = true))), record),
            inventory(emit.copy(output = mapOf("reading" to textField.copy(required = false))), record),
            inventory(emit.copy(output = mapOf("reading" to SchemaField(SchemaType.NUMBER, required = true))), record))) {
            assertBlocked(ScenarioPackIntentNormalizer(modules = modules).draft(observations))
        }
    }
}
