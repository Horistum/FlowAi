// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import org.flowlang.ai.normalization.*
import org.flowlang.frontend.ai.*
import org.flowlang.intent.*
import org.flowlang.modules.*
import org.flowlang.safety.EnvironmentSafetyPolicy

/** Order only. Data edges must already be present in the argument values. */
internal fun orderedOperations(steps: List<IntentStep>): List<IntentStep> = steps.mapIndexed { index, step ->
    val previous = steps.getOrNull(index - 1) ?: return@mapIndexed step
    step.copy(requires = (step.requires + previous.id).distinct())
}

/**
 * Capture only grammar-owned declarations. No caller-supplied requirements or
 * reviewer answers enter normalization. A partial reading cannot select a pack.
 */
internal object DeclaredOperations {
    fun read(
        request: AiIntentRequest,
        targets: SourceTargetCatalog,
        modules: ModuleCatalog?,
        policy: EnvironmentSafetyPolicy
    ): NormalizationDraft? {
        val coverage = SourceGoalContract.inspect(request, targets)
        val contract = coverage.contract
        if (contract == null) {
            if (!coverage.partial && !coverage.embeddedOperand) return null
            // Only a standalone creation hint can use the legacy template. A
            // runner, destination or managed environment must retain its role.
            val hint = coverage.infrastructure
            if (hint?.clusterRole == "provision" && hint.following.isEmpty() && hint.orchestrationTarget == null &&
                request.context.operationScope == null && !InfrastructureGoalReader.hasScopeMarker(request.userText)) return null
            return blocked(request, "source.operations",
                "Which complete ordered operations, arguments and restrictions should this draft preserve?")
        }
        if (contract.target != null && contract.target != request.context.target)
            return blocked(request, "context.target", "Which explicit target matches the requested deliverable?")

        val steps = mutableListOf<IntentStep>()
        val systems = mutableListOf<IntentSystem>()
        val catalog by lazy { modules?.let(ModuleCatalogIndex::capture) }
        val producers = mutableListOf<ModuleActionContract>()
        for (record in OperationEvidence.declared(contract)) {
            if (record.occurrence == null) {
                steps += IntentStep(id(record.position), record.capability, params = record.literals)
                continue
            }
            val binding = catalog?.let { bind(it, record, producers) }
                ?: return blocked(request, "operations[${record.position}].binding",
                    "Which single installed action, system and typed arguments define operation ${record.position}?")
            steps += binding.step
            systems += binding.system
            producers += binding.action
        }
        for (rule in contract.requirements.requirements) {
            val contradicted = when (val check = rule.check) {
                is ForbiddenCapability -> steps.any { it.capability == check.capability }
                is DisabledOption -> steps.any { it.capability == check.capability &&
                    it.params[check.parameter]?.let { value -> value != IntentBoolean(false) } == true }
                else -> false
            }
            if (contradicted) return blocked(request, "source.operations", "Which conflicting operation or prohibition should apply?")
        }

        val intent = IntentDocument(name = "declared-operations", description = request.userText, systems = systems,
            workflows = listOf(IntentWorkflow("main", IntentWorkflowKind.CUSTOM, orderedOperations(steps))))
        intent.sourceDirectives(request.sourceDirectives())
        val questions = request.directiveQuestions() + IntentEnvironmentDecisions.assess(intent, policy).missing.map {
            ClarificationQuestion(it.id, it.field, ClarificationSeverity.REQUIRED, it.question)
        }
        return NormalizationDraft(response(request, intent, questions), RequestRequirementsReader.fromSource(contract, targets))
    }

    private fun id(position: Int) = "operation_$position"

    private data class Binding(val step: IntentStep, val system: IntentSystem, val action: ModuleActionContract)

    /** Only an unambiguous, fully declared call may be offered as a bound draft. */
    private fun bind(catalog: ModuleCatalogIndex, record: OperationEvidence, producers: List<ModuleActionContract>): Binding? {
        val op = record.occurrence ?: return null
        val module = catalog.allModules().singleOrNull { it.name.equals(op.implementation, ignoreCase = true) } ?: return null
        val fields = op.inputs.keys + op.valueFrom.keys
        // Disambiguate by the declared signature alone. A safety restriction or a missing
        // provider must never make a competing implementation win a tie.
        val (name, action) = module.actions.entries.singleOrNull { (_, action) ->
            op.capability.name in action.implementedCapabilities &&
                (action.additionalParams || action.input.keys.containsAll(fields)) &&
                action.input.all { (key, field) -> !field.required || field.defaultValue != null || key in fields }
        } ?: return null
        val type = action.targetTypes.singleOrNull() ?: return null
        val system = module.systemTypes[type] ?: return null
        if (name != action.name || IntentSystemTypeAuthority.bindingType(type) != type ||
            system.input.values.any { it.required || it.defaultValue != null } ||
            action.secrets.isNotEmpty() || action.safety.destructive || action.safety.requiresApproval || action.safety.requiresSafety)
            return null
        if (fields.any { it in CanonicalIntentMeaningAuthority.BINDING_METADATA_PARAMS } ||
            action.input.any { (key, field) -> (field.required || field.defaultValue != null) && key !in fields }) return null
        val systemId = "system_${op.position}"
        val params = mutableMapOf<String, IntentValue>("system" to IntentString(systemId))
        for ((key, value) in op.inputs) {
            val field = action.input[key] ?: return null
            if (field.sensitive || !SchemaTypeCompatibility.accepts(field.type, SchemaTypeCompatibility.defaultValueKind(value)))
                return null
            params[key] = record.literals.getValue(key)
        }
        for ((key, source) in op.valueFrom) {
            val ref = source as? OccurrenceOutput ?: return null
            val output = producers.getOrNull(ref.step - 1)?.output?.get(ref.output) ?: return null
            val input = action.input[key] ?: return null
            if (input.sensitive || output.sensitive || output.type in setOf(SchemaType.SECRET, SchemaType.ANY) ||
                input.type != output.type || input.required && !output.required) return null
            params[key] = IntentRef(listOf(id(ref.step), ref.output))
        }
        return Binding(IntentStep(id(op.position), op.capability, uses = "${module.name}.$name", params = params),
            IntentSystem(systemId, type), action)
    }

    private fun blocked(request: AiIntentRequest, field: String, question: String): NormalizationDraft {
        val intent = IntentDocument(name = "unresolved-operations", description = request.userText)
        val issue = ClarificationQuestion("unresolved-operations", field, ClarificationSeverity.REQUIRED, question)
        return NormalizationDraft(response(request, intent, listOf(issue)), null)
    }

    private fun response(request: AiIntentRequest, intent: IntentDocument, questions: List<ClarificationQuestion>): AiIntentResponse {
        val blocked = questions.isNotEmpty()
        val draft = if (!blocked) intent else intent.copy(policies = listOf(IntentPolicy(
            "normalization-required-clarification", IntentPolicyType.SAFETY, "requiresClarification",
            "Required clarification must be resolved before lowering.")))
        val coverage = if (blocked) 0.0 else 1.0
        return AiIntentResponse(draft, NormalizationReport(
            mode = request.mode, classification = IntentClassification("declared-operations", coverage),
            confidence = ConfidenceScore(coverage, coverage, coverage, coverage, 0.0),
            missingDecisions = questions.map { it.field }, openQuestions = questions,
            safetyGates = questions.map { "requiresClarification:${it.field}" },
            targetPortability = TargetPortabilityDisposition(request.context.target ?: "not-specified"),
            explanation = listOf(if (blocked) "Operation composition needs clarification. No template was selected."
                else "Composed the declared sequence. Coverage measures source capture only. Compilation and target checks remain required.")
        ))
    }
}
