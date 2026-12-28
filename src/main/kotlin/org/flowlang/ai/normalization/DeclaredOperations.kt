// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.ai.normalization

import org.flowlang.effects.CanonicalIntentEffectAuthority
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.EffectDomain
import org.flowlang.frontend.ai.*
import org.flowlang.intent.*
import org.flowlang.modules.*
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.standard.StandardCapabilityContracts

/** A source contract travels next to the proposal for post-compilation fidelity checks. */
class NormalizationDraft internal constructor(
    val response: AiIntentResponse,
    val sourceRequirements: CapturedRequestRequirements?
)

/** Recognizes complete source declarations without consulting a template inventory. */
class OperationIntentNormalizer(
    private val policy: EnvironmentSafetyPolicy,
    private val modules: ModuleCatalog,
    private val targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY
) : AiIntentProvider {
    override fun normalize(request: AiIntentRequest): AiIntentResponse = draft(request).response

    fun draft(request: AiIntentRequest): NormalizationDraft =
        dispatch(request, policy, modules, targets, null)

    companion object {
        const val PROVIDER_ID = "declared-operations"

        /**
         * A distribution may offer suggestions for unstructured text. The frontend
         * decides eligibility before calling it. Only a captured declaration can
         * supply source requirements, even if a suggestion looks complete.
         */
        fun draftWithSuggestions(
            request: AiIntentRequest,
            policy: EnvironmentSafetyPolicy,
            modules: ModuleCatalog?,
            targets: SourceTargetCatalog,
            suggest: (InfrastructureGoal?) -> AiIntentResponse?
        ): NormalizationDraft = dispatch(request, policy, modules, targets, suggest)

        private fun dispatch(
            request: AiIntentRequest,
            policy: EnvironmentSafetyPolicy,
            modules: ModuleCatalog?,
            targets: SourceTargetCatalog,
            suggest: ((InfrastructureGoal?) -> AiIntentResponse?)?
        ): NormalizationDraft {
            require(request.userText.isNotBlank()) { "Normalization input must not be blank." }
            val coverage = SourceGoalContract.inspect(request, targets)
            coverage.contract?.let { return DeclaredOperations.compose(request, it, targets, modules, policy) }
            requireNotNull(suggest) {
                "Provide a complete ordered operation declaration. For free text use flow-author plan " +
                    "with your goal, --config <provider.json> and --out <new-directory>."
            }
            // Incomplete source evidence can only be offered as a standalone hint.
            // Never strip a placement to make a suggestion eligible.
            val hint = if (coverage.partial || coverage.embeddedOperand) {
                coverage.infrastructure?.takeIf {
                    request.context.operationScope == null && !InfrastructureGoalReader.hasScopeMarker(request.userText)
                } ?: return DeclaredOperations.incomplete(request)
            } else null
            val response = suggest(hint) ?: return DeclaredOperations.incomplete(request)
            return NormalizationDraft(response, null)
        }
    }
}

/** Conflict checks follow the retained request, independent of how the steps were composed. */
fun AiIntentRequest.directiveQuestions(): List<ClarificationQuestion> =
    IntentSourceDirectiveConcept.entries.mapNotNull { concept ->
        if (!sourceDirectives()[concept].conflicting) return@mapNotNull null
        val name = concept.name.lowercase()
        val subject = if (concept == IntentSourceDirectiveConcept.REPOSITORY) "repository access" else name
        ClarificationQuestion(
            "conflicting-$name-directive", "source.$name", ClarificationSeverity.REQUIRED,
            "The request both requires and denies $subject. Which instruction is authoritative?"
        )
    }

/** Order only. Data edges must already be present in the argument values. */
fun orderedOperations(steps: List<IntentStep>): List<IntentStep> = steps.mapIndexed { index, step ->
    val previous = steps.getOrNull(index - 1) ?: return@mapIndexed step
    step.copy(requires = (step.requires + previous.id).distinct())
}

/**
 * Capture only grammar-owned declarations. No caller-supplied requirements or
 * reviewer answers enter normalization. A partial reading cannot select a pack.
 */
internal object DeclaredOperations {
    fun compose(
        request: AiIntentRequest,
        contract: SourceGoalContract,
        targets: SourceTargetCatalog,
        modules: ModuleCatalog?,
        policy: EnvironmentSafetyPolicy
    ): NormalizationDraft {
        if (contract.target != null && contract.target != request.context.target)
            return blocked(request, "context.target", "Which explicit target matches the requested deliverable?")

        val steps = mutableListOf<IntentStep>()
        val systems = linkedMapOf<SystemKey, IntentSystem>()
        val catalog by lazy { modules?.let(ModuleCatalogIndex::capture) }
        val producers = mutableMapOf<Int, ModuleActionContract>()
        for (record in OperationEvidence.declared(contract)) {
            if (record.occurrence == null) {
                val effects = CanonicalIntentEffectAuthority.effectsFor(record.capability, record.literals)
                if (effects.any { it.domain == EffectDomain.UNKNOWN || it.operation == EffectOperation.DELETE })
                    return blocked(request, "operations[${record.position}].effects",
                        "Which reviewed action and controls authorize operation ${record.position}?")
                steps += IntentStep(id(record.position), record.capability, params = record.literals)
                continue
            }
            val binding = catalog?.let { bind(it, record, producers, systems) }
                ?: return blocked(request, "operations[${record.position}].binding",
                    "Which single installed action, system and typed arguments define operation ${record.position}?")
            steps += binding.step
            producers[record.position] = binding.action
        }
        for (rule in contract.requirements.requirements) {
            val contradicted = when (val check = rule.check) {
                is ForbiddenCapability -> steps.any { it.capability == check.capability } ||
                    producers.values.any { check.capability.name in it.implementedCapabilities }
                is DisabledOption -> steps.any { it.capability == check.capability &&
                    it.params[check.parameter]?.let { value -> value != IntentBoolean(false) } == true }
                else -> false
            }
            if (contradicted) return blocked(request, "source.operations", "Which conflicting operation or prohibition should apply?")
        }

        val intent = IntentDocument(name = "declared-operations", description = request.userText, systems = systems.values.toList(),
            workflows = listOf(IntentWorkflow("main", IntentWorkflowKind.CUSTOM, orderedOperations(steps))))
        intent.sourceDirectives(request.sourceDirectives())
        val questions = request.directiveQuestions() + IntentEnvironmentDecisions.assess(intent, policy, catalog).missing.map {
            ClarificationQuestion(it.id, it.field, ClarificationSeverity.REQUIRED, it.question)
        }
        return NormalizationDraft(response(request, intent, questions), RequestRequirementsReader.fromSource(contract, targets))
    }

    private fun id(position: Int) = "operation_$position"

    private data class Binding(val step: IntentStep, val action: ModuleActionContract)
    private data class SystemKey(val type: String, val placement: Map<String, Any>)

    /** Test the signature before checking permission. A sensitive or untyped competitor
     * cannot silently make another implementation the winner. */
    private fun ModuleActionContract.matches(
        op: OperationOccurrence, fields: Set<String>, outputs: Map<String, SchemaField>
    ): Boolean {
        if (!supportsOperation(op.capability.name) || !additionalParams && !input.keys.containsAll(fields) ||
            input.any { (key, field) -> field.required && field.defaultValue == null && key !in fields }) return false
        for (key in fields) {
            val field = input[key] ?: continue // additionalParams
            if (field.type == SchemaType.SECRET || field.type == SchemaType.ANY) continue
            val output = outputs[key]
            if (output != null) {
                if (field.type != output.type) return false
            } else if (!SchemaTypeCompatibility.accepts(field.type, SchemaTypeCompatibility.defaultValueKind(op.inputs.getValue(key)))) {
                return false
            }
        }
        return true
    }

    private fun bind(
        catalog: ModuleCatalogIndex, record: OperationEvidence, producers: Map<Int, ModuleActionContract>,
        systems: MutableMap<SystemKey, IntentSystem>
    ): Binding? {
        val op = record.occurrence ?: return null
        val module = catalog.allModules().singleOrNull { it.name.equals(op.implementation, ignoreCase = true) } ?: return null
        // An explicitly qualified call must use the exact installed spelling.
        // The uniqueness check above also vetoes case-colliding catalog owners.
        if (op.action != null && module.name != op.implementation) return null
        if (op.capability is ModuleCapability && op.action == null) return null
        if (op.capability is StandardCapability &&
            StandardCapabilityContracts.requireContract(op.capability).loweringStrategy == "approval-gate") return null
        val fields = op.inputs.keys + op.valueFrom.keys
        if (fields.any { it in CanonicalIntentMeaningAuthority.bindingMetadata(op.capability) }) return null
        val params = record.literals.toMutableMap()
        val outputs = op.valueFrom.mapValues { (key, source) ->
            val ref = source as? OccurrenceOutput ?: return null
            val output = producers[ref.step]?.output?.get(ref.output) ?: return null
            if (output.sensitive || output.type == SchemaType.SECRET || output.type == SchemaType.ANY) return null
            params[key] = IntentRef(listOf(id(ref.step), ref.output))
            output
        }
        val (name, action) = module.actions.entries.singleOrNull { (name, action) ->
            (op.action == null || name == op.action) && action.matches(op, fields, outputs)
        } ?: return null
        if (action.operation != null && !CanonicalIntentMeaningAuthority.canSuggest(module, action)) return null
        val type = action.targetTypes.singleOrNull() ?: return null
        val system = module.systemTypes[type] ?: return null
        if (name != action.name || IntentSystemTypeAuthority.bindingType(type) != type ||
            system.input.values.any { it.required || it.defaultValue != null } ||
            action.secrets.isNotEmpty() || action.safety.destructive || action.safety.requiresApproval || action.safety.requiresSafety)
            return null
        if (action.input.any { (key, field) -> field.defaultValue != null && key !in fields }) return null
        for (key in fields) {
            val input = action.input[key] ?: return null
            if (input.sensitive || input.type == SchemaType.SECRET) return null
            val output = outputs[key] ?: continue
            if (input.required && !output.required) return null
            if (input.type != SchemaType.ANY && input.type != output.type) return null
        }
        val effects = CanonicalIntentMeaningAuthority.boundEffects(IntentStep(id(op.position), op.capability, params = params), action)
        if (effects.any { it.operation == EffectOperation.DELETE } ||
            CanonicalIntentMeaningAuthority.conflictingEffects(effects, action)) return null

        // A system type has one catalog owner. The placement key preserves both
        // the role and the exact location, independently of operation identity.
        val key = SystemKey(type, op.inputs.filterKeys { it in OperationSequence.placement })
        val target = systems.getOrPut(key) { IntentSystem("system_${systems.size + 1}", type) }
        params[CanonicalIntentMeaningAuthority.BINDING_SYSTEM_PARAM] = IntentString(target.name)
        return Binding(IntentStep(id(op.position), op.capability, uses = "${module.name}.$name", params = params), action)
    }

    fun incomplete(request: AiIntentRequest): NormalizationDraft = blocked(request, "source.operations",
        "Which complete ordered operations, arguments and restrictions should this draft preserve?")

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
            mode = request.mode, classification = IntentClassification(OperationIntentNormalizer.PROVIDER_ID, coverage),
            confidence = ConfidenceScore(coverage, coverage, coverage, coverage, 0.0),
            missingDecisions = questions.map { it.field }, openQuestions = questions,
            safetyGates = questions.map { "requiresClarification:${it.field}" },
            targetPortability = TargetPortabilityDisposition(request.context.target ?: "not-specified"),
            explanation = listOf(if (blocked) "Operation composition needs clarification. No template was selected."
                else "Composed the declared sequence. Coverage measures source capture only. Compilation and target checks remain required.")
        ))
    }
}
