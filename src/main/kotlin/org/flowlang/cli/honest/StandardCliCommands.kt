// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.frontend.FrontendCompilerComposition

import java.io.File
import org.flowlang.frontend.ai.RequestRequirementsReader
import org.flowlang.adapters.maturity.AdapterTargetMaturityPublisher
import org.flowlang.capabilities.CompatibilityAnalyzer
import org.flowlang.compiler.FlowCompilationService
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.intent.CanonicalIntentMeaningAuthority
import org.flowlang.intent.IntentSystemTypeAuthority
import org.flowlang.modules.ContinuityContract
import org.flowlang.modules.SchemaType
import org.flowlang.modules.SchemaTypeCompatibility
import org.flowlang.modules.SchemaValueKind
import org.flowlang.modules.ModuleContractAnalyzer
import org.flowlang.modules.ModuleRegistry
import org.flowlang.preview.PlanPreview
import org.flowlang.scenarios.ScenarioPackRegistry
import org.flowlang.standard.StandardIntentCatalog
import org.flowlang.distribution.reference.ReferenceTargetProjections

/** Explicit non-release CLI commands. There is no legacy fallback entrypoint. */
internal object StandardCliCommands {
    val names: Set<String> = setOf(
        "flow",
        "catalog",
        "goal-contract",
        "targets",
        "modules",
        "scenarios",
        "scenario"
    )

    fun run(command: String, args: CliArguments, output: CliOutputCollector, contractRoot: File? = null) {
        when (command) {
            "flow" -> runFlow(args, output, requireNotNull(contractRoot))
            "catalog" -> runCatalog(args, output)
            "goal-contract" -> {
                val root = requireNotNull(contractRoot)
                val catalog = sourceTargetCatalog(targetRegistry(root).keys, ReferenceTargetProjections.fromContracts(root))
                val coverage = RequestRequirementsReader.readSourceGoalCoverage(File(args.positionals.single()), catalog)
                if (args.has(CliFlagOption.EXPLAIN)) output.section("FLOW SOURCE GOAL COVERAGE", listOf(coverage))
                else output.section("FLOW SOURCE GOAL CONTRACT", listOfNotNull(coverage.contract))
            }
            "targets" -> runTargets(args, output, requireNotNull(contractRoot))
            "modules" -> runModules(args, output, requireNotNull(contractRoot))
            "scenarios" -> runScenarios(args, output)
            "scenario" -> runScenario(args, output)
            else -> error("Unsupported explicit standard command '$command'.")
        }
    }

    private fun runFlow(args: CliArguments, output: CliOutputCollector, contractRoot: File) {
        val source = args.positionals.singleOrNull()
            ?: error("flow requires a source .flow file.")
        val file = File(source)
        require(file.isFile) { "Flow file does not exist: $source" }
        val modules = moduleRegistry(contractRoot)
        val compilation = FlowSourceFrontend(FrontendCompilerComposition.compiler(modules, StandardEnvironmentSafetyPolicyNotes.policy(contractRoot)))
            .compile(file)
            .requireAccepted()
        val plan = compilation.executionPlan
        val targets = targetRegistry(contractRoot)
        output.section("FLOW AST", compilation.ast)
        output.section("VALIDATION REPORT", compilation.validation)
        output.section("EXECUTION PLAN", plan)
        output.section("CANONICAL EXECUTION PLAN", compilation.canonicalPlan)
        val resources = resourceTargets(compilation)
        if (resources.isNotEmpty()) output.section("RESOURCE REVIEW TARGETS",
            mapOf("graphDigest" to compilation.graphDigest.value, "resourceTargets" to resources))
        output.section("PLAN PREVIEW", PlanPreview().render(plan))
        output.section("TARGET-NEUTRAL NEGOTIATION REPORT", CompatibilityAnalyzer(targets).negotiate(plan))
    }

    private fun runCatalog(args: CliArguments, output: CliOutputCollector) {
        if (args.has(CliFlagOption.MARKDOWN)) {
            output.text(StandardIntentCatalog.markdown())
        } else {
            output.section("FLOW STANDARD INTENT CATALOG", StandardIntentCatalog.definitions)
        }
    }

    private fun runTargets(args: CliArguments, output: CliOutputCollector, contractRoot: File) {
        val targets = targetRegistry(contractRoot)
        if (args.has(CliFlagOption.IDS)) {
            output.section("FLOW TARGET IDS", targets.keys.sorted())
            return
        }
        output.section("FLOW TARGET CAPABILITY DECLARATIONS", targets.values.sortedBy { it.target })
        output.section(
            "FLOW TARGET MATURITY REPORT",
            AdapterTargetMaturityPublisher(
                rootDir = contractRoot,
                targets = targets,
                projections = ReferenceTargetProjections.fromContracts(contractRoot)
            ).analyze()
        )
    }

    /** Declared action inputs; adapter support is assessed separately on an actual plan. */
    private data class InstalledOperation(
        val capability: String,
        val description: String,
        val requiredParams: List<String>,
        val optionalParams: List<String>,
        val bindingOnlyParams: List<String> = emptyList(),
        val loweringStrategy: String = "module-action"
    )

    private data class ModuleBindingChoice(
        val uses: String,
        val capabilities: List<String>,
        val operations: List<InstalledOperation>?,
        val resourceEffects: List<org.flowlang.effects.SemanticEffect>?,
        val requiredSystemConfig: Map<String, List<String>>,
        val publicSystemInputs: Map<String, Map<String, String>>,
        val inputs: Map<String, String>,
        val outputs: Map<String, String>,
        val requiredOutputs: List<String>,
        val requiredInputs: List<String>,
        val sensitiveInputs: List<String>,
        val literalKinds: Map<String, List<String>>,
        val continuity: ContinuityContract,
        val additionalParams: Boolean
    )

    private fun runModules(args: CliArguments, output: CliOutputCollector, contractRoot: File) {
        val registry = moduleRegistry(contractRoot)
        if (!args.has(CliFlagOption.BINDINGS)) {
            output.section("FLOW CAPABILITY MODULE CONTRACT REPORT", ModuleContractAnalyzer.analyze(registry))
            return
        }
        val bindings = registry.allModules().sortedBy { it.name }.flatMap { module ->
            module.actions.toSortedMap().values.filter { action ->
                action.implementedCapabilities.isNotEmpty() || action.operation != null &&
                    CanonicalIntentMeaningAuthority.canSuggest(module, action)
            }.map { action ->
                val systems = action.targetTypes.sorted().filter {
                    IntentSystemTypeAuthority.bindingType(it) in action.targetTypes
                }.associateWith { type ->
                    val system = module.systemTypes.getValue(IntentSystemTypeAuthority.bindingType(type))
                    system.input.filterValues { it.required }.keys.sorted()
                }
                val publicOutputs = action.output.filterValues { !it.sensitive && it.type != SchemaType.SECRET }
                val publicSystemFields = systems.keys.associateWith { type ->
                    module.systemTypes.getValue(IntentSystemTypeAuthority.bindingType(type)).input
                        .filterValues { !it.sensitive && it.type != SchemaType.SECRET }
                }
                val literalTypes = action.input.values.map { it.type } +
                    publicSystemFields.values.flatMap { fields -> fields.values.map { it.type } } + SchemaType.ANY
                ModuleBindingChoice(
                    uses = "${module.name}.${action.name}",
                    capabilities = action.operation?.let { listOf(it.name) } ?: action.implementedCapabilities.sorted(),
                    operations = action.operation?.let {
                        listOf(InstalledOperation(it.name, it.description,
                            action.input.filterValues { field -> field.required }.keys.sorted(),
                            action.input.filterValues { field -> !field.required }.keys.sorted()))
                    },
                    resourceEffects = action.effects.takeIf { it.resourceBindings.isNotEmpty() }?.let {
                        org.flowlang.effects.ModuleEffectCanonicalizer.canonicalize(it)
                    },
                    requiredSystemConfig = systems,
                    publicSystemInputs = publicSystemFields.mapValues { (_, fields) ->
                        fields.mapValues { it.value.type.wireName }.toSortedMap()
                    },
                    inputs = (if (action.operation != null) action.input
                              else action.input - CanonicalIntentMeaningAuthority.BINDING_METADATA_PARAMS)
                        .mapValues { it.value.type.wireName }.toSortedMap(),
                    outputs = publicOutputs.mapValues { it.value.type.wireName }.toSortedMap(),
                    requiredOutputs = publicOutputs.filterValues { it.required }.keys.sorted(),
                    requiredInputs = action.input.filterValues { it.required && it.defaultValue == null }.keys.sorted(),
                    sensitiveInputs = action.input.filterValues { it.sensitive || it.type == SchemaType.SECRET }.keys.sorted(),
                    literalKinds = literalTypes.distinct().associate { fieldType ->
                        fieldType.wireName to SchemaValueKind.entries.filter { kind ->
                            kind != SchemaValueKind.SECRET && kind != SchemaValueKind.DYNAMIC &&
                                SchemaTypeCompatibility.accepts(fieldType, kind)
                        }.map { it.wireName }
                    },
                    continuity = action.continuity,
                    additionalParams = action.additionalParams
                )
            }
        }
        output.section("FLOW MODULE BINDING CHOICES", bindings)
    }

    private fun runScenarios(args: CliArguments, output: CliOutputCollector) {
        if (args.has(CliFlagOption.MARKDOWN)) {
            output.text(ScenarioPackRegistry.markdown())
        } else {
            output.section("FLOW SCENARIO PACKS", ScenarioPackRegistry.jsonReady())
        }
    }

    private fun runScenario(args: CliArguments, output: CliOutputCollector) {
        val id = args.positionals.singleOrNull()
            ?: error("scenario requires a scenario pack id.")
        val pack = ScenarioPackRegistry.packs.firstOrNull { it.definition.id == id }
            ?: error("Unknown scenario pack '$id'. Run 'scenarios' to list available packs.")
        if (args.has(CliFlagOption.EXAMPLES)) {
            output.text("===== SCENARIO EXAMPLES: ${pack.definition.id} =====")
            pack.definition.exampleRequests.forEach { output.text("- $it") }
        } else {
            output.section("SCENARIO PACK: ${pack.definition.id}", pack.definition)
        }
    }

    private fun moduleRegistry(root: File) = ModuleRegistry.fromDirectory(File(root, "modules"))

}
