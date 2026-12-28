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
                "Create backup using missing.",
                "Provision infrastructure with missing.",
                "Provision sample using terraform.",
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
        val system = intent.systems.single()
        assertTrue(workflow.steps.all { it.params["system"] == IntentString(system.name) })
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

    @Test fun runnerLocationAndRoleArePartOfTheSystemIdentity() {
        val destination = emit.copy(name = "observe", input = mapOf("workloadEnvironment" to textField, "resource" to textField))
        val modules = inventory(emit, destination)
        val request = AiIntentRequest("$read, then ${read.replace("Lab", "Bay")}, " +
            "then using station, verify resource East on the existing Lab, then $read.")
        val draft = ScenarioPackIntentNormalizer(modules = modules).draft(request)
        val intent = draft.response.normalizedIntent
        assertEquals(3, intent.systems.size)
        val systems = intent.workflows.single().steps.map { it.params.getValue("system") }
        assertEquals(3, systems.take(3).distinct().size)
        assertEquals(systems.first(), systems.last())
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, request, draft))
    }

    @Test fun typedLiteralsAndProjectedFieldsSelectAnActionIndependentlyOfCatalogOrder() {
        val number = SchemaField(SchemaType.NUMBER, required = true)
        val variants = listOf(
            record,
            record.copy(name = "number", input = record.input + ("sample" to number)),
            record.copy(name = "text", input = record.input + ("keep" to textField)),
            record.copy(name = "flag", input = record.input + ("batch" to SchemaField(SchemaType.BOOLEAN))))
        val source = emit.copy(output = emit.output + ("limit" to number))
        val cases = listOf("reading" to "reading", "reading" to "limit", "false" to "no", "3" to "true")
        for (actions in listOf(variants, variants.reversed())) {
            val modules = inventory(source, *actions.toTypedArray())
            for ((index, change) in cases.withIndex()) {
                val request = AiIntentRequest(observations.userText.replace(change.first, change.second))
                val draft = ScenarioPackIntentNormalizer(modules = modules).draft(request)
                val step = draft.response.normalizedIntent.workflows.single().steps.last()
                assertEquals("station.${variants[index].name}", step.uses)
                assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, request, draft))
            }
        }
    }

    @Test fun ambiguousSensitiveOrUnspecifiedTypesNeverBreakATie() {
        for (other in listOf(
            record.copy(input = record.input + ("sample" to textField.copy(sensitive = true))),
            record.copy(input = record.input + ("sample" to SchemaField(SchemaType.SECRET))),
            record.copy(input = record.input + ("sample" to SchemaField(SchemaType.ANY))),
            record.copy(input = record.input - "sample", additionalParams = true),
            record.copy(targetTypes = emptySet()),
            record.copy(safety = record.safety.copy(requiresApproval = true))
        )) {
            val modules = inventory(record, emit, other.copy(name = "alternative"))
            assertBlocked(ScenarioPackIntentNormalizer(modules = modules).draft(observations))
        }
    }

    @Test fun anActionCannotBypassARestrictionWithAnotherLabelOrAnUndeclaredMutation() {
        val forbidden = AiIntentRequest("$read. Never deploy.")
        val readOnly = emit.copy(effects = Effects(reads = listOf("telemetry")))
        val modules = inventory(readOnly)
        val accepted = ScenarioPackIntentNormalizer(modules = modules).draft(forbidden)
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, forbidden, accepted))
        for (action in listOf(
            readOnly.copy(implementedCapabilities = readOnly.implementedCapabilities + "DEPLOY"),
            readOnly.copy(effects = Effects(deletes = listOf("telemetry"))),
            readOnly.copy(effects = Effects(writes = listOf("telemetry")))
        )) assertBlocked(ScenarioPackIntentNormalizer(modules = inventory(action)).draft(forbidden))
        val destructive = record.copy(effects = Effects(deletes = listOf("telemetry")))
        assertBlocked(ScenarioPackIntentNormalizer(modules = inventory(emit, destructive)).draft(observations))
    }

    @Test fun externallySuppliedBindingsCannotConcealWritesOrForbiddenCapabilities() {
        val request = AiIntentRequest("$read. Never data sync.")
        val draft = ScenarioPackIntentNormalizer(modules = inventory(emit)).draft(request)
        val intent = draft.response.normalizedIntent.copy(description = "Measure.")
        for ((action, code) in listOf(
            emit.copy(effects = Effects(writes = listOf("measurements"))) to "BINDING_EFFECT_CONFLICT",
            emit.copy(effects = Effects(deletes = listOf("measurements"))) to "BINDING_EFFECT_CONFLICT",
            emit.copy(implementedCapabilities = setOf("VERIFY", "DATA_SYNC")) to "CONTRADICTORY_SOURCE_OPERATION"
        )) {
            val frontend = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(inventory(action)))
            val proposal = ReviewedAiProposal("test", request, draft.response.copy(normalizedIntent = intent), "source")
            val result = frontend.compile(proposal)
            assertIs<CompilationResult.Rejected>(result)
            assertContains(result.toString(), code)
        }
        val local = inventory(emit.copy(effects = Effects(filesystem = listOf("work"))))
        assertTrue(IntentCapabilityValidator(local).validate(intent).valid)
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
