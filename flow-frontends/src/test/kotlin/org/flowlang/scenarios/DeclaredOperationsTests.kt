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
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class DeclaredOperationsTests {
    private val catalog = ModuleRegistry.fromDirectory(File("modules"))
    private val portable = "Verify resource cleanup, then back up Basin-8 to Vault-9, then verify resource Basin-8. Never deploy."

    private val policy = StandardEnvironmentSafetyPolicyNotes.policy()

    private fun normalizer(modules: ModuleCatalog = catalog, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY) =
        OperationIntentNormalizer(policy, modules, targets)

    @Test fun partialAndEmbeddedEvidenceNeverInvokesAnUnrelatedProvider() {
        val request = AiIntentRequest(portable)
        val complete = normalizer().draft(request)
        fun check(text: String) = OperationIntentNormalizer.draftWithSuggestions(
            AiIntentRequest(text), policy, catalog, SourceTargetCatalog.EMPTY
        ) { fail("Unexpected fallback for $text") }
        assertEquals(complete.response, check(portable).response)
        assertBlocked(check("Verify resource backup, then deploy application samples."))
        val fragment = "Wait for a technician. Verify resource cleanup after release."
        assertTrue(SourceGoalContract.inspect(AiIntentRequest(fragment)).embeddedOperand)
        assertBlocked(check(fragment))

        // Even a copy of a complete proposal from a previous call supplies no source authority.
        val suggestion = OperationIntentNormalizer.draftWithSuggestions(
            AiIntentRequest("Assess my request."), policy, catalog, SourceTargetCatalog.EMPTY
        ) { complete.response }
        assertNull(suggestion.sourceRequirements)
        assertEquals(complete.response, suggestion.response)
    }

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
        val draft = normalizer().draft(request)
        assertNull(draft.response.report.scenarioSelection)
        val steps = draft.response.normalizedIntent.workflows.single().steps
        assertEquals(listOf(StandardCapability.VERIFY, StandardCapability.BACKUP, StandardCapability.VERIFY),
            steps.map { it.capability })
        assertEquals(IntentString("cleanup"), steps.first().params["resource"])
        assertEquals(IntentString("Vault-9"), steps[1].params["destination"])
        assertEquals(listOf(emptyList(), listOf(steps[0].id), listOf(steps[1].id)), steps.map { it.requires })
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(catalog, request, draft))
    }

    @Test fun deliveryNameNeedsAnUnambiguousOwnerAndConsistentSelection() {
        val targets = SourceTargetCatalog.of(listOf("river"), mapOf("river" to "observations.note"))
        val provider = normalizer(targets = targets)
        val request = AiIntentRequest("Write observations.note to verify resource alert.", AiIntentContext(target = "river"))
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(catalog, request, provider.draft(request)))
        assertBlocked(provider.draft(request.copy(context = AiIntentContext(target = "coast"))))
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

    @Test fun aCaseOnlyCollisionBlocksAnExactQualifiedActionInEitherCatalogOrder() {
        val installed = inventory(emit.copy(input = mapOf("resource" to textField)))
        val request = AiIntentRequest("Use station.measure VERIFY resource=River")
        val draft = normalizer(installed).draft(request)
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(installed, request, draft))
        val exact = installed.allModules().single()
        val alternate = FlowModule("STATION", "1.0")
        for (pair in listOf(listOf(exact, alternate), listOf(alternate, exact))) {
            assertBlocked(normalizer(ModuleCatalogIndex.fromModules(pair)).draft(request))
        }
    }

    @Test fun anUnconstrainedInputStillRequiresPublicTypedAndAvailableData() {
        val receiver = record.copy(input = record.input + ("sample" to SchemaField(SchemaType.ANY, required = true)))
        for (field in listOf(textField, SchemaField(SchemaType.NUMBER, required = true),
            SchemaField(SchemaType.BOOLEAN, required = true))) {
            val source = emit.copy(output = mapOf("reading" to field))
            val modules = inventory(source, receiver)
            val draft = normalizer(modules).draft(observations)
            assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, observations, draft))
            for (bad in listOf(field.copy(sensitive = true), field.copy(required = false),
                field.copy(type = SchemaType.SECRET), field.copy(type = SchemaType.ANY))) {
                val changed = inventory(source.copy(output = mapOf("reading" to bad)), receiver)
                assertBlocked(normalizer(changed).draft(observations))
            }
        }
    }

    @Test fun repeatedOccurrencesHaveSeparateDataAndOrderEdges() {
        val modules = inventory(record, emit)
        val draft = normalizer(modules = modules).draft(observations)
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
            val draft = normalizer(modules = modules).draft(observations)
            assertEquals("station.measure", draft.response.normalizedIntent.workflows.single().steps.first().uses)
            assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, observations, draft))
        }
        val restricted = emit.copy(name = "another", safety = emit.safety.copy(destructive = true))
        assertBlocked(normalizer(modules = inventory(emit, restricted, record)).draft(observations))
    }

    @Test fun runnerLocationAndRoleArePartOfTheSystemIdentity() {
        val destination = emit.copy(name = "observe", input = mapOf("workloadEnvironment" to textField, "resource" to textField))
        val modules = inventory(emit, destination)
        val request = AiIntentRequest("$read, then ${read.replace("Lab", "Bay")}, " +
            "then using station, verify resource East on the existing Lab, then $read.")
        val draft = normalizer(modules = modules).draft(request)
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
                val draft = normalizer(modules = modules).draft(request)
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
            assertBlocked(normalizer(modules = modules).draft(observations))
        }
    }

    @Test fun anActionCannotBypassARestrictionWithAnotherLabelOrAnUndeclaredMutation() {
        val forbidden = AiIntentRequest("$read. Never deploy.")
        val readOnly = emit.copy(effects = Effects(reads = listOf("telemetry")))
        val modules = inventory(readOnly)
        val accepted = normalizer(modules = modules).draft(forbidden)
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, review(modules, forbidden, accepted))
        for (action in listOf(
            readOnly.copy(implementedCapabilities = readOnly.implementedCapabilities + "DEPLOY"),
            readOnly.copy(effects = Effects(deletes = listOf("telemetry"))),
            readOnly.copy(effects = Effects(writes = listOf("telemetry")))
        )) assertBlocked(normalizer(modules = inventory(action)).draft(forbidden))
        val destructive = record.copy(effects = Effects(deletes = listOf("telemetry")))
        assertBlocked(normalizer(modules = inventory(emit, destructive)).draft(observations))
    }

    @Test fun externallySuppliedBindingsCannotConcealWritesOrForbiddenCapabilities() {
        val request = AiIntentRequest("$read. Never data sync.")
        val draft = normalizer(modules = inventory(emit)).draft(request)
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
            assertBlocked(normalizer(modules = modules).draft(observations))
        }
    }
}
