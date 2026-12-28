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
    private enum class Mutation { FIELD, PRODUCER, BRANCH, DIRECT_FIELD, REUSED_PAIR, DELAY }

    private class Trial(seed: Int) {
        private val random = Random(seed)
        private val suffix = random.nextInt(100000, 999999)
        private val module = "station$suffix"
        private val observe = "observe$suffix"
        private val direct = seed % 2 == 1
        private val dual = seed >= 2
        private val guardedReceiver = seed == 3
        private val attempt = seed == 2 || seed == 5
        private val retry = seed >= 4
        private val producerCapability = if (dual && !retry) StandardCapability.VALIDATE else StandardCapability.VERIFY
        private val receiver = if (retry) "compare$suffix" else "send$suffix"
        private val receiverCapability = if (retry) StandardCapability.VALIDATE else StandardCapability.NOTIFY
        private val readings = listOf("level$suffix", "limit$suffix").shuffled(random)
        private val valueType = listOf("number", "text", "boolean")[seed / 2]
        private val width = 2 + seed % 3
        private val decision = if (direct) 2 else 1
        private val outer = buildList {
            if (attempt) add(AttemptArm(1, "body", true))
            if (retry) add(RetryBody(1, "body", 3, "5s", "fixed"))
        }
        val mutations = buildList {
            addAll(listOf(Mutation.FIELD, Mutation.PRODUCER, Mutation.BRANCH))
            if (direct) add(Mutation.DIRECT_FIELD)
            if (dual) add(Mutation.REUSED_PAIR)
            if (retry) add(Mutation.DELAY)
        }

        // Some repeated calls have identical inputs. Only the occurrence can distinguish them.
        private val sites = (1..2 * width).map { "well-$suffix-$it" }.shuffled(random).let { names ->
            if (seed % 2 == 0) names else names.take(width) + List(width) { names.last() }
        }
        private val east = random.nextInt(width)
        private val west = width + random.nextInt(width)
        private val quotes = buildList {
            if (direct) add("Inspect base-$suffix. ")
            for ((i, site) in sites.withIndex()) {
                val start = when (i) { 0 -> "If open, "; width -> "Otherwise "; else -> "Then " }
                add("${start}inspect $site. ")
            }
            add(buildString {
                if (guardedReceiver) append("If ready, ")
                append(if (retry) "Compare" else "Send")
                append(" ${readings[0]} from inspection ${east + decision} or ${readings[1]} from inspection ${west + decision}")
                if (dual) append(", a copy of that value and the other field of the chosen inspection")
                if (direct) append(", with baseline ${readings[0]} and threshold ${readings[1]} of the base inspection")
                append(" for lab-$suffix.")
            })
            if (retry) this[0] = "Allow three attempts, five seconds apart. " + this[0]
            if (attempt) add(" On failure inspect backup-$suffix and propagate the failure.")
        }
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
                implements: [$producerCapability]
                targetTypes: [$module]
                input: {site: {type: text, required: true}}
                output: {${readings[0]}: {type: $valueType, required: true}, ${readings[1]}: {type: $valueType, required: true}}
                effects: {reads: [sample$suffix.state]}
                safety: {destructive: false}
              $receiver:
                kind: action
                implements: [$receiverCapability]
                targetTypes: [$module]
                input:
                  lab: {type: text, required: true}
                  reading: {type: $valueType, required: true}
                  baseline: {type: $valueType}
                  threshold: {type: $valueType}
                  duplicate: {type: $valueType}
                  control: {type: $valueType}
                output: {ok: {type: boolean}}
                effects: ${if (retry) "{reads: [sample$suffix.limit]}" else "{writes: [notification$suffix.record]}"}
                safety: {destructive: false}
        """.trimIndent()))

        fun writeReview(file: File) {
            fun pair(index: Int) = JoinedOutput(OutputPair(OccurrenceOutput(east + decision, readings[index]),
                OccurrenceOutput(west + decision, readings[1 - index])))
            val checks = mutableListOf<OperationOccurrence>()
            fun inspection(site: String, path: List<OperationRegion>) {
                checks += OperationOccurrence(checks.size + 1, producerCapability, module, observe,
                    mapOf("site" to site), regionPath = path)
            }
            if (direct) inspection("base-$suffix", outer)
            sites.forEachIndexed { i, site ->
                inspection(site, outer + ConditionArm(decision, if (i < width) "then" else "otherwise", "open"))
            }
            val sources = buildMap {
                put("reading", pair(0))
                if (dual) {
                    put("control", pair(1))
                    put("duplicate", pair(0))
                }
                if (direct) {
                    put("baseline", OccurrenceOutput(1, readings[0]))
                    put("threshold", OccurrenceOutput(1, readings[1]))
                }
            }
            val path = if (guardedReceiver) outer + ConditionArm(decision + 1, "then", "ready") else outer
            checks += OperationOccurrence(checks.size + 1, receiverCapability, module, receiver,
                inputs = mapOf("lab" to "lab-$suffix"), valueFrom = sources, regionPath = path)
            if (attempt) inspection("backup-$suffix", listOf(AttemptArm(1, "errorHandler", true)))
            val document = RequestRequirementsDocument(11, request, RequirementOrigin.REVIEWER_AUTHORED,
                RequirementConfirmation.CONFIRMED, "lab-review", checks.mapIndexed { i, check ->
                    RequestRequirement("operation-$i", quotes[i], check)
                })
            Json.mapper.writeValue(file, document)
        }

        fun proposal(rename: String = "node", mutation: Mutation? = null): ReviewedAiProposal {
            fun inspection(id: String, site: String, requires: List<String> = emptyList()) =
                IntentOperation(IntentStep(id, producerCapability, uses = "$module.$observe", requires = requires,
                    params = mapOf("system" to IntentString("river"), "site" to IntentString(site))))
            // Renaming is allowed to change the order of independent projections and merges.
            val fields = if (!dual) listOf(0) else if (rename == "node") listOf(0, 1) else listOf(1, 0)
            fun arm(start: Int, producer: Int, side: String): List<IntentStatement> {
                val calls = (start until start + width).map { i ->
                    inspection("$rename$i", sites[i], if (i == start) emptyList() else listOf("$rename${i - 1}"))
                }
                return calls + fields.map { i ->
                    val output = if (start != 0) 1 - i else if (mutation == Mutation.FIELD) 1 else i
                    IntentLocalValue("$rename$side$i", IntentRef(listOf("$rename$producer", readings[output])))
                }
            }
            val left = arm(0, east, "Left")
            val otherProducer = width + (west + 1) % width
            val right = arm(width, if (mutation == Mutation.PRODUCER) otherProducer else west, "Right")
            val swapped = mutation == Mutation.BRANCH
            val choose = IntentBranch("choose", IntentRef(listOf("open")),
                if (swapped) right else left, if (swapped) left else right)
            val merges = fields.map { i ->
                val refs = listOf("Left", "Right").map { IntentRef(listOf("$rename$it$i")) }
                IntentMerge("${rename}Chosen$i", if (swapped) refs.reversed() else refs)
            }
            val params = buildMap {
                put("system", IntentString("river"))
                put("lab", IntentString("lab-$suffix"))
                put("reading", IntentRef(listOf("${rename}Chosen0")))
                if (dual) {
                    put("control", IntentRef(listOf("${rename}Chosen1")))
                    val repeated = if (mutation == Mutation.REUSED_PAIR) 1 else 0
                    put("duplicate", IntentRef(listOf("${rename}Chosen$repeated")))
                }
                if (direct) {
                    val baseline = if (mutation == Mutation.DIRECT_FIELD) 1 else 0
                    put("baseline", IntentRef(listOf("${rename}Base", readings[baseline])))
                    put("threshold", IntentRef(listOf("${rename}Base", readings[1 - baseline])))
                }
            }
            val consumer = IntentOperation(IntentStep("report", receiverCapability, uses = "$module.$receiver", params = params))
            var body = buildList {
                if (direct) add(inspection("${rename}Base", "base-$suffix"))
                add(choose)
                addAll(merges)
                add(if (guardedReceiver) IntentBranch("check", IntentRef(listOf("ready")), listOf(consumer)) else consumer)
            }
            if (retry) body = listOf(IntentRetry("repeat", 3, if (mutation == Mutation.DELAY) 6 else 5, body))
            if (attempt) body = listOf(IntentAttempt("protect", body, listOf(inspection("fallback", "backup-$suffix")),
                IntentFailureDisposition.PROPAGATE))
            val intent = IntentDocument(intentVersion = "3.1", name = "sampling",
                inputs = (if (guardedReceiver) listOf("open", "ready") else listOf("open")).map {
                    IntentInput(it, "boolean", required = true)
                },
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

    @Test fun changingTheAdapterCannotChangeWhichWaterSampleIsConsumed() {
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
        val mutants = trial.mutations.associateWith { compile(trial.proposal(mutation = it)) }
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
                val code = when (mutation) {
                    Mutation.DIRECT_FIELD -> "FIDELITY_OPERATION_PRODUCER"
                    Mutation.DELAY -> "FIDELITY_OPERATION_REGION"
                    Mutation.BRANCH -> null
                    else -> "FIDELITY_OPERATION_JOIN"
                }
                if (code != null) assertTrue(verdict.requirements.any { it.code == code }, verdict.toString())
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
