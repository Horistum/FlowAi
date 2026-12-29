// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.generators.manifest

import kotlin.test.*
import org.flowlang.ast.*
import org.flowlang.capabilities.CompatibilityAnalyzer
import org.flowlang.capabilities.SupportLevel
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.CanonicalExecutionGraphBuilder
import org.flowlang.compiler.CanonicalExecutionGraphDigestComputer
import org.flowlang.compiler.CanonicalExecutionGraphValidator
import org.flowlang.effects.CanonicalIntentEffectAuthority
import org.flowlang.effects.CanonicalIntentEffectAuthority.PlanOperands
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.FlowIntentExpressionParser
import org.flowlang.intent.*
import org.flowlang.modules.*
import org.flowlang.planner.FlowPlanner
import org.flowlang.planner.TaskNode

class ModuleOperationMaterializationTests {
    private val operation = ModuleOperation("aperture:COLLATE", "Collect observations from a sensor.")
    private val action = ModuleActionContract(
        name = "collect", targetTypes = setOf("instrument"),
        input = mapOf("sample" to SchemaField(SchemaType.TEXT, required = true)),
        effects = Effects(reads = listOf("sensor.samples"), creates = listOf("observation.batch")),
        operation = operation
    )
    private fun catalog(contract: ModuleActionContract = action, fields: Map<String, SchemaField> = emptyMap()) =
        ModuleCatalogIndex.fromModules(listOf(FlowModule("aperture", "1.0",
            systemTypes = mapOf("instrument" to SystemTypeContract("instrument", input = fields)),
            actions = mapOf(contract.name to contract))))

    private val step = IntentStep("capture", ModuleCapability(operation.name), uses = "aperture.collect",
        params = mapOf("system" to IntentString("source"), "sample" to IntentString("beam")))
    private val intent = IntentDocument(name = "observations", systems = listOf(IntentSystem("source", "instrument")),
        workflows = listOf(IntentWorkflow("main", IntentWorkflowKind.CUSTOM, steps = listOf(step))))
    private val modules = catalog()
    private val planner = FlowPlanner(modules)
    private fun lower() = FrontendCompilerComposition.intentPlanner(modules).plan(intent)

    @Test fun flowAndIntentRequireTheSameExactExtensionAndRetainItsEffects() {
        val raw = FlowDocument(imports = listOf(ModuleImportNode(name = "aperture", version = "1.0")),
            flow = FlowNode(name = "measure", systems = listOf(SystemNode(name = "source", systemType = "instrument")),
                steps = listOf(ActionNode(module = "aperture", action = "collect", target = ReferenceNode(path = listOf("source")),
                    params = mapOf("sample" to StringLiteralNode(value = "beam"))))))
        assertTrue(CanonicalIntentEffectAuthority.effectsFor(step.capability).isEmpty())
        val feature = "operation.aperture:COLLATE"
        val candidates = listOf("different", "partial", "exact").associateWith { key ->
            TargetCapability(key, key, sequentialTasks = SupportLevel.SUPPORTED, nativeRuntime = SupportLevel.SUPPORTED,
                features = when (key) {
                    "different" -> mapOf("operation.aperture:COLLATE_MORE" to SupportLevel.SUPPORTED,
                        "operation.elsewhere:COLLATE" to SupportLevel.SUPPORTED)
                    "partial" -> mapOf(feature to SupportLevel.PARTIAL)
                    else -> mapOf(feature to SupportLevel.SUPPORTED)
                })
        }
        for ((document, source) in listOf(raw to null, lower() to intent)) {
            val plan = planner.plan(document)
            ExecutionPlanMaterializationValidator.requireValid(plan, modules, PlanOperands(source, FlowIntentExpressionParser))
            val task = plan.tasks.single()
            assertEquals(operation.name, task.semanticCapability)
            assertEquals(listOf(EffectOperation.READ, EffectOperation.CREATE), task.effectModel.map { it.operation })
            assertEquals(listOf("sensor.samples", "observation.batch"), task.effects)
            assertTrue(feature in task.requiredCapabilities && feature in plan.requiredCapabilities)
            val report = CompatibilityAnalyzer(candidates).negotiate(plan)
            val byTarget = report.targets.associateBy { it.target }
            assertTrue(feature in byTarget.getValue("different").unsupported)
            assertTrue(feature in byTarget.getValue("partial").partial)
            assertTrue(feature in byTarget.getValue("exact").supported)
            assertTrue(report.recommendedTargets.isEmpty())
        }
    }

    @Test fun replayCannotSubstituteTheOperationOrRemoveItsObligations() {
        val plan = planner.plan(lower())
        val task = plan.tasks.single()
        val operands = PlanOperands(intent, FlowIntentExpressionParser)
        fun rejected(
            code: String, changed: TaskNode = task,
            installation: ModuleCatalog = modules, features: List<String> = plan.requiredCapabilities
        ) {
            val issues = ExecutionPlanMaterializationValidator.validate(
                plan.copy(nodes = listOf(changed), requiredCapabilities = features), installation, operands)
            assertTrue(issues.any { it.code == code }, issues.toString())
        }
        val binding = "planning.operation.binding.invalid"
        rejected(binding, task.copy(semanticCapability = "CUSTOM"))
        rejected(binding, task.copy(semanticCapability = null))
        rejected(binding, task.copy(target = "replacement"))
        rejected(binding, task.copy(sourceId = "other"))
        val swapped = task.params + ("sample" to "swapped")
        rejected(binding, task.copy(params = swapped, inputs = swapped))
        rejected(binding, task.copy(inputs = swapped))
        val injected = task.params + ("extra" to "unexpected")
        rejected(binding, task.copy(params = injected, inputs = injected))
        rejected(binding, installation = catalog(action.copy(input = action.input +
            ("nonce" to SchemaField(SchemaType.TEXT, required = true)))))
        rejected(binding, installation = catalog(action.copy(operation = operation.copy(name = "aperture:CLASSIFY"))))
        rejected(binding, installation = catalog(action.copy(operation = null)))
        rejected(binding, task.copy(semanticCapability = null), catalog(action.copy(operation = null)))
        rejected("planning.effect.evidence.invalid", installation = catalog(action.copy(
            effects = Effects(updates = listOf("sensor.samples"), creates = listOf("observation.batch")))))
        rejected("planning.operation.feature.missing", task.copy(requiredCapabilities = listOf("task.execute")))
        rejected("planning.operation.feature.missing", features = listOf("task.execute"))
        rejected("planning.operation.feature.missing", installation = catalog(
            action.copy(requiredCapabilities = listOf("transport.independent"))))
    }

    @Test fun graphValidationRejectsForgedRolesWithoutConsultingAnInstallation() {
        val role = ResourceOperandBinding("sample", "region")
        val installed = catalog(action.copy(
            input = action.input + ("region" to SchemaField(SchemaType.TEXT, required = true)),
            effects = Effects.bound(listOf(ModuleResourceEffect(ModuleEffectBucket.READS, "sensor.samples", role)))
        ))
        val authored = step.copy(params = step.params + ("region" to IntentString("north")))
        val source = intent.copy(workflows = listOf(intent.workflows.single().copy(steps = listOf(authored))))
        val plan = FlowPlanner(installed).plan(FrontendCompilerComposition.intentPlanner(installed).plan(source))
        val task = plan.tasks.single()
        val effect = task.effectModel.single()
        fun validate(candidate: TaskNode) = CanonicalExecutionGraphValidator.validate(
            CanonicalExecutionGraphBuilder.build(plan.copy(nodes = listOf(candidate))))
        assertTrue(validate(task).valid)
        for (invalid in listOf(
            task.copy(module = "other"),
            task.copy(semanticCapability = "VERIFY"),
            task.copy(requiredCapabilities = task.requiredCapabilities - operation.requiredFeature),
            task.copy(effectModel = listOf(effect.copy(domain = EffectDomain.STATE_RECOVERY))),
            task.copy(effectModel = listOf(effect.copy(external = false))),
            task.copy(effectModel = listOf(org.flowlang.effects.SemanticEffect(EffectDomain.UNKNOWN,
                EffectOperation.DELETE, effect.resource, resourceBinding = role))),
            task.copy(effectModel = listOf(effect.copy(resourceBinding = role.copy(parameter = "missing")))),
            task.copy(effectModel = listOf(effect.copy(resourceBinding = role.copy(scopeParameter = "missing")))),
            task.copy(effectModel = listOf(effect, effect.copy(resourceBinding = null))),
            task.copy(effectModel = listOf(effect, effect.copy(resource = "different"))),
            task.copy(effectModel = listOf(effect, effect)),
            task.copy(destructive = true)
        )) {
            val report = validate(invalid)
            assertTrue(report.issues.any { it.code == "graph.resource.binding.invalid" }, invalid.toString())
        }
    }

    @Test fun allocationOutputIsBoundToOneFieldAndCommitsToTheGraphIdentity() {
        val role = ResourceOperandBinding("sample", output = "assigned")
        val field = SchemaField(SchemaType.MAP, required = true)
        val installed = catalog(action.copy(
            input = mapOf("sample" to field),
            output = mapOf("assigned" to field, "other" to field),
            effects = Effects.bound(listOf(ModuleResourceEffect(ModuleEffectBucket.CREATES, "batch", role)))
        ))
        val request = IntentObject(mapOf("type" to IntentString("batch"), "scope" to IntentString("north")))
        fun sourceFor(address: IntentValue): IntentDocument {
            val authored = step.copy(params = step.params + ("sample" to address))
            return intent.copy(workflows = listOf(intent.workflows.single().copy(steps = listOf(authored))))
        }
        val source = sourceFor(request)
        for (invalid in listOf(
            IntentRef(listOf("pointer")),
            IntentObject(request.fields + ("scope" to IntentRef(listOf("area")))),
            IntentObject(request.fields + ("key" to IntentString("preselected"))),
            IntentObject(request.fields + ("type" to IntentString("sibling")))
        )) {
            val issues = IntentCapabilityValidator(installed).validate(sourceFor(invalid)).issues
            assertTrue(issues.any { it.code == "BINDING_RESOURCE_OPERAND_INVALID" }, issues.toString())
        }
        val plan = FlowPlanner(installed).plan(FrontendCompilerComposition.intentPlanner(installed).plan(source))
        val task = plan.tasks.single()
        val name = requireNotNull(task.resultName)
        fun graph(candidate: TaskNode) = CanonicalExecutionGraphBuilder.build(plan.copy(nodes = listOf(candidate)))
        assertTrue(CanonicalExecutionGraphValidator.validate(graph(task)).valid)
        assertTrue(role.matchesAllocation(name, task.outputs, name, listOf("assigned")))
        assertFalse(role.matchesAllocation(name, task.outputs, name, listOf("other")))
        assertFalse(role.matchesAllocation(name, task.outputs, name, emptyList()))
        assertFalse(role.matchesAllocation(name, task.outputs, "assigned", emptyList()))
        assertTrue(role.matchesAllocation(null, listOf("assigned"), "assigned", emptyList()))
        for (invalid in listOf(
            task.copy(resultName = null, outputs = emptyList()),
            task.copy(outputs = listOf("other")),
            task.copy(resultName = "assigned", outputs = listOf("assigned"))
        )) {
            val report = CanonicalExecutionGraphValidator.validate(graph(invalid))
            assertTrue(report.issues.any { it.code == "graph.resource.binding.invalid" }, report.issues.toString())
        }
        val swapped = task.copy(effectModel = listOf(task.effectModel.single().copy(resourceBinding = role.copy(output = "other"))))
        assertNotEquals(CanonicalExecutionGraphDigestComputer.digest(graph(task).graph),
            CanonicalExecutionGraphDigestComputer.digest(graph(swapped).graph))
        val operands = PlanOperands(source, FlowIntentExpressionParser)
        ExecutionPlanMaterializationValidator.requireValid(plan, installed, operands)
        val issues = ExecutionPlanMaterializationValidator.validate(plan.copy(nodes = listOf(swapped)), installed, operands)
        assertTrue(issues.any { it.code == "planning.effect.evidence.invalid" }, issues.toString())
    }

    @Test fun preservingAnIdentityBindsOnlyTheDeclaredFieldWithoutAuthorizingAnAllocation() {
        val role = ResourceOperandBinding("sample", preservesAs = "carried")
        val field = SchemaField(SchemaType.MAP, required = true)
        val installed = catalog(action.copy(
            input = mapOf("sample" to field),
            output = mapOf("carried" to field, "other" to field),
            effects = Effects.bound(listOf(ModuleResourceEffect(ModuleEffectBucket.READS, "batch", role)))
        ))
        val address = IntentObject(mapOf("type" to IntentString("batch"), "scope" to IntentString("north"),
            "key" to IntentString("42")))
        val authored = step.copy(params = step.params + ("sample" to address))
        val source = intent.copy(workflows = listOf(intent.workflows.single().copy(steps = listOf(authored))))
        val plan = FlowPlanner(installed).plan(FrontendCompilerComposition.intentPlanner(installed).plan(source))
        val task = plan.tasks.single()
        val name = requireNotNull(task.resultName)
        fun graph(candidate: TaskNode) = CanonicalExecutionGraphBuilder.build(plan.copy(nodes = listOf(candidate)))
        assertTrue(CanonicalExecutionGraphValidator.validate(graph(task)).valid)
        assertTrue(role.matchesOutput(name, task.outputs, name, listOf("carried")))
        assertTrue(role.matchesOutput(null, listOf("carried"), "carried", emptyList()))
        assertFalse(role.matchesOutput(name, task.outputs, name, listOf("other")))
        assertFalse(role.matchesOutput(name, task.outputs, name, listOf("carried", "key")))
        assertFalse(role.matchesAllocation(name, task.outputs, name, listOf("carried")))
        val missing = CanonicalExecutionGraphValidator.validate(graph(task.copy(resultName = null, outputs = emptyList())))
        assertTrue(missing.issues.any { it.code == "graph.resource.binding.invalid" }, missing.issues.toString())

        val operands = PlanOperands(source, FlowIntentExpressionParser)
        ExecutionPlanMaterializationValidator.requireValid(plan, installed, operands)
        for (replacement in listOf(role.copy(preservesAs = "other"), role.copy(preservesAs = null))) {
            val swapped = task.copy(effectModel = listOf(task.effectModel.single().copy(resourceBinding = replacement)))
            assertNotEquals(CanonicalExecutionGraphDigestComputer.digest(graph(task).graph),
                CanonicalExecutionGraphDigestComputer.digest(graph(swapped).graph))
            val issues = ExecutionPlanMaterializationValidator.validate(plan.copy(nodes = listOf(swapped)), installed, operands)
            assertTrue(issues.any { it.code == "planning.effect.evidence.invalid" }, issues.toString())
        }
    }

    @Test fun aFlowResultOutsideTheReviewGrammarNeedsAnExplicitUsableDirectOutput() {
        val role = ResourceOperandBinding("request", output = "assigned")
        val longest = "r".repeat(128)
        assertTrue(role.matchesAllocation(longest, listOf(longest), longest, listOf("assigned")))
        for (result in listOf(longest + "x", "_private", "résultat", "true", "nested.field")) {
            assertFalse(role.exposesAllocation(result, listOf(result)))
            val outputs = listOf(result, "assigned")
            assertTrue(role.exposesAllocation(result, outputs))
            assertTrue(role.matchesAllocation(result, outputs, "assigned", emptyList()))
            assertFalse(role.matchesAllocation(result, outputs, result, listOf("assigned")))
        }
    }

    @Test fun equalOperandsAndLegacyLabelsCannotHideAChangedResourceRole() {
        val role = ResourceOperandBinding("sample", "region")
        val arguments = mapOf("sample" to "beam", "alternate" to "beam", "region" to "north", "zone" to "north")
        fun installation(binding: ResourceOperandBinding) = catalog(action.copy(
            input = arguments.mapValues { SchemaField(SchemaType.TEXT, required = true) },
            effects = Effects.bound(listOf(ModuleResourceEffect(ModuleEffectBucket.READS, "sensor.samples", binding)))
        ))
        val installed = installation(role)
        val authored = step.copy(params = step.params + arguments.mapValues { IntentString(it.value) })
        val source = intent.copy(workflows = listOf(intent.workflows.single().copy(steps = listOf(authored))))
        val plan = FlowPlanner(installed).plan(FrontendCompilerComposition.intentPlanner(installed).plan(source))
        val operands = PlanOperands(source, FlowIntentExpressionParser)
        val task = plan.tasks.single()
        val effect = task.effectModel.single()
        assertEquals(role, effect.resourceBinding)
        assertEquals(listOf("sensor.samples"), task.effects)
        assertEquals(task.params.getValue("sample"), task.params.getValue("alternate"))
        assertEquals(task.params.getValue("region"), task.params.getValue("zone"))
        ExecutionPlanMaterializationValidator.requireValid(plan, installed, operands)

        fun rejected(candidate: TaskNode, inventory: ModuleCatalog) {
            val issues = ExecutionPlanMaterializationValidator.validate(
                plan.copy(nodes = listOf(candidate)), inventory, operands)
            assertTrue(issues.any { it.code == "planning.effect.evidence.invalid" }, issues.toString())
        }
        for (replacement in listOf(role.copy(parameter = "alternate"), role.copy(scopeParameter = "zone"))) {
            rejected(task, installation(replacement))
            rejected(task.copy(effectModel = listOf(effect.copy(resourceBinding = replacement))), installed)
        }
        rejected(task.copy(effectModel = listOf(effect.copy(resourceBinding = null))), installed)
    }

    @Test fun onlyAuthoredFieldsAndActualInheritedValuesAndDefaultsSurviveReplay() {
        val installed = catalog(action.copy(input = action.input + mapOf(
            "mode" to SchemaField(SchemaType.TEXT, defaultValue = "relative"),
            "adjustment" to SchemaField(SchemaType.TEXT)
        )), fields = mapOf("unit" to SchemaField(SchemaType.TEXT, required = true)))
        val source = intent.copy(systems = listOf(intent.systems.single().copy(config = mapOf("unit" to IntentString("nm")))))
        val plan = FlowPlanner(installed).plan(FrontendCompilerComposition.intentPlanner(installed).plan(source))
        val operands = PlanOperands(source, FlowIntentExpressionParser)
        val task = plan.tasks.single()
        assertEquals(setOf("sample", "unit", "mode"), task.params.keys)
        ExecutionPlanMaterializationValidator.requireValid(plan, installed, operands)
        for (key in listOf("unit", "mode", "adjustment")) {
            val params = task.params + (key to "substituted")
            val changed = task.copy(params = params, inputs = params)
            val issues = ExecutionPlanMaterializationValidator.validate(
                plan.copy(nodes = listOf(changed)), installed, operands)
            assertTrue(issues.any { it.code == "planning.operation.binding.invalid" }, key)
        }
    }
}
