// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.OperationIntentNormalizer
import org.flowlang.compiler.requireAccepted
import org.flowlang.controls.CanonicalControlRequirementAuthority
import org.flowlang.effects.EffectOperation
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.intent.*
import org.flowlang.modules.*
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.standard.StandardIntentCatalog

class ModuleOperationTests {
    private val policy = StandardEnvironmentSafetyPolicyNotes.policy()

    private fun descriptor(owner: String, local: String, suffix: String = "") = """
        kind: FlowModule
        name: $owner
        version: "1.0"
        description: Independent instrument
        systemTypes:
          ${owner}port: {input: {}}
        actions:
          sense$suffix:
            kind: action
            operation: {name: $local, description: Acquire an observation}
            targetTypes: [${owner}port]
            input: {}
            output:
              measure$suffix: {type: number, required: true}
              offset$suffix: {type: number, required: true}
            effects: {reads: [$owner.series]}
            safety: {destructive: false}
          archive$suffix:
            kind: action
            operation: {name: APPEND$suffix, description: Retain a sample}
            targetTypes: [${owner}port]
            input:
              point$suffix: {type: number, required: true}
              active: {type: boolean, required: true}
              engine: {type: text, required: true}
              tool: {type: text, required: true}
            output: {}
            effects: {creates: [$owner.history]}
            safety: {destructive: false}
    """.trimIndent()

    @Test fun changingTheInstallationChangesOnlyTheDeclaredBindingsAndMeanings() {
        val standards = StandardIntentCatalog.definitions.toList()
        repeat(5) { n ->
            val owner = "node-$n"
            val other = "peer-$n"
            val local = "LUMINANCE_$n"
            val descriptors = listOf(descriptor(owner, local, "$n"), descriptor(other, local, "$n"))
            val modules = ModuleRegistry.fromDescriptors(if (n % 2 == 0) descriptors else descriptors.reversed())
            val read = "Use $owner.sense$n $owner:$local"
            val goal = "$read, then $read, then Use $other.archive$n $other:APPEND$n point$n=@1.measure$n active=false engine=Rotor tool=Lens."
            val request = AiIntentRequest(goal)
            val draft = OperationIntentNormalizer(policy, modules).draft(request)
            val expected = assertNotNull(draft.sourceRequirements)
            val intent = draft.response.normalizedIntent
            val workflow = intent.workflows.single()
            val (one, two, last) = workflow.steps
            assertEquals(ModuleCapability("$owner:$local"), one.capability)
            assertEquals(ModuleCapability("$other:APPEND$n"), last.capability)
            val frontend = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(modules))
            fun compile(steps: List<IntentStep>) = frontend.compile(ReviewedAiProposal(
                OperationIntentNormalizer.PROVIDER_ID, request,
                draft.response.copy(normalizedIntent = intent.copy(workflows = listOf(workflow.copy(steps = steps)))),
                "test:module-$n")).requireAccepted()
            val unit = compile(workflow.steps)
            assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, RequestFidelityEvaluator.evaluate(expected, unit).state)
            val binding = IntentCapabilityValidator(modules).validate(intent).bindings.last()
            assertTrue(binding.semanticParameters.containsAll(listOf("engine", "tool")))
            assertEquals("Retain a sample", binding.operationDescription)
            assertEquals(IntentBindingEffectPolicy.MODULE_DECLARED, binding.effectPolicy)
            assertEquals(EffectOperation.CREATE, binding.operationEffects?.single()?.operation)
            val tasks = unit.executionPlan.tasks
            assertEquals(workflow.steps.map { it.capability.name }, tasks.map { it.semanticCapability })
            assertEquals(listOf(EffectOperation.READ, EffectOperation.READ, EffectOperation.CREATE),
                tasks.map { it.effectModel.single().operation })
            for (path in listOf(listOf(two.id, "measure$n"), listOf(one.id, "offset$n"))) {
                val redirected = last.copy(params = last.params + ("point$n" to IntentRef(path)))
                val changed = compile(listOf(one, two, redirected))
                assertEquals(RequestFidelityState.VIOLATED, RequestFidelityEvaluator.evaluate(expected, changed).state)
            }
            val changed = ModuleRegistry.fromDescriptors(listOf(descriptor(owner, "CHANGED", "$n"), descriptors[1]))
            assertFalse(IntentCapabilityValidator(changed).validate(intent).valid)
            assertNull(OperationIntentNormalizer(policy, changed).draft(request).sourceRequirements)
        }
        assertEquals(standards, StandardIntentCatalog.definitions)
    }

    @Test fun aModuleCannotChangeAnotherMeaningOrEscapeItsSignature() {
        val text = descriptor("scope", "TRACE")
        for (invalid in listOf(
            text.replace("name: TRACE", "name: scope:TRACE"),
            text.replace("name: TRACE", "name: Mixed"),
            text.replace("reads: [scope.series]", "deletes: [scope.series]"),
            text.replace("name: APPEND", "name: TRACE"),
            text.replace("operation: {name: TRACE,", "operation: {name: TRACE, command: arbitrary,"),
            text.replace("effects: {reads: [scope.series]}", "implements: [VERIFY]\n    effects: {reads: [scope.series]}"),
            text.replace("effects: {reads: [scope.series]}", "effects: {}"),
            text.replace("effects: {reads: [scope.series]}", "additionalParams: true\n    effects: {reads: [scope.series]}")
        )) assertFailsWith<CanonicalModuleLoader.ContractException>(invalid) { CanonicalModuleLoader.loadText(invalid) }
        val module = CanonicalModuleLoader.loadText(text)
        val action = module.actions.getValue("sense")
        for (forged in listOf(action.copy(implementedCapabilities = setOf("VERIFY")),
            action.copy(operation = ModuleOperation("elsewhere:TRACE", "Other operation")),
            action.copy(effects = Effects(deletes = listOf("scope.series"))),
            action.copy(safety = SafetyContract(destructive = true)),
            action.copy(operation = null, implementedCapabilities = setOf("scope:TRACE")))) {
            assertFailsWith<ModuleCatalogException> {
                ModuleCatalogIndex.fromModules(listOf(module.copy(actions = mapOf("sense" to forged))))
            }
        }
    }

    @Test fun moduleParametersAreTypedDataAndCannotAssertControlEvidence() {
        val fields = "input: {backup: {type: boolean, required: true}, dryRun: {type: boolean, required: true}}"
        val text = descriptor("scope", "TRACE").replace("input: {}\n    output:", "$fields\n    output:")
        val modules = ModuleRegistry.fromDescriptors(listOf(text))
        val validator = IntentCapabilityValidator(modules)
        val read = "Use scope.sense scope:TRACE backup=true dryRun=true"
        val draft = OperationIntentNormalizer(policy, modules).draft(AiIntentRequest("$read. Never BACKUP."))
        assertNotNull(draft.sourceRequirements)
        val intent = draft.response.normalizedIntent
        val workflow = intent.workflows.single()
        val step = workflow.steps.single()
        assertTrue(validator.validate(intent).valid)
        assertFalse(validator.validate(intent.copy(description = "Never scope:TRACE.")).valid)
        for (condition in listOf("requiresBackup", "requiresDryRun")) {
            val guarded = intent.copy(policies = listOf(IntentPolicy("guard", IntentPolicyType.SAFETY, condition)))
            val assessment = CanonicalControlRequirementAuthority.assess(guarded)
            assertTrue(CanonicalControlRequirementAuthority.validationIssues(assessment).isNotEmpty(), condition)
        }
        for (invalid in listOf(step.copy(uses = " scope.sense "),
            step.copy(params = step.params + ("backup" to IntentString("true"))))) {
            val report = validator.validate(intent.copy(workflows = listOf(workflow.copy(steps = listOf(invalid)))))
            assertFalse(report.valid)
            assertFalse(report.bindings.single().resolved)
        }
        val privateField = text.replace("backup: {type: boolean", "backup: {type: text, sensitive: true")
        val sensitive = IntentCapabilityValidator(ModuleRegistry.fromDescriptors(listOf(privateField)))
        val literal = step.copy(params = step.params + ("backup" to IntentString("tag")))
        val result = sensitive.validate(intent.copy(workflows = listOf(workflow.copy(steps = listOf(literal)))))
        assertTrue(result.bindings.single().issues.any { it.code == "BINDING_SECRET_REFERENCE_REQUIRED" })
    }

    @Test fun moduleNamesCannotBecomeUnboundPortableStepsOrOverrideDenials() {
        val modules = ModuleRegistry.fromDescriptors(listOf(descriptor("scope", "BACKUP")))
        val normalizer = OperationIntentNormalizer(policy, modules)
        val read = "Use scope.sense scope:BACKUP"
        val draft = normalizer.draft(AiIntentRequest("$read. Never other:BACKUP."))
        assertNotNull(draft.sourceRequirements)
        val intent = draft.response.normalizedIntent
        val workflow = intent.workflows.single()
        val step = workflow.steps.single()
        val validator = IntentCapabilityValidator(modules)
        assertTrue(validator.validate(intent).valid)
        for (invalid in listOf(step.copy(uses = null, params = emptyMap()), step.copy(uses = "scope.archive"),
            step.copy(capability = StandardCapability.BACKUP), step.copy(params = step.params + ("extra" to IntentString("x"))))) {
            assertFalse(validator.validate(intent.copy(workflows = listOf(workflow.copy(steps = listOf(invalid))))).valid)
        }
        assertNull(normalizer.draft(AiIntentRequest("$read. Never scope:BACKUP.")).sourceRequirements)
        assertFalse(validator.validate(intent.copy(description = "Never scope:BACKUP.")).valid)
        assertTrue(validator.validate(intent.copy(description = "Never other:BACKUP.")).valid)
    }
}
