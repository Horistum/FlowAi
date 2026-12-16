// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.core.JsonParser
import com.fasterxml.jackson.databind.DeserializationFeature
import com.fasterxml.jackson.module.kotlin.jacksonObjectMapper
import java.io.File
import java.nio.file.Files
import java.nio.file.attribute.PosixFilePermissions
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.Signature
import java.util.Base64
import java.util.UUID
import java.util.concurrent.TimeUnit
import org.flowlang.adapters.certification.*
import org.flowlang.adapters.yaml.TargetRegistryYamlLoader
import org.flowlang.compiler.requireAccepted
import org.flowlang.distribution.reference.ReferenceAdapterEvidence
import org.flowlang.distribution.reference.ReferenceTargetProjections
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.generators.manifest.TargetStructuralProjectionKind
import org.flowlang.materialization.TargetMaterializationRequest
import org.flowlang.materialization.TargetSelectionAuthority
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

/** External conformance runner only. No product entry point or runtime dependency invokes this program. */
internal object JenkinsCheckoutRuntimeCertification {
    const val FIXTURE = "flow-adapter-jenkins/src/runtimeTest"
    private val mapper = jacksonObjectMapper().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
        .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
    private val plugins = linkedMapOf("git" to "5.10.1", "pipeline-model-definition" to "2.2293.v6e7193cec599", "timestamper" to "1.30")
    private const val MISSING_REVISION = "Couldn't find any revision to build. Verify the repository and branch configuration for this job."

    internal enum class Scenario(val id: String, val source: String, val matrix: String?, val runIds: List<String>, val version: String) {
        CHECKOUT("jenkins-checkout-runtime", "checkout.intent.yaml", "behavior-matrix.json", listOf("baseline", "omitted-checkout", "substituted-branch"), "AR-06D"),
        FAILURE("jenkins-failure-runtime", "failure.intent.yaml", "failure-matrix.json", listOf("baseline", "omitted-failure", "suppressed-failure"), "AR-06E"),
        CONDITION_TRUE("jenkins-condition-true-runtime", "condition-true.flow", "condition-matrix.json", listOf("baseline", "flattened-conditions", "inverted-conditions"), "AR-06G"),
        CONDITION_FALSE("jenkins-condition-false-runtime", "condition-false.flow", "condition-matrix.json", listOf("baseline", "flattened-conditions", "inverted-conditions"), "AR-06G"),
        ERROR_FAILURE("jenkins-error-failure-runtime", "error-failure.flow", "error-matrix.json", listOf("baseline", "omitted-handler", "suppressed-propagation"), "AR-06H"),
        ERROR_SUCCESS("jenkins-error-success-runtime", "error-success.flow", "error-matrix.json", listOf("baseline", "unconditional-handler", "omitted-body"), "AR-06H"),
        RECOVERY_FAILURE("jenkins-recovery-failure-runtime", "recovery-failure.flow", "recovery-matrix.json", listOf("baseline", "omitted-handler", "rethrown-failure", "omitted-continuation"), "AR-06I"),
        RECOVERY_SUCCESS("jenkins-recovery-success-runtime", "recovery-success.flow", "recovery-matrix.json", listOf("baseline", "unconditional-handler", "omitted-continuation"), "AR-06I"),
        APPROVAL_APPROVE("jenkins-approval-approve-runtime", "approval.flow", "approval-matrix.json", listOf("baseline", "omitted-approval", "late-approval"), "AR-06J"),
        APPROVAL_REJECT("jenkins-approval-reject-runtime", "approval.flow", "approval-matrix.json", listOf("baseline", "omitted-approval", "late-approval", "suppressed-rejection"), "AR-06J"),
        RETRY_FAILURE("jenkins-retry-failure-runtime", "retry-failure.flow", "retry-matrix.json", listOf("baseline", "flattened-retry", "excess-attempts"), "AR-06P"),
        RETRY_SUCCESS("jenkins-retry-success-runtime", "retry-success.flow", "retry-matrix.json", listOf("baseline", "omitted-body", "repeated-success"), "AR-06P"),
        LOOP_ORDER("jenkins-loop-order-runtime", "loop-order.flow", "loop-matrix.json", listOf("baseline", "reversed-items", "deduplicated-items"), "AR-06Q"),
        LOOP_EMPTY("jenkins-loop-empty-runtime", "loop-empty.flow", "loop-matrix.json", listOf("baseline", "forced-iteration", "omitted-successor"), "AR-06Q"),
        LOOP_FAILURE("jenkins-loop-failure-runtime", "loop-failure.flow", "loop-matrix.json", listOf("baseline", "omitted-failure", "suppressed-failure"), "AR-06Q"),
        MATCH_SELECTED("jenkins-match-selected-runtime", "match-selected.flow", "match-matrix.json", listOf("baseline", "flattened-cases", "omitted-selected"), "AR-06S"),
        MATCH_DEFAULT("jenkins-match-default-runtime", "match-default.flow", "match-matrix.json", listOf("baseline", "substituted-default", "omitted-default"), "AR-06S"),
        MATCH_EMPTY("jenkins-match-empty-runtime", "match-empty.flow", "match-matrix.json", listOf("baseline", "empty-fallthrough", "omitted-successor"), "AR-06S"),
        MATCH_FAILURE("jenkins-match-failure-runtime", "match-failure.flow", "match-matrix.json", listOf("baseline", "omitted-failure", "suppressed-failure"), "AR-06S"),
        PARALLEL_APPROVE("jenkins-parallel-approve-runtime", "parallel.flow", "parallel-matrix.json", listOf("baseline", "serialized-branches", "omitted-parallel", "early-successor"), "AR-06U"),
        PARALLEL_REJECT("jenkins-parallel-reject-runtime", "parallel.flow", "parallel-matrix.json", listOf("baseline", "suppressed-rejection", "early-successor"), "AR-06U"),
        PARALLEL_FAIL_FAST_APPROVE("jenkins-parallel-fail-fast-approve-runtime", "parallel-cancellation.flow", "parallel-cancellation-matrix.json", listOf("baseline", "early-successor"), "AR-06V"),
        PARALLEL_CANCEL("jenkins-parallel-cancel-runtime", "parallel-cancellation.flow", "parallel-cancellation-matrix.json", listOf("baseline", "disabled-cancellation", "suppressed-rejection", "early-successor"), "AR-06V"),
        PARALLEL_WORKSPACES_APPROVE("jenkins-parallel-workspaces-approve-runtime", "parallel-workspaces.flow", "parallel-workspaces-matrix.json", listOf("baseline", "aliased-workspaces", "swapped-workspaces", "omitted-left-checkout", "early-branch-work", "early-successor"), "AR-06W"),
        PARALLEL_WORKSPACES_REJECT("jenkins-parallel-workspaces-reject-runtime", "parallel-workspaces.flow", "parallel-workspaces-matrix.json", listOf("baseline", "suppressed-rejection", "early-branch-work", "early-successor"), "AR-06W"),
        PARALLEL_WORKSPACES_FAIL_FAST_APPROVE("jenkins-parallel-workspaces-fail-fast-approve-runtime", "parallel-workspace-cancellation.flow", "parallel-workspace-cancellation-matrix.json", listOf("baseline", "aliased-workspaces", "swapped-workspaces", "omitted-left-checkout", "early-branch-work", "early-successor"), "AR-06X"),
        PARALLEL_WORKSPACES_CANCEL("jenkins-parallel-workspaces-cancel-runtime", "parallel-workspace-cancellation.flow", "parallel-workspace-cancellation-matrix.json", listOf("baseline", "disabled-cancellation", "suppressed-rejection", "early-branch-work", "early-successor"), "AR-06X"),
        PARALLEL_WORKSPACES_FAILURE("jenkins-parallel-workspaces-failure-runtime", "parallel-workspace-failure.flow", "parallel-workspace-cancellation-matrix.json", listOf("baseline", "disabled-cancellation", "omitted-failure", "suppressed-failure", "early-successor"), "AR-06X"),
        SHARED_CHECKOUT("jenkins-shared-checkout-runtime", "shared-checkout.intent.yaml", null, SharedCheckoutFixture.runIds, "AR-06O"),
        SHARED_CONDITION_TRUE("jenkins-shared-condition-true-runtime", "shared-condition-true.flow", null, SharedConditionFixture.runIds(true), "AR-06Z"),
        SHARED_CONDITION_FALSE("jenkins-shared-condition-false-runtime", "shared-condition-false.flow", null, SharedConditionFixture.runIds(false), "AR-06Z"),
        SECRET_CONDITION("jenkins-secret-condition-runtime", "secret-condition.flow", "secret-condition-matrix.json", listOf("baseline", "omitted-binding", "substituted-binding"), "AR-06AB"),
        RESULT_TRUE("jenkins-checkout-result-true-runtime", "checkout-result-true.flow", "checkout-result-matrix.json", listOf("baseline", "omitted-binding", "substituted-binding"), "AR-06AE"),
        RESULT_FALSE("jenkins-checkout-result-false-runtime", "checkout-result-false.flow", "checkout-result-matrix.json", listOf("baseline", "substituted-binding", "bypassed-guard"), "AR-06AE"),
        RESULT_FAILURE("jenkins-checkout-result-failure-runtime", "checkout-result-failure.flow", "checkout-result-matrix.json", listOf("baseline", "omitted-failure", "suppressed-failure"), "AR-06AE"),
        RESULT_COMPOSITION("jenkins-checkout-result-composition-runtime", "checkout-result-composition.flow", "checkout-result-composition-matrix.json",
            listOf("baseline", "omitted-first-binding", "substituted-second-binding", "omitted-inner-binding"), "AR-06AE-C1");

        val sharedCondition: Boolean get() = this == SHARED_CONDITION_TRUE || this == SHARED_CONDITION_FALSE
        val conditionValue: Boolean get() { require(sharedCondition); return this == SHARED_CONDITION_TRUE }
        val publicCheckout: Boolean get() = this == SHARED_CHECKOUT || sharedCondition

        val parallel: Boolean get() = this == PARALLEL_APPROVE || this == PARALLEL_REJECT || parallelFailFast || parallelWorkspaces
        val parallelWorkspaces: Boolean get() = this == PARALLEL_WORKSPACES_APPROVE || this == PARALLEL_WORKSPACES_REJECT || workspaceFailFast
        val workspaceFailFast: Boolean get() = this == PARALLEL_WORKSPACES_FAIL_FAST_APPROVE || this == PARALLEL_WORKSPACES_CANCEL || workspaceFailure
        val workspaceFailure: Boolean get() = this == PARALLEL_WORKSPACES_FAILURE
        val parallelFailFast: Boolean get() = this == PARALLEL_FAIL_FAST_APPROVE || this == PARALLEL_CANCEL
        val approval: Boolean get() = this == APPROVAL_APPROVE || this == APPROVAL_REJECT
        val checkoutResult: Boolean get() = this == RESULT_TRUE || this == RESULT_FALSE || this == RESULT_FAILURE || this == RESULT_COMPOSITION
        val secretCondition: Boolean get() = this == SECRET_CONDITION
        val conditional: Boolean get() = checkoutResult || secretCondition || this == CONDITION_TRUE || this == CONDITION_FALSE || sharedCondition
        val errorBoundary: Boolean get() = this == ERROR_FAILURE || this == ERROR_SUCCESS
        val localRecovery: Boolean get() = this == RECOVERY_FAILURE || this == RECOVERY_SUCCESS
        val retry: Boolean get() = this == RETRY_FAILURE || this == RETRY_SUCCESS
        val loop: Boolean get() = this == LOOP_ORDER || this == LOOP_EMPTY || this == LOOP_FAILURE
        val match: Boolean get() = this in setOf(MATCH_SELECTED, MATCH_DEFAULT, MATCH_EMPTY, MATCH_FAILURE)
        val terminalEvidence: Boolean get() = checkoutResult || errorBoundary || localRecovery || retry || loop || match || workspaceFailure
        val flowSource: Boolean get() = source.endsWith(".flow")
        val recordsNativeSteps: Boolean get() = this != CHECKOUT
        val claim: String get() = if (parallel || conditional || errorBoundary || localRecovery || retry || loop || match) "bounded-structural-occurrence" else "native-leaf-only"
    }

    internal data class Prepared(
        val bound: BoundCertificationScenario,
        val bundle: AdapterCertificationBundle,
        val artifacts: Map<String, ByteArray>,
        val evidence: MutableMap<String, ByteArray>,
        val runtime: List<CertificationRuntimePrerequisite>,
        val scenario: Scenario
    )

    fun prepare(root: File, imageId: String, scenario: Scenario = Scenario.CHECKOUT): Prepared {
        require(Regex("sha256:[0-9a-f]{64}").matches(imageId))
        val sourceFile = File(root, if (scenario.sharedCondition) SharedConditionFixture.source(scenario.conditionValue) else if (scenario == Scenario.SHARED_CHECKOUT) SharedCheckoutFixture.SOURCE else "$FIXTURE/${scenario.source}")
        val source = sourceFile.readBytes()
        val modules = ModuleRegistry.fromDirectory(File(root, "modules"))
        val targets = TargetRegistryYamlLoader.loadDirectory(File(root, "targets"))
        val compiler = FrontendCompilerComposition.compiler(modules, StandardEnvironmentSafetyPolicyNotes.policy(root))
        val compilation = (if (scenario.flowSource) FlowSourceFrontend(compiler).compile(sourceFile)
            else IntentYamlFrontend(compiler).compileText(source.toString(Charsets.UTF_8), sourceFile.name)).requireAccepted()
        val selection = TargetSelectionAuthority.requireSelected(TargetSelectionAuthority.fromCliOption("jenkins", targets), "runtime certification")
        val projections = ReferenceTargetProjections.fromContracts(root)
        val provider = projections.requireProvider("jenkins").nativeProjectionCatalog
        val bound = BoundCertificationScenario.capture(scenario.id, source, TargetMaterializationRequest.fromCompilation(compilation, selection),
            ReferenceTargetProjections.pipeline(targets, rootDir = root, projections = projections, modules = modules),
            ReferenceAdapterEvidence.rendering(rootDir = root, projections = projections), provider)
        val original = requireNotNull(bound.resolve(bound.artifact))
        val text = original.toString(Charsets.UTF_8)
        val runIds = scenario.runIds
        val artifacts = if (scenario.checkoutResult) JenkinsCheckoutResultCertification.artifacts(text, original, scenario) else if (scenario.secretCondition) JenkinsSecretConditionCertification.artifacts(text, original) else if (scenario.parallelWorkspaces) JenkinsParallelWorkspaceCertification.artifacts(text, original,
            scenario == Scenario.PARALLEL_WORKSPACES_REJECT || scenario == Scenario.PARALLEL_WORKSPACES_CANCEL, scenario.workspaceFailFast, scenario.workspaceFailure) else if (scenario.parallel) parallelArtifacts(text, original, scenario) else if (scenario.match) matchArtifacts(text, original, scenario) else if (scenario.loop) loopArtifacts(text, original, scenario) else if (scenario.sharedCondition) sharedConditionArtifacts(text, original, scenario.conditionValue) else if (scenario == Scenario.SHARED_CHECKOUT) sharedCheckoutArtifacts(text, original) else if (scenario.retry) retryArtifacts(text, original, scenario) else if (scenario.approval) approvalArtifacts(text, original, scenario) else if (scenario.localRecovery) localRecoveryArtifacts(text, original, scenario) else {
            val branch = if (scenario == Scenario.FAILURE) "missing-revision" else "selected"
            val checkout = text.lineSequence().single { it.trimStart().startsWith("git branch: '$branch'") }
            require(checkout.trim() == "git branch: '$branch', url: 'git://127.0.0.1:9418/repository.git'")
            val indent = checkout.takeWhile(Char::isWhitespace)
            if (scenario == Scenario.FAILURE) {
                require(text.lineSequence().count { it.trimStart().startsWith("git branch:") } == 2)
                require(text.indexOf(checkout) < text.indexOf("git branch: 'selected'"))
            }
            if (scenario.errorBoundary) errorBoundaryArtifacts(text, original, scenario)
                else if (scenario.conditional) conditionArtifacts(text, original) else linkedMapOf("baseline" to original,
                runIds[1] to replaceOnce(text, checkout, indent + "echo 'Checkout intentionally omitted by certification mutant'").toByteArray(),
                runIds[2] to replaceOnce(text, checkout, if (scenario == Scenario.CHECKOUT) checkout.replace("branch: 'selected'", "branch: 'alternate'")
                    else "${indent}catchError(buildResult: 'SUCCESS', stageResult: 'SUCCESS') {\n$indent    ${checkout.trim()}\n$indent}").toByteArray())
        }
        val matrix = if (scenario.publicCheckout) {
            val rows = runIds.map { id -> (mapper.readTree(if (scenario.sharedCondition) SharedConditionFixture.expected(scenario.conditionValue, id) else SharedCheckoutFixture.expected(id)) as com.fasterxml.jackson.databind.node.ObjectNode)
                .put("id", id).put("result", "SUCCESS") }
            mapper.valueToTree<JsonNode>(mapOf("version" to 1, "scenario" to scenario.id, "target" to "jenkins", "claim" to scenario.claim,
                "construct" to (if (scenario.sharedCondition) "condition" else "git.checkout"), "positive" to rows.first(), "mutants" to rows.drop(1), "limitations" to if (scenario.sharedCondition) SharedConditionFixture.limitations else listOf(
                    "One immutable public Git checkout and revision/file observations; no control-flow, credentials, shallow history or workspace-transfer claim.",
                    "This disposable Jenkins controller uses public network egress for the exact authored repository; no host ports or credentials are supplied.",
                    "The full generated Jenkinsfile executes, while the GitHub Actions peer executes only a checked native leaf; comparison is bounded to checkout observables.",
                    "No general public support or portable-execution promotion. The runtime host remains trusted.")))
        } else mapper.readTree(File(root, "$FIXTURE/${requireNotNull(scenario.matrix)}"))
        require(matrix["version"].asInt() == 1 && matrix["target"].asText() == "jenkins")
        val construct = when { scenario.checkoutResult -> "checkout-result"; scenario.secretCondition -> "secrets"; scenario.parallel -> "parallel"; scenario.match -> "match"; scenario.loop -> "loop"; scenario.retry -> "retry"; scenario.approval -> "approval.manual"; scenario.localRecovery -> "local-recovery"; scenario.errorBoundary -> "error-boundary"; scenario.conditional -> "condition"; else -> "git.checkout" }
        require(matrix["claim"].asText() == scenario.claim && matrix["construct"].asText() == construct)
        val scenarioMatrix = if (!scenario.sharedCondition && (scenario.parallel || scenario.conditional || scenario.terminalEvidence || scenario.approval)) matrix["scenarios"].single { it["scenario"].asText() == scenario.id } else matrix
        require(scenarioMatrix["scenario"].asText() == scenario.id)
        val rows = listOf(scenarioMatrix["positive"]) + scenarioMatrix["mutants"].toList()
        require(rows.map { it["id"].asText() } == runIds)
        val evidence = linkedMapOf<String, ByteArray>()
        fun ref(id: String, bytes: ByteArray): CertificationEvidenceReference {
            evidence[id] = bytes.copyOf(); return CertificationEvidenceReference(id, sha256(bytes), bytes.size)
        }
        val expected = rows.associate { row ->
            val expectedResult = if ((scenario == Scenario.PARALLEL_REJECT || scenario == Scenario.PARALLEL_CANCEL || scenario == Scenario.PARALLEL_WORKSPACES_REJECT || scenario == Scenario.PARALLEL_WORKSPACES_CANCEL) && row["id"].asText() != "suppressed-rejection") "ABORTED" else if (scenario == Scenario.APPROVAL_REJECT && row["id"].asText() in listOf("baseline", "late-approval")) "ABORTED" else if (scenario.workspaceFailure && row["id"].asText() !in listOf("omitted-failure", "suppressed-failure") || scenario == Scenario.FAILURE && row["id"].asText() == "baseline" ||
                scenario == Scenario.ERROR_FAILURE && row["id"].asText() != "suppressed-propagation" ||
                scenario == Scenario.RECOVERY_FAILURE && row["id"].asText() == "rethrown-failure" || scenario == Scenario.RETRY_FAILURE ||
                scenario == Scenario.LOOP_FAILURE && row["id"].asText() == "baseline" ||
                scenario == Scenario.LOOP_EMPTY && row["id"].asText() == "forced-iteration" ||
                scenario == Scenario.MATCH_FAILURE && row["id"].asText() == "baseline" ||
                scenario == Scenario.RESULT_FAILURE && row["id"].asText() == "baseline") "FAILURE" else "SUCCESS"
            require(row["result"].asText() == expectedResult)
            row["id"].asText() to ref("expected:${row["id"].asText()}", observationBytes(row, scenario))
        }
        val runtimePlugins = plugins +
            (if (scenario.checkoutResult || scenario.retry || scenario.loop || scenario.match) mapOf("workflow-basic-steps" to "1079.vce64b_a_929c5a_") else emptyMap()) +
            (if (scenario.approval || scenario.parallel) mapOf("pipeline-input-step" to "534.v352f0a_e98918") else emptyMap()) +
            (if (scenario.parallel) mapOf("workflow-cps" to "4183.v94b_6fd39da_c1") else emptyMap()) +
            (if (scenario.parallelWorkspaces) mapOf("workflow-durable-task-step" to "1458.va_2e10a_a_b_7c4d") else emptyMap())
        val credentialPlugins = if (scenario.secretCondition) JenkinsSecretConditionCertification.plugins else emptyMap()
        val runtime = listOf(CertificationRuntimePrerequisite("jenkins", "2.580.1"),
            CertificationRuntimePrerequisite("container-image", imageId)) + (runtimePlugins + credentialPlugins).map { (id, version) -> CertificationRuntimePrerequisite("plugin:$id", version) } + if (scenario.publicCheckout) listOf(CertificationRuntimePrerequisite("network", "public-git-egress"),
                CertificationRuntimePrerequisite("repository", SharedCheckoutFixture.REPOSITORY)) else emptyList()
        val specification = bound.scenario(expected.getValue("baseline"), runtime, runIds.drop(1).map { id ->
            CertificationNegativeMutant(id, ref("artifact:$id", artifacts.getValue(id)), expected.getValue(id))
        })
        val implementation = File(root, "gradle/adapter-jenkins-sources.txt").readLines().filter(String::isNotBlank)
            .joinToString("\n") { path -> "$path:${sha256(File(root, "src/main/kotlin/$path").readBytes())}" }.toByteArray()
        val adapterId = when { scenario.checkoutResult -> "jenkins-checkout-result"; scenario.secretCondition -> "jenkins-secret-condition"; scenario.parallelWorkspaces -> "jenkins-parallel-workspaces"; scenario.parallel -> "jenkins-parallel-approval"; scenario.match -> "jenkins-literal-match"; scenario.loop -> "jenkins-literal-loop"; scenario.retry -> "jenkins-bounded-retry"; scenario == Scenario.SHARED_CHECKOUT -> "jenkins-immutable-checkout"; scenario.approval -> "jenkins-manual-approval"; scenario.localRecovery -> "jenkins-local-recovery"; scenario.errorBoundary -> "jenkins-workflow-error-boundary"; scenario.conditional -> "jenkins-conditional-checkout"; else -> "jenkins-native-checkout" }
        val adapter = CertificationAdapterIdentity("jenkins", adapterId, scenario.version, sha256(implementation))
        val subjects = bound.subjects + TargetStructuralProjectionKind.entries.map { CertificationSubject.Structural(it) } +
            (provider.definitions.map { CertificationSubject.Leaf(it.kind, it.reference) } +
                provider.approvalDefinitions.map { CertificationSubject.Leaf(it.kind, it.reference) })
        val limitations = matrix["limitations"].map { it.asText() }
        require(limitations.isNotEmpty() && limitations.none(String::isBlank))
        val bundle = AdapterCertificationBundle(adapter, subjects.map { subject -> CertificationCoverage(subject,
            if (subject in bound.subjects) listOf(bound.id) else emptyList(),
            if (scenario == Scenario.RESULT_COMPOSITION) "Scoped checkout.ok bindings with input, sequential and nested producers, repeated consumers and boolean composition; no generic value/state continuity claim."
            else if (scenario.checkoutResult) "One successful checkout.ok boolean consumed by a same-job equality condition only; no generic value/state continuity claim."
            else if (scenario.secretCondition) "Two string credential identities in one condition only; no general secret handling or security claim."
            else if (scenario.parallelWorkspaces) "Two approval-then-checkout branches with distinct directories and the authored failFast policy; no running-checkout interruption, output export, security isolation or fresh-workspace claim."
            else if (scenario.parallel) "One pair of concurrent manual inputs, native join and the authored failure policy; automated decisions only, no branch workspace or output isolation."
            else if (scenario.match) "Disjoint literal match cases with native checkout bodies and empty error branches only; see bounded runtime limitations."
            else if (scenario.loop) "Sequential string-literal-list loop with native checkout and condition children only; see bounded runtime limitations."
            else if (scenario.retry) "Fixed zero-delay retry occurrence with native checkout children only; see bounded runtime limitations."
            else if (scenario.approval) "Manual input occurrence before one protected native checkout; automated decisions, no human authorization claim."
            else if (scenario.localRecovery) "Local recovery occurrence and continuation with native checkout children only; see bounded runtime limitations."
            else if (scenario.errorBoundary) "Workflow error-handler occurrence with native checkout children only; see bounded runtime limitations."
            else if (scenario.sharedCondition) "One literal Boolean guard with one native checkout only; see bounded runtime limitations."
            else if (scenario.conditional) "Boolean equality guards with native checkout children only; see bounded runtime limitations."
            else "Native checkout occurrences only; see bounded runtime limitations.") },
            listOf(specification), limitations)
        return Prepared(bound, bundle, artifacts, evidence, runtime, scenario)
    }

    fun observations(prepared: Prepared, raw: ByteArray): List<CertificationExecutionObservation> {
        require(raw.size in 1..65536) { "Runtime record exceeds its byte budget." }
        val result = mapper.readTree(raw)
        require(result["status"]?.asText() == "completed") { "Runtime did not complete." }
        require(result["jenkins"]?.asText() == "2.580.1") { "Unexpected Jenkins version." }
        require(result["java"]?.asText()?.let { it == "25" || it.startsWith("25.") || it.startsWith("25+") } == true)
        require(plugins.all { (id, version) -> result["plugins"]?.get(id)?.asText() == version }) { "Unexpected runtime plugins." }
        if (prepared.scenario.checkoutResult || prepared.scenario.retry || prepared.scenario.loop || prepared.scenario.match) require(result["plugins"]?.get("workflow-basic-steps")?.asText() == "1079.vce64b_a_929c5a_")
        if (prepared.scenario.approval || prepared.scenario.parallel) require(result["plugins"]?.get("pipeline-input-step")?.asText() == "534.v352f0a_e98918")
        if (prepared.scenario.parallel) require(result["plugins"]?.get("workflow-cps")?.asText() == "4183.v94b_6fd39da_c1")
        if (prepared.scenario.parallelWorkspaces) require(result["plugins"]?.get("workflow-durable-task-step")?.asText() == "1458.va_2e10a_a_b_7c4d")
        if (prepared.scenario.secretCondition) require(JenkinsSecretConditionCertification.plugins.all { (id, version) -> result["plugins"]?.get(id)?.asText() == version })
        val runIds = prepared.scenario.runIds
        require(result["runs"]?.isArray == true && result["runs"].size() == runIds.size)
        val rows = result["runs"].toList()
        require(rows.map { it["id"]?.asText() }.toSet() == runIds.toSet()) { "Runtime run inventory is incomplete or duplicated." }
        val scenario = prepared.bundle.scenarios.single()
        return rows.map { row ->
            val id = row["id"].asText()
            val bytes = prepared.artifacts.getValue(id)
            require(row["artifactSha256"]?.asText() == sha256(bytes)) { "Executed script differs from the bound artifact." }
            require(row["buildNumber"]?.isIntegralNumber == true && row["buildNumber"].canConvertToInt() && row["buildNumber"].asInt() == 1)
            if (prepared.scenario.recordsNativeSteps) require(row["finished"]?.isBoolean == true && row["finished"].booleanValue())
            if (prepared.scenario.publicCheckout) {
                require(row["result"]?.asText() == "SUCCESS") { "Shared checkout runtime failed." }
                require(row["checkoutCount"]?.isIntegralNumber == true && row["checkoutCount"].canConvertToInt() && row["checkoutCount"].asInt() == (if (prepared.scenario.sharedCondition) (if (SharedConditionFixture.checksOut(prepared.scenario.conditionValue, id)) 1 else 0) else if (id == "omitted-checkout") 0 else 1))
                require(row["checkoutErrors"]?.isArray == true && row["checkoutErrors"].isEmpty)
            }
            val observed = observationBytes(row, prepared.scenario)
            val ref = CertificationEvidenceReference("observed:$id", sha256(observed), observed.size)
            prepared.evidence[ref.id] = observed
            CertificationExecutionObservation(id, prepared.bundle.adapter, prepared.bound.id, id.takeUnless { it == "baseline" },
                prepared.bound.canonicalGraph.sha256, prepared.bound.fixture.sha256,
                if (id == "baseline") prepared.bound.artifact else scenario.negativeMutants.single { it.id == id }.artifact,
                ref, prepared.runtime, if (completed(row, prepared.scenario)) CertificationRunOutcome.COMPLETED else CertificationRunOutcome.INFRASTRUCTURE_FAILURE)
        }
    }

    private fun completed(row: JsonNode, scenario: Scenario): Boolean = row["result"].asText() == "SUCCESS" ||
        scenario.checkoutResult && JenkinsCheckoutResultCertification.completedFailure(row, MISSING_REVISION) ||
        (scenario.loop || scenario.match) && row["result"].asText() == "FAILURE" && row["checkoutErrors"].size() == 1 &&
            row["checkoutErrors"][0]["type"].asText() == "hudson.AbortException" && row["checkoutErrors"][0]["message"].asText() == MISSING_REVISION &&
            row["checkoutErrorIndices"].single().asInt().let { index ->
                row["checkoutBranches"][index - 1].asText() == "missing-revision" &&
                    row["terminalError"]?.let { terminal -> terminal["type"]?.asText() == "hudson.AbortException" &&
                        terminal["message"]?.asText() == MISSING_REVISION && terminal["checkoutIndex"]?.asInt() == index } == true
            } ||
        scenario.workspaceFailure && JenkinsParallelWorkspaceCertification.completedFailure(row, MISSING_REVISION) ||
        scenario == Scenario.RETRY_FAILURE && row["result"].asText() == "FAILURE" &&
            row["checkoutErrors"].size() == row["checkoutCount"].asInt() && row["checkoutCount"].asInt() > 0 &&
            row["checkoutErrors"].all { it["type"].asText() == "hudson.AbortException" && it["message"].asText() == MISSING_REVISION } &&
            row["terminalError"]?.let { terminal -> terminal["type"]?.asText() == "hudson.AbortException" &&
                terminal["message"]?.asText() == MISSING_REVISION && terminal["checkoutIndex"]?.asInt() == row["checkoutCount"].asInt() } == true ||
        (scenario == Scenario.PARALLEL_CANCEL || scenario == Scenario.PARALLEL_WORKSPACES_CANCEL) && row["result"].asText() == "ABORTED" &&
            row["parallel"]["inputErrors"].size() in 1..2 &&
            row["parallel"]["inputErrors"].all { error ->
                error["inputMessage"].asText() == "Approve left branch?" && expectedRejection(error) ||
                error["inputMessage"].asText() == "Approve right branch?" &&
                    error["type"].asText() == "org.jenkinsci.plugins.workflow.steps.FlowInterruptedException" &&
                    error["result"].asText() == "ABORTED" && error["causes"].map { it.asText() } ==
                    listOf("org.jenkinsci.plugins.workflow.cps.steps.ParallelStep\$FailFastCause") } &&
            expectedRejection(row["parallel"]["terminalError"]) &&
            row["parallel"]["terminalError"]["inputMessage"]?.asText() == "Approve left branch?" ||
        (scenario == Scenario.PARALLEL_REJECT || scenario == Scenario.PARALLEL_WORKSPACES_REJECT) && row["result"].asText() == "ABORTED" &&
            row["parallel"]["inputErrors"].size() == 1 &&
            expectedRejection(row["parallel"]["inputErrors"][0]) &&
            expectedRejection(row["parallel"]["terminalError"]) &&
            row["parallel"]["terminalError"]["inputMessage"]?.asText() == "Approve left branch?" ||
        scenario == Scenario.APPROVAL_REJECT && row["result"].asText() == "ABORTED" &&
            row["approval"]["decision"].asText() == "reject" &&
            row["approval"]["inputErrors"].size() == 1 &&
            expectedRejection(row["approval"]["inputErrors"][0]) &&
            expectedRejection(row["approval"]["terminalError"]) &&
            row["approval"]["terminalError"]["inputIndex"]?.asInt() == 1 ||
        (scenario == Scenario.FAILURE || scenario == Scenario.ERROR_FAILURE || scenario == Scenario.RECOVERY_FAILURE) && row["result"].asText() == "FAILURE" && row["checkoutErrors"].size() == 1 &&
        row["checkoutErrors"][0]["type"].asText() == "hudson.AbortException" && row["checkoutErrors"][0]["message"].asText() == MISSING_REVISION &&
        (!scenario.terminalEvidence || row["terminalError"]?.let { terminal ->
            terminal["type"]?.asText() == "hudson.AbortException" && terminal["message"]?.asText() == MISSING_REVISION &&
                terminal["checkoutIndex"]?.asInt() == 1
        } == true)

    private fun observationBytes(row: JsonNode, scenario: Scenario): ByteArray {
        if (scenario.publicCheckout) return SharedCheckoutFixture.observationBytes(row)
        require(row["result"]?.isTextual == true && row.has("marker"))
        val marker = row["marker"]
        require(marker.isNull || marker.isTextual && marker.asText().length <= 1024)
        val observation = linkedMapOf<String, Any?>("result" to row["result"].asText(), "marker" to if (marker.isNull) null else marker.asText())
        if (scenario.recordsNativeSteps) {
            require(row["checkoutCount"]?.isIntegralNumber == true && row["checkoutCount"].canConvertToInt() && row["checkoutCount"].asInt() in 0..(if (scenario == Scenario.RESULT_COMPOSITION) 5 else if (scenario.parallelWorkspaces) 3 else if (scenario.localRecovery || scenario.retry || scenario.loop || scenario.match) 4 else 2))
            val errors = row["checkoutErrors"]
            require(errors?.isArray == true && errors.size() <= row["checkoutCount"].asInt())
            observation["checkoutCount"] = row["checkoutCount"].asInt()
            observation["checkoutErrors"] = errors.map { error ->
                require(error.isObject && error.fieldNames().asSequence().toSet() == setOf("type", "message"))
                require(error["type"].isTextual && error["type"].asText().length in 1..256)
                require(error["message"].isTextual && error["message"].asText().length in 1..1024)
                linkedMapOf("type" to error["type"].asText(), "message" to error["message"].asText())
            }
        }
        if (scenario.secretCondition) observation["secrets"] = JenkinsSecretConditionCertification.observation(row)
        if (scenario.checkoutResult || scenario.loop || scenario.match) {
            val branches = row["checkoutBranches"]
            require(branches?.isArray == true && branches.size() == row["checkoutCount"].asInt())
            observation["checkoutBranches"] = branches.map { branch ->
                require(branch.isTextual && branch.asText().length in 1..256)
                branch.asText()
            }
        }
        if (scenario.parallel) observation["parallel"] = parallelObservation(row["parallel"], scenario.parallelWorkspaces)
        if (scenario.parallelWorkspaces) observation["workspaces"] = JenkinsParallelWorkspaceCertification.observation(row["workspaces"], row["checkoutCount"].asInt())
        if (scenario.approval) observation["approval"] = approvalObservation(row["approval"])
        if (scenario.checkoutResult || scenario.localRecovery || scenario.retry || scenario.loop || scenario.match || scenario.workspaceFailure) {
            val indices = row["checkoutErrorIndices"]
            require(indices?.isArray == true && indices.size() == row["checkoutErrors"].size())
            val values = indices.map { index ->
                require(index.isIntegralNumber && index.canConvertToInt() && index.asInt() in 1..row["checkoutCount"].asInt())
                index.asInt()
            }
            require(values == values.distinct().sorted())
            observation["checkoutErrorIndices"] = values
        }
        if (scenario.terminalEvidence) {
            require(row.has("terminalError"))
            val terminal = row["terminalError"]
            observation["terminalError"] = if (terminal.isNull) null else {
                require(terminal.isObject && terminal.fieldNames().asSequence().toSet() == setOf("type", "message", "checkoutIndex"))
                require(terminal["type"].isTextual && terminal["type"].asText().length in 1..256)
                require(terminal["message"].isTextual && terminal["message"].asText().length in 1..1024)
                val index = terminal["checkoutIndex"]
                require(index.isNull || index.isIntegralNumber && index.canConvertToInt() && index.asInt() in 1..row["checkoutCount"].asInt())
                linkedMapOf("type" to terminal["type"].asText(), "message" to terminal["message"].asText(),
                    "checkoutIndex" to if (index.isNull) null else index.asInt())
            }
        }
        return (mapper.writeValueAsString(observation) + "\n").toByteArray()
    }

    private fun expectedRejection(error: JsonNode): Boolean =
        error["type"]?.asText() == "org.jenkinsci.plugins.workflow.steps.FlowInterruptedException" &&
            error["result"]?.asText() == "ABORTED" && error["causes"]?.let { causes ->
                causes.size() == 1 && causes[0].asText() == "org.jenkinsci.plugins.workflow.support.steps.input.Rejection"
            } == true

    private fun approvalObservation(value: JsonNode?): Map<String, Any?> {
        require(value?.isObject == true && value.fieldNames().asSequence().toSet() ==
            setOf("inputCount", "inputErrors", "pending", "decision", "terminalError"))
        val row = requireNotNull(value)
        fun count(node: JsonNode?): Int {
            require(node?.isIntegralNumber == true && node.canConvertToInt() && node.asInt() in 0..1)
            return node.asInt()
        }
        fun error(node: JsonNode, terminal: Boolean): Map<String, Any?> {
            require(node.isObject && node.fieldNames().asSequence().toSet() ==
                setOf("type", "result", "causes") + if (terminal) setOf("inputIndex") else emptySet())
            require(node["type"].isTextual && node["type"].asText().length in 1..256)
            require(node["result"].isNull || node["result"].isTextual && node["result"].asText().length in 1..32)
            require(node["causes"].isArray && node["causes"].size() <= 4)
            val causes = node["causes"].map { cause ->
                require(cause.isTextual && cause.asText().length in 1..256); cause.asText()
            }
            return linkedMapOf<String, Any?>("type" to node["type"].asText(),
                "result" to if (node["result"].isNull) null else node["result"].asText(), "causes" to causes).apply {
                if (terminal) {
                    val index = node["inputIndex"]
                    require(index.isNull || count(index) == 1 && row["inputCount"].asInt() == 1)
                    put("inputIndex", if (index.isNull) null else index.asInt())
                }
            }
        }
        val inputs = count(row["inputCount"])
        require(row["inputErrors"].isArray && row["inputErrors"].size() <= inputs)
        val pending = row["pending"].let { node ->
            if (node.isNull) null else {
                require(node.isObject && node.fieldNames().asSequence().toSet() ==
                    setOf("message", "activeInputs", "paused", "checkoutCount", "marker", "building", "complete"))
                require(node["message"].isTextual && node["message"].asText().length in 1..1024)
                require(count(node["activeInputs"]) == 1 && inputs == 1)
                require(node["paused"].isBoolean && node["paused"].booleanValue())
                require(node["marker"].isNull || node["marker"].isTextual && node["marker"].asText().length <= 1024)
                require(node["building"].isBoolean && node["building"].booleanValue())
                require(node["complete"].isBoolean && !node["complete"].booleanValue())
                linkedMapOf("message" to node["message"].asText(), "activeInputs" to 1, "paused" to true,
                    "checkoutCount" to count(node["checkoutCount"]),
                    "marker" to if (node["marker"].isNull) null else node["marker"].asText(), "building" to true, "complete" to false)
            }
        }
        require(row["decision"].isTextual && row["decision"].asText() in setOf("none", "approve", "reject"))
        require((pending == null) == (row["decision"].asText() == "none"))
        require(pending != null || inputs == 0)
        return linkedMapOf("inputCount" to inputs, "inputErrors" to row["inputErrors"].map { error(it, false) },
            "pending" to pending, "decision" to row["decision"].asText(),
            "terminalError" to if (row["terminalError"].isNull) null else error(row["terminalError"], true))
    }

    private fun parallelObservation(value: JsonNode?, workspaces: Boolean): Map<String, Any?> {
        require(value?.isObject == true && value.fieldNames().asSequence().toSet() ==
            setOf("inputMessages", "initialPending", "afterFirst", "decisions", "inputErrors", "terminalError"))
        val row = requireNotNull(value)
        fun messages(node: JsonNode): List<String> {
            require(node.isArray && node.size() <= 2)
            val values = node.map { require(it.isTextual && it.asText().length in 1..1024); it.asText() }
            require(values == values.distinct().sorted())
            return values
        }
        val inputs = messages(row["inputMessages"])
        fun pending(node: JsonNode): Map<String, Any?>? {
            if (node.isNull) return null
            require(node.isObject && node.fieldNames().asSequence().toSet() ==
                setOf("messages", "paused", "checkoutCount", "marker", "building", "complete") + (if (workspaces) setOf("workspaces") else emptySet<String>()))
            val active = messages(node["messages"])
            require(active.isNotEmpty() && inputs.containsAll(active))
            require(node["paused"].isBoolean && node["paused"].booleanValue())
            require(node["building"].isBoolean && node["building"].booleanValue())
            require(node["complete"].isBoolean && !node["complete"].booleanValue())
            val count = node["checkoutCount"]
            require(count.isIntegralNumber && count.canConvertToInt() && count.asInt() in 0..(if (workspaces) 3 else 1))
            require(node["marker"].isNull || node["marker"].isTextual && node["marker"].asText().length <= 1024)
            return linkedMapOf("messages" to active, "paused" to true, "checkoutCount" to count.asInt(),
                "marker" to if (node["marker"].isNull) null else node["marker"].asText(), "building" to true, "complete" to false).apply {
                if (workspaces) put("workspaces", JenkinsParallelWorkspaceCertification.observation(node["workspaces"], count.asInt()))
            }
        }
        fun error(node: JsonNode): Map<String, Any?> {
            require(node.isObject && node.fieldNames().asSequence().toSet() == setOf("type", "result", "causes", "inputMessage"))
            require(node["type"].isTextual && node["type"].asText().length in 1..256)
            require(node["result"].isNull || node["result"].isTextual && node["result"].asText().length in 1..32)
            require(node["causes"].isArray && node["causes"].size() <= 4)
            val causes = node["causes"].map { require(it.isTextual && it.asText().length in 1..256); it.asText() }
            require(node["inputMessage"].isNull || node["inputMessage"].isTextual && node["inputMessage"].asText() in inputs)
            return linkedMapOf("type" to node["type"].asText(), "result" to if (node["result"].isNull) null else node["result"].asText(),
                "causes" to causes, "inputMessage" to if (node["inputMessage"].isNull) null else node["inputMessage"].asText())
        }
        require(row["decisions"].isArray && row["decisions"].size() <= inputs.size)
        val decisions = row["decisions"].map { node ->
            require(node.isObject && node.fieldNames().asSequence().toSet() == setOf("message", "action"))
            require(node["message"].isTextual && node["message"].asText() in inputs)
            require(node["action"].isTextual && node["action"].asText() in setOf("approve", "reject"))
            linkedMapOf("message" to node["message"].asText(), "action" to node["action"].asText())
        }
        require(decisions.map { it["message"] }.distinct().size == decisions.size)
        require(row["inputErrors"].isArray && row["inputErrors"].size() <= inputs.size)
        val errors = row["inputErrors"].map(::error)
        require(errors.map { it["inputMessage"] }.distinct().size == errors.size)
        return linkedMapOf("inputMessages" to inputs, "initialPending" to pending(row["initialPending"]),
            "afterFirst" to pending(row["afterFirst"]), "decisions" to decisions, "inputErrors" to errors,
            "terminalError" to if (row["terminalError"].isNull) null else error(row["terminalError"]))
    }

    internal fun parallelArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        require(scenario.parallel && text.toByteArray().contentEquals(original))
        val start = text.lineSequence().single { it.trim() == "parallel([" }
        val indent = start.takeWhile(Char::isWhitespace)
        val end = "$indent])"
        require(text.lineSequence().count { it == end } == 1)
        val block = text.substring(text.indexOf(start), text.indexOf(end) + end.length)
        val gates = block.lineSequence().filter { it.trimStart().startsWith("input message:") }.toList()
        require(gates.map { it.trim() } == listOf("input message: 'Approve left branch?', id: 'Flow_approve_1'", "input message: 'Approve right branch?', id: 'Flow_approve_2'"))
        require(block.lineSequence().single { it.trimStart().startsWith("failFast:") }.trim() == "failFast: ${scenario.parallelFailFast}")
        val checkout = text.lineSequence().single { it.trimStart().startsWith("git branch:") }
        require(checkout == "${indent}git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'")
        require(text.indexOf(checkout) > text.indexOf(end))
        val early = replaceOnce(replaceOnce(text, checkout + "\n", ""), block, "$checkout\n$block")
        return linkedMapOf("baseline" to original).apply {
            if (scenario == Scenario.PARALLEL_APPROVE) {
                put("serialized-branches", replaceOnce(text, block, gates.joinToString("\n") { indent + it.trim() }).toByteArray())
                put("omitted-parallel", replaceOnce(text, block, "${indent}echo 'Parallel intentionally omitted'").toByteArray())
            } else if (scenario != Scenario.PARALLEL_FAIL_FAST_APPROVE) {
                if (scenario == Scenario.PARALLEL_CANCEL)
                    put("disabled-cancellation", replaceOnce(text, "failFast: true", "failFast: false").toByteArray())
                put("suppressed-rejection", replaceOnce(text, block,
                    "${indent}try {\n$block\n$indent} catch (flowError) {\n${indent}  echo 'Rejection intentionally suppressed'\n$indent}").toByteArray())
            }
            put("early-successor", early.toByteArray())
        }
    }

    private fun approvalArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        val gate = text.lineSequence().single { it.trimStart().startsWith("input message:") }
        require(gate.trim() == "input message: 'Review gate\\rAllow the protected checkout?'")
        val checkout = text.lineSequence().single { it.trimStart().startsWith("git branch:") }
        require(checkout.trim() == "git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'")
        val indent = gate.takeWhile(Char::isWhitespace)
        require(checkout.takeWhile(Char::isWhitespace) == indent && text.indexOf(gate) < text.indexOf(checkout))
        val omitted = replaceOnce(text, gate, indent + "echo 'Approval intentionally omitted by certification mutant'")
        val late = replaceOnce(replaceOnce(text, gate + "\n", ""), checkout, "$checkout\n$gate")
        return linkedMapOf("baseline" to original, "omitted-approval" to omitted.toByteArray(), "late-approval" to late.toByteArray()).apply {
            if (scenario == Scenario.APPROVAL_REJECT) put("suppressed-rejection", replaceOnce(text, gate,
                "${indent}try {\n$indent    ${gate.trim()}\n$indent} catch (flowError) {\n$indent    echo 'Rejection intentionally suppressed'\n$indent}").toByteArray())
        }
    }

    internal fun replaceOnce(source: String, old: String, replacement: String): String {
        require(old.isNotEmpty() && source.indexOf(old) >= 0 && source.indexOf(old) == source.lastIndexOf(old))
        return source.replace(old, replacement)
    }

    private fun conditionArtifacts(text: String, original: ByteArray): Map<String, ByteArray> {
        // Mutate the renderer's exact guarded blocks, never reconstruct a candidate baseline.
        val guards = text.lineSequence().filter { it.trimStart().startsWith("if (") }.toList()
        require(guards.size == 2 && guards.all { it.contains("params.enabled") && it.endsWith(") {") })
        require(guards.count { it.contains("== true") } == 1 && guards.count { it.contains("== false") } == 1)
        val indent = guards.first().takeWhile(Char::isWhitespace)
        require(guards.all { it.takeWhile(Char::isWhitespace) == indent })
        require(text.lineSequence().count { it == "$indent}" } == 2)
        require(text.lineSequence().count { it.trimStart().startsWith("git branch:") } == 2)
        val flattened = text.lineSequence().filterNot { it in guards || it == "$indent}" }.joinToString("\n")
        val inverted = guards.fold(text) { artifact, guard ->
            val expression = guard.trim().removePrefix("if (").removeSuffix(") {")
            replaceOnce(artifact, guard, "${indent}if (!($expression)) {")
        }
        return linkedMapOf("baseline" to original, "flattened-conditions" to flattened.toByteArray(Charsets.UTF_8),
            "inverted-conditions" to inverted.toByteArray(Charsets.UTF_8))
    }

    private fun errorBoundaryArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        val lines = text.lineSequence().toList()
        val start = lines.single { it.trim() == "try {" }
        val indent = start.takeWhile(Char::isWhitespace)
        val catch = "$indent} catch (flowError) {"
        require(lines.count { it == catch } == 1 && lines.count { it == "$indent}" } == 1)
        val handler = lines.single { it.trimStart().startsWith("git branch: 'alternate'") }
        require(handler.trim() == "git branch: 'alternate', url: 'git://127.0.0.1:9418/repository.git'")
        val rethrow = "$indent  throw flowError"
        require(lines.count { it == rethrow } == 1 && text.indexOf(handler) > text.indexOf(catch))
        require(lines.count { it.trimStart().startsWith("git branch:") } == if (scenario == Scenario.ERROR_FAILURE) 3 else 2)
        return if (scenario == Scenario.ERROR_FAILURE) linkedMapOf("baseline" to original,
            "omitted-handler" to replaceOnce(text, handler, "$indent  echo 'Handler intentionally omitted by certification mutant'").toByteArray(),
            "suppressed-propagation" to replaceOnce(text, rethrow, "$indent  echo 'Propagation intentionally suppressed by certification mutant'").toByteArray())
        else {
            val body = lines.single { it.trimStart().startsWith("git branch: 'selected'") }
            require(text.indexOf(body) < text.indexOf(catch))
            val ending = "$rethrow\n$indent}"
            linkedMapOf("baseline" to original,
                "unconditional-handler" to replaceOnce(text, ending, "$ending\n$indent${handler.trim()}").toByteArray(),
                "omitted-body" to replaceOnce(text, body, "$indent  echo 'Body intentionally omitted by certification mutant'").toByteArray())
        }
    }

    private fun localRecoveryArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        val lines = text.lineSequence().toList()
        val start = lines.single { it.trim() == "try {" }
        val indent = start.takeWhile(Char::isWhitespace)
        val catch = "$indent} catch (flowError) {"
        val end = "$indent}"
        require(lines.count { it == catch } == 1 && lines.count { it == end } == 1)
        require(!text.contains("throw flowError") && !text.contains("def error = flowError"))
        val handler = "$indent  git branch: 'alternate', url: 'git://127.0.0.1:9418/repository.git'"
        val continuation = "${indent}git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'"
        require(lines.count { it == handler } == 1 && lines.count { it == continuation } == 1)
        require(text.indexOf(start) < text.indexOf(catch) && text.indexOf(catch) < text.indexOf(handler) &&
            text.indexOf(handler) < text.indexOf("\n$end\n") && text.indexOf("\n$end\n") < text.indexOf("\n$continuation\n"))
        val failure = scenario == Scenario.RECOVERY_FAILURE
        val body = "$indent  git branch: '${if (failure) "missing-revision" else "selected"}', url: 'git://127.0.0.1:9418/repository.git'"
        require(lines.count { it == body } == 1 && text.indexOf(body) < text.indexOf(catch))
        require(lines.count { it.trimStart().startsWith("git branch:") } == if (failure) 4 else 3)
        if (failure) {
            val skipped = "$indent  git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'"
            require(lines.count { it == skipped } == 1 && text.indexOf(body) < text.indexOf(skipped) && text.indexOf(skipped) < text.indexOf(catch))
        }
        val artifacts = linkedMapOf("baseline" to original)
        if (failure) {
            artifacts["omitted-handler"] = replaceOnce(text, handler, "$indent  echo 'Handler intentionally omitted by certification mutant'").toByteArray()
            artifacts["rethrown-failure"] = replaceOnce(text, handler, "$handler\n$indent  throw flowError").toByteArray()
        } else {
            artifacts["unconditional-handler"] = replaceOnce(text, "\n$end\n", "\n$end\n$indent${handler.trim()}\n").toByteArray()
        }
        artifacts["omitted-continuation"] = replaceOnce(text, "\n$continuation\n", "\n${indent}echo 'Continuation intentionally omitted by certification mutant'\n").toByteArray()
        require(artifacts.keys.toList() == scenario.runIds)
        return artifacts
    }

    internal fun matchArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        require(scenario.match && original.contentEquals(text.toByteArray(Charsets.UTF_8)))
        val lines = text.lineSequence().toList()
        val start = lines.single { it.trim() == "if (false) {" }
        val indent = start.takeWhile(Char::isWhitespace)
        val second = "$indent} else if (${if (scenario == Scenario.MATCH_DEFAULT) "false" else "true"}) {"
        val fallback = "$indent} else {"
        val end = "$indent}"
        val successor = "${indent}git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'"
        for (line in listOf(second, fallback, end, successor)) require(lines.count { it == line } == 1)
        val positions = listOf(start, second, fallback, end, successor).map { text.indexOf("\n$it\n") }
        require(positions.all { it >= 0 } && positions == positions.sorted())
        val expectedBranches = when (scenario) {
            Scenario.MATCH_SELECTED, Scenario.MATCH_DEFAULT -> listOf("alternate", "selected", "alternate", "selected")
            Scenario.MATCH_EMPTY -> listOf("alternate", "alternate", "selected")
            Scenario.MATCH_FAILURE -> listOf("alternate", "missing-revision", "alternate", "alternate", "selected")
            else -> error("Not a match scenario")
        }
        require(lines.filter { it.trimStart().startsWith("git branch:") }.map(String::trim) == expectedBranches.map {
            "git branch: '$it', url: 'git://127.0.0.1:9418/repository.git'"
        })
        val result = linkedMapOf("baseline" to original)
        when (scenario) {
            Scenario.MATCH_SELECTED -> {
                var flat = replaceOnce(text, start, "${indent}if (true) {")
                flat = replaceOnce(flat, second, "$indent}\n${indent}if (true) {")
                result["flattened-cases"] = replaceOnce(flat, fallback, "$indent}\n${indent}if (true) {").toByteArray()
                val selected = "$indent  git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'"
                result["omitted-selected"] = replaceOnce(text, selected, "$indent  echo 'Selected body intentionally omitted'").toByteArray()
            }
            Scenario.MATCH_DEFAULT -> {
                val before = text.substring(0, positions[2])
                val body = text.substring(positions[2], positions[3])
                val after = text.substring(positions[3])
                val checkout = "$indent  git branch: 'alternate', url: 'git://127.0.0.1:9418/repository.git'"
                result["substituted-default"] = (before + replaceOnce(body, checkout, checkout.replace("'alternate'", "'selected'")) + after).toByteArray()
                result["omitted-default"] = (before + replaceOnce(body, checkout, "$indent  echo 'Default intentionally omitted'") + after).toByteArray()
            }
            Scenario.MATCH_EMPTY -> {
                result["empty-fallthrough"] = replaceOnce(text, second, second.replace("(true)", "(false)")).toByteArray()
                result["omitted-successor"] = replaceOnce(text, successor, "${indent}echo 'Successor intentionally omitted'").toByteArray()
            }
            Scenario.MATCH_FAILURE -> {
                val failure = "$indent  git branch: 'missing-revision', url: 'git://127.0.0.1:9418/repository.git'"
                result["omitted-failure"] = replaceOnce(text, failure, "$indent  echo 'Failure intentionally omitted'").toByteArray()
                result["suppressed-failure"] = replaceOnce(text, failure,
                    "$indent  catchError(buildResult: 'SUCCESS', stageResult: 'SUCCESS') {\n$indent    ${failure.trim()}\n$indent  }").toByteArray()
            }
            else -> error("Not a match scenario")
        }
        require(result.keys.toList() == scenario.runIds)
        return result
    }

    internal fun loopArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        require(scenario.loop && original.contentEquals(text.toByteArray(Charsets.UTF_8)))
        val collection = when (scenario) {
            Scenario.LOOP_ORDER -> "['selected', 'selected', 'alternate']"
            Scenario.LOOP_EMPTY -> "[]"
            Scenario.LOOP_FAILURE -> "['selected', 'missing', 'alternate']"
            else -> error("Not a loop scenario")
        }
        val lines = text.lineSequence().toList()
        val start = lines.single { it.trim() == "for (def item in $collection) {" }
        val indent = start.takeWhile(Char::isWhitespace)
        val end = "$indent}"
        val successor = "${indent}git branch: 'selected', url: 'git://127.0.0.1:9418/repository.git'"
        require(lines.count { it == end } == 1 && lines.count { it == successor } == 1)
        require(text.indexOf(start) < text.indexOf("\n$end\n") && text.indexOf("\n$end\n") < text.indexOf("\n$successor\n"))
        require(lines.count { it.trimStart().startsWith("git branch:") } == when (scenario) {
            Scenario.LOOP_ORDER -> 3; Scenario.LOOP_EMPTY -> 2; else -> 4
        })
        val result = linkedMapOf("baseline" to original)
        when (scenario) {
            Scenario.LOOP_ORDER -> {
                result["reversed-items"] = replaceOnce(text, start, start.replace(collection, "['alternate', 'selected', 'selected']")).toByteArray()
                result["deduplicated-items"] = replaceOnce(text, start, start.replace(collection, "['selected', 'alternate']")).toByteArray()
            }
            Scenario.LOOP_EMPTY -> {
                result["forced-iteration"] = replaceOnce(text, start, start.replace(collection, "['unused']")).toByteArray()
                result["omitted-successor"] = replaceOnce(text, "\n$successor\n", "\n${indent}echo 'Successor intentionally omitted'\n").toByteArray()
            }
            Scenario.LOOP_FAILURE -> {
                val failure = lines.single { it.trimStart().startsWith("git branch: 'missing-revision'") }
                require(failure == "$indent    git branch: 'missing-revision', url: 'git://127.0.0.1:9418/repository.git'")
                require(text.indexOf(start) < text.indexOf(failure) && text.indexOf(failure) < text.indexOf("\n$end\n"))
                result["omitted-failure"] = replaceOnce(text, failure, "$indent    echo 'Failure intentionally omitted'").toByteArray()
                result["suppressed-failure"] = replaceOnce(text, failure,
                    "$indent    catchError(buildResult: 'SUCCESS', stageResult: 'SUCCESS') {\n$indent      ${failure.trim()}\n$indent    }").toByteArray()
            }
            else -> error("Not a loop scenario")
        }
        require(result.keys.toList() == scenario.runIds)
        return result
    }

    internal fun retryArtifacts(text: String, original: ByteArray, scenario: Scenario): Map<String, ByteArray> {
        require(scenario.retry && original.contentEquals(text.toByteArray(Charsets.UTF_8)))
        val lines = text.lineSequence().toList()
        val start = lines.single { it.trim() == "retry(3) {" }
        val indent = start.takeWhile(Char::isWhitespace)
        val end = "$indent}"
        require(lines.count { it == end } == 1)
        val branch = if (scenario == Scenario.RETRY_FAILURE) "missing-revision" else "selected"
        val body = "$indent  git branch: '$branch', url: 'git://127.0.0.1:9418/repository.git'"
        val successor = "${indent}git branch: 'alternate', url: 'git://127.0.0.1:9418/repository.git'"
        require(lines.count { it == body } == 1 && lines.count { it == successor } == 1)
        require(lines.count { it.trimStart().startsWith("git branch:") } == 2)
        require(text.indexOf(start) < text.indexOf(body) && text.indexOf(body) < text.indexOf("\n$end\n") &&
            text.indexOf("\n$end\n") < text.indexOf(successor))
        val result = linkedMapOf("baseline" to original)
        if (scenario == Scenario.RETRY_FAILURE) {
            result["flattened-retry"] = replaceOnce(replaceOnce(text, start + "\n", ""), "\n$end\n", "\n").toByteArray()
            result["excess-attempts"] = replaceOnce(text, start, "${indent}retry(4) {").toByteArray()
        } else {
            result["omitted-body"] = replaceOnce(text, body, "$indent  echo 'Retry body intentionally omitted'").toByteArray()
            result["repeated-success"] = replaceOnce(text, start, "${indent}for (int certificationAttempt = 0; certificationAttempt < 3; certificationAttempt++) {").toByteArray()
        }
        require(result.keys.toList() == scenario.runIds)
        return result
    }

    internal fun sharedCheckoutArtifacts(text: String, original: ByteArray): Map<String, ByteArray> {
        val line = text.lineSequence().single { it.trimStart().startsWith("checkout scmGit(") }
        val indent = line.takeWhile(Char::isWhitespace)
        val native = "${indent}checkout scmGit(\n${indent}  branches: [[name: '${SharedCheckoutFixture.SELECTED}']],\n" +
            "${indent}  userRemoteConfigs: [[url: '${SharedCheckoutFixture.REPOSITORY}']]\n${indent})"
        require(text.lineSequence().count { it.trimStart().startsWith("git branch:") } == 0)
        require(original.contentEquals(text.toByteArray(Charsets.UTF_8)))
        val omitted = replaceOnce(text, native, "${indent}echo 'Checkout intentionally omitted by certification mutant'")
        return linkedMapOf("baseline" to original, "omitted-checkout" to omitted.toByteArray(Charsets.UTF_8),
            "substituted-revision" to replaceOnce(text, native, native.replace(SharedCheckoutFixture.SELECTED, SharedCheckoutFixture.ALTERNATE)).toByteArray(Charsets.UTF_8))
    }

    internal fun sharedConditionArtifacts(text: String, original: ByteArray, value: Boolean): Map<String, ByteArray> {
        val guard = text.lineSequence().single { it.trimStart().startsWith("if (") }
        require(guard.trim() == "if ($value) {")
        val checkout = sharedCheckoutArtifacts(text, original)
        val result = linkedMapOf("baseline" to original)
        if (value) result["omitted-checkout"] = checkout.getValue("omitted-checkout")
        else {
            val indent = guard.takeWhile(Char::isWhitespace)
            val start = text.indexOf(guard)
            val end = text.indexOf("\n$indent}\n", start + guard.length)
            require(end > start)
            val body = text.substring(start + guard.length + 1, end)
            val block = text.substring(start, end + indent.length + 2)
            result["flattened-condition"] = replaceOnce(text, block, body).toByteArray()
        }
        result["inverted-condition"] = replaceOnce(text, guard, guard.replace("if ($value)", "if (${!value})")).toByteArray()
        require(result.keys.toList() == SharedConditionFixture.runIds(value))
        return result
    }

    fun run(root: File, output: File, scenario: Scenario = Scenario.CHECKOUT) {
        require(!output.exists()) { "Runtime evidence output must be fresh." }
        output.mkdirs()
        val container = "flow-certification-${UUID.randomUUID()}"
        val imageTag = "$container:local"
        fun process(label: String, command: List<String>, seconds: Long = 120, directory: File = root): String {
            val log = File(output, "$label.log")
            val child = ProcessBuilder(command).directory(directory).redirectErrorStream(true).redirectOutput(log).start()
            if (!child.waitFor(seconds, TimeUnit.SECONDS)) { child.destroyForcibly(); error("$label timed out") }
            require(log.length() <= 8 * 1024 * 1024) { "$label log exceeds the evidence budget." }
            val text = log.readText()
            check(child.exitValue() == 0) { "$label failed (${child.exitValue()}): ${text.takeLast(4000)}" }
            return text
        }
        // The assessment owner creates trust before the external runtime starts; the private key never enters its container.
        val key = KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
        val challenge = UUID.randomUUID().toString().replace("-", "")
        val runAuthorization = scenario.runIds.map { CertificationAuthorizedRun(it, scenario.id, it.takeUnless { id -> id == "baseline" }, "isolated-jenkins-runner") }
        val trust = CertificationObservationTrust(challenge, mapOf("isolated-jenkins-runner" to key.public), runAuthorization)
        File(output, "trust.json").writeText(mapper.writeValueAsString(mapOf("challenge" to challenge,
            "publicKey" to Base64.getEncoder().encodeToString(key.public.encoded), "authorizedRuns" to runAuthorization)) + "\n")
        try {
            println("Building the pinned Jenkins test runtime")
            process("image-build", listOf("docker", "build", "--tag", imageTag, File(root, FIXTURE).absolutePath), 600)
            val imageId = process("image-identity", listOf("docker", "image", "inspect", "--format", "{{.Id}}", imageTag)).trim()
            val prepared = prepare(root, imageId, scenario)
            val artifacts = File(output, "artifacts").apply { mkdirs() }
            prepared.artifacts.forEach { (id, bytes) -> File(artifacts, "$id.Jenkinsfile").writeBytes(bytes) }
            File(artifacts, if (scenario.flowSource) "source.flow" else "source.intent.yaml")
                .writeBytes(requireNotNull(prepared.bound.resolve(prepared.bound.fixture)))
            File(artifacts, "canonical-graph.json").writeBytes(requireNotNull(prepared.bound.resolve(prepared.bound.canonicalGraph)))
            val fixture = File(output, "fixture").apply { mkdirs() }
            if (!scenario.publicCheckout) {
                val working = File(fixture, "working").apply { mkdirs() }
                fun git(label: String, vararg args: String) = process(label, listOf("git", "-C", working.absolutePath) + args)
                git("fixture-init", "init", "--initial-branch=selected")
                git("fixture-name", "config", "user.name", "Flow Certification Fixture")
                git("fixture-email", "config", "user.email", "fixture@example.invalid")
                File(working, "marker.txt").writeText("selected\n")
                git("fixture-add-selected", "add", "marker.txt"); git("fixture-commit-selected", "commit", "-m", "Selected branch fixture")
                git("fixture-alternate", "checkout", "-b", "alternate")
                File(working, "marker.txt").writeText("alternate\n")
                git("fixture-add-alternate", "add", "marker.txt"); git("fixture-commit-alternate", "commit", "-m", "Alternate branch fixture")
                git("fixture-selected", "checkout", "selected")
                process("fixture-bare", listOf("git", "clone", "--bare", working.absolutePath, File(fixture, "repository.git").absolutePath))
            }
            val evidence = File(output, "runtime").apply { mkdirs() }
            Files.setPosixFilePermissions(evidence.toPath(), PosixFilePermissions.fromString("rwxrwxrwx"))
            println("Executing the original artifact and declared mutants on isolated Jenkins")
            process("controller", listOf("docker", "run", "--rm", "--name", container, "--network", if (scenario.publicCheckout) "bridge" else "none", "--memory", "3g", "--cpus", "2",
                "--env", "FLOW_CERTIFICATION_SCENARIO=${scenario.id}",
                "--mount", "type=bind,src=${fixture.absolutePath},dst=/fixture,readonly",
                "--mount", "type=bind,src=${artifacts.absolutePath},dst=/artifacts,readonly",
                "--mount", "type=bind,src=${evidence.absolutePath},dst=/evidence",
                "--mount", "type=bind,src=${File(root, "$FIXTURE/run.groovy").absolutePath},dst=/usr/share/jenkins/ref/init.groovy.d/certification.groovy,readonly",
                imageId), 600)
            val runtimeFile = File(evidence, "runtime.json")
            require(runtimeFile.length() in 1..65536)
            val runs = observations(prepared, runtimeFile.readBytes())
            val signed = runs.map { observation ->
                val signer = Signature.getInstance("Ed25519"); signer.initSign(key.private)
                signer.update(CertificationObservationAuthentication.signingBytes("isolated-jenkins-runner", challenge, observation))
                SignedCertificationObservation("isolated-jenkins-runner", challenge, observation, signer.sign())
            }
            val assessment = CertificationEvidenceViews.assess(prepared.bundle, prepared.bundle.adapter, listOf(prepared.bound),
                ReferenceTargetProjections.nativeCatalogs.getValue("jenkins"), signed, trust,
                CertificationEvidenceResolver { prepared.evidence[it.id] })
            val report = assessment.admission
            require(report.valid) { "Runtime certification rejected: ${report.findings}" }
            val view = requireNotNull(assessment.view)
            val viewJson = view.json().toByteArray(Charsets.UTF_8)
            val viewMarkdown = view.markdown().toByteArray(Charsets.UTF_8)
            File(output, "evidence-view.json").writeBytes(viewJson)
            File(output, "evidence-view.md").writeBytes(viewMarkdown)
            val matrix = AdapterBehaviorMatrix.derive(assessment, scenario, CertificationEvidenceResolver { prepared.evidence[it.id] })
            val matrixJson = matrix.json().toByteArray(Charsets.UTF_8)
            val matrixMarkdown = matrix.markdown().toByteArray(Charsets.UTF_8)
            File(output, "behavior-matrix.json").writeBytes(matrixJson)
            File(output, "behavior-matrix.md").writeBytes(matrixMarkdown)
            val sourceRevision = process("source-revision", listOf("git", "rev-parse", "HEAD")).trim()
            val proof = linkedMapOf<String, Any>("status" to "passed", "claim" to scenario.claim, "sourceRevision" to sourceRevision,
                "imageId" to imageId, "bundle" to prepared.bundle, "admission" to report, "publicSupportPromoted" to false,
                "evidenceViews" to mapOf("evidence-view.json" to sha256(viewJson), "evidence-view.md" to sha256(viewMarkdown)),
                "behaviorMatrix" to mapOf("behavior-matrix.json" to sha256(matrixJson), "behavior-matrix.md" to sha256(matrixMarkdown)),
                "observations" to signed.map { mapOf("runnerId" to it.runnerId, "challenge" to it.challenge,
                    "observation" to it.observation, "signature" to Base64.getEncoder().encodeToString(it.signature())) })
            File(output, "proof.json").writeText(mapper.writerWithDefaultPrettyPrinter().writeValueAsString(proof) + "\n")
            prepared.evidence.forEach { (id, bytes) -> File(artifacts, id.replace(':', '-') + ".evidence").writeBytes(bytes) }
            println("PASS: ${scenario.id}, ${scenario.runIds.joinToString()}; authenticated bounded admission")
        } finally {
            // Only this invocation's disposable resources are removed, including on timeout.
            ProcessBuilder("docker", "rm", "--force", container).redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start().waitFor(30, TimeUnit.SECONDS)
            ProcessBuilder("docker", "image", "rm", imageTag).redirectOutput(ProcessBuilder.Redirect.DISCARD)
                .redirectError(ProcessBuilder.Redirect.DISCARD).start().waitFor(30, TimeUnit.SECONDS)
        }
    }

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it.toInt() and 255) }
}

fun main(args: Array<String>) {
    require(args.size in 2..3) { "Expected repository root, fresh evidence directory and optional scenario identity." }
    val scenario = if (args.size == 2) JenkinsCheckoutRuntimeCertification.Scenario.CHECKOUT
        else JenkinsCheckoutRuntimeCertification.Scenario.entries.single { it.id == args[2] }
    JenkinsCheckoutRuntimeCertification.run(File(args[0]).canonicalFile, File(args[1]).canonicalFile, scenario)
}
