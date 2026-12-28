// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.random.Random
import kotlin.test.*
import org.flowlang.ai.normalization.*
import org.flowlang.capabilities.TargetCapability
import org.flowlang.cli.Json
import org.flowlang.compiler.CompilationResult
import org.flowlang.distribution.reference.ContractResourceResolver
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.ai.*
import org.flowlang.generators.manifest.*
import org.flowlang.intent.*
import org.flowlang.materialization.TargetDiagnosticMaterializationRequest
import org.flowlang.materialization.TargetSelectionAuthority
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

/** The reviewer names occurrences and fields. Candidate identifiers belong only to the proposal. */
class GeneratedOperationProjectionTests {
    private enum class Mutation { FIELD, PRODUCER, BRANCH }

    private class Trial(seed: Int) {
        private val random = Random(seed)
        private val suffix = random.nextInt(100000, 999999)
        private val module = "station$suffix"
        private val observe = "observe$suffix"
        private val send = "send$suffix"
        private val readings = listOf("level$suffix", "limit$suffix").shuffled(random)
        private val valueType = listOf("number", "text", "boolean")[seed / 2]
        private val width = 2 + seed % 3
        // Some repeated calls have identical inputs. Only the occurrence can distinguish them.
        private val sites = (1..2 * width).map { "well-$suffix-$it" }.shuffled(random).let { names ->
            if (seed % 2 == 0) names else names.take(width) + List(width) { names.last() }
        }
        private val east = random.nextInt(width)
        private val west = width + random.nextInt(width)
        private val quotes = sites.mapIndexed { i, site ->
            val start = when (i) { 0 -> "If open, "; width -> "Otherwise "; else -> "Then " }
            "${start}inspect $site. "
        } + "Send ${readings[0]} from inspection ${east + 1} or ${readings[1]} from inspection ${west + 1} to lab-$suffix."
        val target = "route-$suffix"
        val request = AiIntentRequest(quotes.joinToString(""), AiIntentContext(target = target))
        val modules = ModuleRegistry.fromDescriptors(listOf("""
            kind: FlowModule
            name: $module
            version: "1.0"
            description: Water sampling
            systemTypes:
              $module: {input: {}}
            actions:
              $observe:
                kind: action
                implements: [VERIFY]
                targetTypes: [$module]
                input: {site: {type: text, required: true}}
                output: {${readings[0]}: {type: $valueType, required: true}, ${readings[1]}: {type: $valueType, required: true}}
                effects: {reads: [sample.state]}
                safety: {destructive: false}
              $send:
                kind: action
                implements: [NOTIFY]
                targetTypes: [$module]
                input: {lab: {type: text, required: true}, reading: {type: $valueType, required: true}}
                output: {ok: {type: boolean}}
                effects: {writes: [notification.record]}
                safety: {destructive: false}
        """.trimIndent()))

        fun writeReview(file: File) {
            val checks = sites.mapIndexed { i, site ->
                OperationOccurrence(i + 1, StandardCapability.VERIFY, module, observe, mapOf("site" to site),
                    regionPath = listOf(ConditionArm(1, if (i < width) "then" else "otherwise", "open")))
            } + OperationOccurrence(sites.size + 1, StandardCapability.NOTIFY, module, send,
                inputs = mapOf("lab" to "lab-$suffix"), valueFrom = mapOf("reading" to JoinedOutput(
                    OutputPair(OccurrenceOutput(east + 1, readings[0]), OccurrenceOutput(west + 1, readings[1])))))
            val document = RequestRequirementsDocument(11, request, RequirementOrigin.REVIEWER_AUTHORED,
                RequirementConfirmation.CONFIRMED, "lab-review", checks.mapIndexed { i, check ->
                    RequestRequirement("operation-$i", quotes[i], check)
                })
            Json.mapper.writeValue(file, document)
        }

        fun proposal(rename: String = "node", mutation: Mutation? = null): ReviewedAiProposal {
            fun arm(start: Int, producer: Int, output: String, alias: String): List<IntentStatement> {
                val calls = (start until start + width).map { i ->
                    IntentOperation(IntentStep("$rename$i", StandardCapability.VERIFY, uses = "$module.$observe",
                        requires = if (i == start) emptyList() else listOf("$rename${i - 1}"),
                        params = mapOf("system" to IntentString("river"), "site" to IntentString(sites[i]))))
                }
                return calls + IntentLocalValue(alias, IntentRef(listOf("$rename$producer", output)))
            }
            val left = arm(0, east, readings[if (mutation == Mutation.FIELD) 1 else 0], "left")
            val otherProducer = width + (west + 1) % width
            val right = arm(width, if (mutation == Mutation.PRODUCER) otherProducer else west, readings[1], "right")
            val branch = IntentBranch("choose", IntentRef(listOf("open")), left, right)
            val merge = IntentMerge("chosen", listOf("left", "right").map { IntentRef(listOf(it)) })
            val consumer = IntentOperation(IntentStep("report", StandardCapability.NOTIFY, uses = "$module.$send",
                params = mapOf("system" to IntentString("river"), "lab" to IntentString("lab-$suffix"),
                    "reading" to IntentRef(listOf("chosen")))))
            val body = if (mutation == Mutation.BRANCH) listOf(branch.copy(then = right, otherwise = left),
                merge.copy(sources = merge.sources.reversed()), consumer) else listOf(branch, merge, consumer)
            val intent = IntentDocument(intentVersion = "3.1", name = "sampling",
                inputs = listOf(IntentInput("open", "boolean", required = true)),
                systems = listOf(IntentSystem("river", module)),
                workflows = listOf(IntentWorkflow("observe", IntentWorkflowKind.CUSTOM, body = body)))
            val report = NormalizationReport(mode = NormalizationMode.DRAFT,
                classification = IntentClassification("sample", 0.0), confidence = ConfidenceScore(0.0, 0.0, 0.0, 0.0, 0.0))
            return ReviewedAiProposal("test-author", request, AiIntentResponse(intent, report), "sampling-$suffix")
        }
    }

    private fun provider(id: String) = TargetProjectionProvider(
        object : ReconciledTargetManifestGenerator() {
            override val target = id
            override fun buildManifest(authorization: TargetProjectionAuthorization): TargetManifest {
                assertEquals(TargetProjectionAuthorizationPurpose.DIAGNOSTIC_EVIDENCE, authorization.purpose)
                return TargetManifest(target = target, flowName = authorization.plan.flowName,
                    compatibility = authorization.compatibility, metadata = mapOf("graph" to authorization.graphDigest))
            }
        },
        object : TargetManifestRenderer {
            override val target = id
            override val artifactFileName = "$id.samples"
            override fun render(manifest: TargetManifest): String = error("No native support was supplied")
        }
    )

    @Test fun changingTheAdapterCannotChangeWhichWaterSampleIsReported() {
        val root = createTempDirectory("sampling-").toFile()
        try {
            ContractResourceResolver().open().use { resources ->
                val policy = StandardEnvironmentSafetyPolicyNotes.policy(resources.root)
                for (seed in 0..5) checkTrial(Trial(seed), File(root, "requirements-$seed.json"), policy)
            }
        } finally { root.deleteRecursively() }
    }

    private fun checkTrial(trial: Trial, file: File, policy: EnvironmentSafetyPolicy) {
        trial.writeReview(file)
        val frontend = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(trial.modules, policy))
        fun compile(proposal: ReviewedAiProposal) = frontend.compile(proposal).let {
            assertIs<CompilationResult.Accepted>(it, file.name).unit
        }
        val original = compile(trial.proposal())
        val renamed = compile(trial.proposal(rename = "reading"))
        val mutants = Mutation.entries.associateWith { compile(trial.proposal(mutation = it)) }
        val active = provider(trial.target)
        val other = provider("other-${trial.target}")
        val targets = listOf(active, other).associate { it.target to TargetCapability(it.target, "Observation route") }
        val selected = TargetSelectionAuthority.fromIntentDeclaration(requireNotNull(trial.request.context.target),
            "request.context.target", targets)
        val diagnostic = TargetDiagnosticMaterializationRequest.fromCompilation(original, selected)
        val deliverable = AiIntentRequest(
            "Write a ${active.artifactFileName} to fetch branch Lab from https://example.org/Water.git."
        )
        for (providers in listOf(listOf(active, other), listOf(other, active), listOf(other))) {
            val registry = TargetProjectionRegistry.of(providers)
            val catalog = sourceTargetCatalog(targets.keys, registry)
            val source = SourceGoalContract.inspect(deliverable, catalog)
            if (active in providers) assertEquals(trial.target, source.contract?.target) else assertTrue(source.partial)
            val review = RequestRequirementsReader.read(file, catalog)
            for (unit in listOf(original, renamed)) {
                val verdict = RequestFidelityEvaluator.evaluate(review, unit)
                assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, verdict.state, "${file.name}: ${verdict.requirements}")
            }
            for ((mutation, unit) in mutants) {
                assertNotEquals(original.graphDigest, unit.graphDigest, "${file.name}: $mutation")
                val verdict = RequestFidelityEvaluator.evaluate(review, unit)
                assertEquals(RequestFidelityState.VIOLATED, verdict.state, "${file.name}: $mutation")
                if (mutation != Mutation.BRANCH) {
                    assertTrue(verdict.requirements.any { it.code == "FIDELITY_OPERATION_JOIN" }, verdict.toString())
                }
            }
            val pipeline = TargetManifestGenerationPipeline(targets, registry, modules = trial.modules)
            if (active in providers) {
                val manifest = pipeline.generateDiagnosticEvidence(diagnostic)
                assertEquals(trial.target, manifest.target)
                assertEquals(original.graphDigest.value, manifest.metadata["graph"])
                assertFalse(manifest.compatibility.executable)
                assertFailsWith<TargetRenderBlockedException> { active.render(manifest) }
            } else {
                val missing = assertFailsWith<IllegalStateException> { pipeline.generateDiagnosticEvidence(diagnostic) }
                assertContains(missing.message.orEmpty(), "No target projection provider is registered for '${trial.target}'")
            }
            original.authorization.requireIntegrity()
        }
    }
}
