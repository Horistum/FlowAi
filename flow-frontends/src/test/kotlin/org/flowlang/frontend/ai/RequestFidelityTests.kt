// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.databind.node.ArrayNode
import com.fasterxml.jackson.databind.node.ObjectNode
import java.io.File
import kotlin.io.path.createTempDirectory
import kotlin.test.*
import org.flowlang.cli.Json
import org.flowlang.compiler.CanonicalApprovalNode
import org.flowlang.compiler.CompilationResult
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class RequestFidelityTests {
    private val corpus = File("conformance/authoring")
    private val compiler = FrontendCompilerComposition.compiler(ModuleRegistry.fromDirectory(File("modules")), StandardEnvironmentSafetyPolicyNotes.policy(File(".")))
    private fun tree(id: String, suffix: String = "proposal") = Json.mapper.readTree(File(corpus, "$id.$suffix.json")) as ObjectNode
    private fun steps(proposal: ObjectNode) = proposal.path("response").path("normalizedIntent").path("workflows")[0].path("steps") as ArrayNode
    private fun workspace(action: (File) -> Unit) {
        val root = createTempDirectory("request-fidelity-").toFile()
        try { action(root) } finally { root.deleteRecursively() }
    }
    private fun compile(root: File, proposal: ObjectNode): CompilationResult {
        val input = File(root, "proposal.json").apply { writeText(proposal.toString()) }
        return ReviewedAiProposalFrontend(compiler).compile(ExternalAiProposalReader.read(input).proposal)
    }
    private fun unit(root: File, proposal: ObjectNode): org.flowlang.compiler.CompilationUnit {
        val result = compile(root, proposal)
        return assertIs<CompilationResult.Accepted>(result, result.toString()).unit
    }
    private fun evaluate(root: File, proposal: ObjectNode, requirements: ObjectNode): RequestFidelityReview {
        val packet = File(root, "requirements.json").apply { writeText(requirements.toString()) }
        return RequestFidelityEvaluator.evaluate(RequestRequirementsReader.read(packet), unit(root, proposal))
    }

    @Test fun twelveIndependentCasesPreserveTheirExpectedBoundedOutcomes() = workspace { root ->
        val cases = Json.mapper.readTree(File(corpus, "corpus.json")).path("cases")
        assertEquals(12, cases.size())
        cases.forEach { case ->
            val id = case.path("id").asText()
            val review = evaluate(root, tree(id), tree(id, "requirements"))
            assertEquals(case.path("expectedFidelity").asText(), review.state.name, "$id: $review")
            assertEquals("unassessed", review.naturalLanguageCompleteness)
            assertNotNull(review.graphDigest)
        }
    }

    @Test fun approvalDisplayIsComparedAsTextOnTheCompiledGate() = workspace { root ->
        val proposal = tree("deployment-specified")
        val params = (steps(proposal)[0] as ObjectNode).putObject("params")
        val message = "Review \"invoice\" before release"
        params.put("message", message)
        val packet = tree("deployment-specified", "requirements").put("formatVersion", 2)
        val rules = packet.putArray("requirements")
        val check = rules.addObject().put("id", "display").put("sourceQuote", "manual approval")
            .putObject("check").put("kind", "literal-parameter").put("parameter", "message").put("expected", message)
        check.putObject("selector").put("capability", "APPROVE")
        val count = rules.addObject().put("id", "matching-gate").put("sourceQuote", "manual approval")
            .putObject("check").put("kind", "capability-count").put("minimum", 1).put("maximum", 1)
        count.putObject("selector").put("capability", "APPROVE").putObject("parameters").put("message", message)

        fun states() = evaluate(root, proposal, packet).requirements.map { it.state }
        assertEquals(List(2) { FidelityRequirementState.SATISFIED }, states())
        val gate = unit(root, proposal).graph.nodes.filterIsInstance<CanonicalApprovalNode>().single()
        assertEquals(TextParameterMatch.ABSENT, gate.copy(message = null).matchTextParameter("message", message))
        assertEquals(TextParameterMatch.DYNAMIC, gate.copy(message = "Review \${id}").matchTextParameter("message", message))
        assertEquals(TextParameterMatch.MATCH, gate.copy(message = "Review \\\${id}").matchTextParameter("message", "Review \${id}"))
        assertEquals(TextParameterMatch.ABSENT, gate.matchTextParameter("mode", "manual"))
        params.put("message", "Review another invoice")
        assertEquals(List(2) { FidelityRequirementState.VIOLATED }, states())
    }

    @Test fun independentOracleDetectsChangedDigestRemovedStepAndBroadenedEnvironment() = workspace { root ->
        val expected = tree("deployment-specified", "requirements")
        val digest = tree("deployment-specified").also { (steps(it)[1].path("params") as ObjectNode).put("image", "registry.example.invalid/other@sha256:" + "b".repeat(64)) }
        val removed = tree("deployment-specified").also { steps(it).remove(2) }
        val environment = tree("deployment-specified").also { (steps(it)[1].path("params") as ObjectNode).put("environment", "test") }
        for ((input, id) in listOf(digest to "digest", removed to "verify", environment to "environment")) {
            val review = evaluate(root, input, expected)
            assertEquals(RequestFidelityState.VIOLATED, review.state)
            assertEquals(FidelityRequirementState.VIOLATED, review.requirements.single { it.id == id }.state)
        }
    }

    @Test fun verificationOfAnotherResourceCannotStandInForTheRequestedCheck() = workspace { root ->
        for (id in listOf("deployment-specified", "backup-specified", "certificate-specified")) {
            val candidate = tree(id)
            val verification = steps(candidate).single { it.path("capability").asText() == "VERIFY" }
            (verification.path("params") as ObjectNode).put("resource", "unrelated-resource")
            val review = evaluate(root, candidate, tree(id, "requirements"))
            assertEquals(RequestFidelityState.VIOLATED, review.state, id)
            assertEquals(FidelityRequirementState.VIOLATED, review.requirements.single { it.id == "verified-resource" }.state, id)
        }
    }

    @Test fun stateProhibitionCoversUpsertDeletionAndExecutionBeyondNamedMaintenanceCapabilities() = workspace { root ->
        for ((capability, requirement) in listOf("PROVISION" to "no-state-upsert", "DEPROVISION" to "no-state-delete", "RUNBOOK" to "no-state-execute")) {
            val proposal = tree("certificate-prohibitions")
            if (capability == "DEPROVISION") steps(proposal).addObject().put("id", "deletion-approval").put("capability", "APPROVE")
            val operation = steps(proposal).addObject().put("id", "invented-effect").put("capability", capability)
            if (capability == "DEPROVISION") {
                operation.putArray("requires").add("deletion-approval")
                operation.putObject("params").put("target", "edge.example.invalid")
            }
            if (capability == "RUNBOOK") operation.putObject("params").put("description", "Unrequested maintenance")
            val review = evaluate(root, proposal, tree("certificate-prohibitions", "requirements"))
            assertEquals(RequestFidelityState.VIOLATED, review.state, capability)
            assertEquals(FidelityRequirementState.VIOLATED, review.requirements.single { it.id == requirement }.state, capability)
        }
    }

    @Test fun addedBuildIsRejectedEvenWhenTheProviderClaimsNoProblems() = workspace { root ->
        val proposal = tree("deployment-prohibitions")
        steps(proposal).add(Json.mapper.readTree("""{"id":"invented-build","capability":"BUILD_IMAGE","params":{"image":"unrequested"}}"""))
        val review = evaluate(root, proposal, tree("deployment-prohibitions", "requirements"))
        assertEquals(RequestFidelityState.VIOLATED, review.state)
        for (id in listOf("no-image-build", "no-image-effect"))
            assertEquals(FidelityRequirementState.VIOLATED, review.requirements.single { it.id == id }.state)
    }

    @Test fun approvalMustPrecedeTheActualOperationInItsOwnWorkflow() = workspace { root ->
        val expected = tree("deployment-specified", "requirements")
        val late = tree("deployment-specified")
        val sequence = steps(late)
        (sequence[1] as ObjectNode).putArray("requires")
        (sequence[0] as ObjectNode).putArray("requires").add("deploy")
        val rejected = assertIs<CompilationResult.Rejected>(compile(root, late))
        assertTrue(rejected.rejection.diagnostics.any { it.code == "ENVIRONMENT_CLASSIFICATION_UNKNOWN" }, rejected.toString())
        // A non-sensitive target keeps the independent fidelity check reachable.
        (sequence[1].path("params") as ObjectNode).put("environment", "test")
        assertEquals(FidelityRequirementState.VIOLATED, evaluate(root, late, expected).requirements.single { it.id == "approval-first" }.state)
        val unrelated = tree("deployment-specified")
        val original = steps(unrelated)
        val approval = original.remove(0)
        (original[0] as ObjectNode).putArray("requires")
        val other = Json.mapper.createObjectNode().put("name", "unrelated").put("kind", "CUSTOM")
        other.putArray("steps").add(approval)
        (unrelated.path("response").path("normalizedIntent").path("workflows") as ArrayNode).add(other)
        assertIs<CompilationResult.Rejected>(compile(root, unrelated))
        (original[0].path("params") as ObjectNode).put("environment", "test")
        assertEquals(FidelityRequirementState.VIOLATED, evaluate(root, unrelated, expected).requirements.single { it.id == "approval-first" }.state)
    }

    @Test fun triggerKindsCheckExactRoutesToEachSelectedWorkflow() = workspace { root ->
        val candidate = tree("backup-specified")
        val request = "Capture manually, once per request."
        (candidate.path("request") as ObjectNode).put("userText", request)
        val packet = tree("backup-specified", "requirements").put("formatVersion", 8)
        (packet.path("request") as ObjectNode).put("userText", request)
        val check = packet.putArray("requirements").addObject().put("id", "launch").put("sourceQuote", "manually")
            .putObject("check").put("kind", "trigger-kinds")
        val expected = check.putArray("kinds").add("MANUAL")
        fun verify(state: RequestFidelityState) = assertEquals(state, evaluate(root, candidate, packet).state)
        val intent = candidate.path("response").path("normalizedIntent") as ObjectNode
        val routes = intent.putArray("triggers")
        verify(RequestFidelityState.VIOLATED)
        val manual = routes.addObject().put("id", "human").put("type", "MANUAL")
        manual.putArray("workflows").add("capture")
        verify(RequestFidelityState.REQUIREMENTS_SATISFIED)
        val timer = routes.addObject().put("id", "timer").put("type", "SCHEDULE")
        timer.putArray("workflows").add("capture")
        timer.putObject("schedule").put("kind", "CRON").put("expression", "0 5 * * *")
        verify(RequestFidelityState.VIOLATED)
        expected.insert(0, "SCHEDULE")
        verify(RequestFidelityState.REQUIREMENTS_SATISFIED)
        routes.remove(1)
        expected.remove(0)
        routes.add(manual.deepCopy().put("id", "extra"))
        verify(RequestFidelityState.VIOLATED)
        routes.remove(1)
        val other = (intent.path("workflows") as ArrayNode).addObject().put("name", "inspection").put("kind", "CUSTOM")
        other.putArray("steps").addObject().put("id", "inspect").put("capability", "VERIFY")
            .putObject("params").put("subject", "ledger")
        verify(RequestFidelityState.VIOLATED)
        check.put("workflow", "inspection")
        verify(RequestFidelityState.VIOLATED)
        check.put("workflow", "unknown")
        verify(RequestFidelityState.VIOLATED)
        check.put("workflow", "capture")
        verify(RequestFidelityState.REQUIREMENTS_SATISFIED)
        check.remove("workflow")
        (manual.path("workflows") as ArrayNode).add("inspection")
        verify(RequestFidelityState.REQUIREMENTS_SATISFIED)
    }

    @Test fun selectedProducerFieldRequiresTheExactResultAndOwner() = workspace { root ->
        val candidate = Json.mapper.readTree(File("conformance/runtime-allocation/database.proposal.json")) as ObjectNode
        val goal = "Test the manifest text from rendering the gateway chart."
        (candidate.path("request") as ObjectNode).put("userText", goal)
        val intent = candidate.path("response").path("normalizedIntent") as ObjectNode
        intent.putArray("systems").addObject().put("name", "charts").put("type", "helm").putObject("config")
        val body = (intent.path("workflows")[0] as ObjectNode).putArray("body")
        for (chart in listOf("gateway", "other")) {
            body.addObject().put("kind", "operation").put("id", chart).put("capability", "TRANSFORM").put("uses", "helm.template")
                .putObject("params").put("system", "charts").put("chart", chart)
        }
        val test = body.addObject().put("kind", "operation").put("id", "verify").put("capability", "TEST")
            .putObject("params").put("suite", "smoke")
        val criteria = tree("backup-specified", "requirements").put("formatVersion", 8)
        criteria.set<ObjectNode>("request", candidate.path("request"))
        val check = criteria.putArray("requirements").addObject().put("id", "manifest").put("sourceQuote", goal)
            .putObject("check").put("kind", "value-from").put("parameter", "target")
        check.putObject("producer").put("capability", "TRANSFORM").putObject("parameters").put("chart", "gateway")
        check.putObject("consumer").put("capability", "TEST")
        check.putArray("producerPath").add("text")
        fun assess(value: String, expected: RequestFidelityState) {
            test.put("target", value)
            assertEquals(expected, evaluate(root, candidate, criteria).state, value)
        }
        assess("ref:gateway.text", RequestFidelityState.REQUIREMENTS_SATISFIED)
        assess("ref:gateway.ok", RequestFidelityState.VIOLATED)
        assess("ref:other.text", RequestFidelityState.VIOLATED)
        assess("manifests.yaml", RequestFidelityState.VIOLATED)
        assess("ref:gateway", RequestFidelityState.VIOLATED)
        check.remove("producerPath")
        for (version in listOf(5, 8)) {
            criteria.put("formatVersion", version)
            assess("ref:gateway.text", RequestFidelityState.REVIEW_REQUIRED)
            assess("ref:gateway", RequestFidelityState.REQUIREMENTS_SATISFIED)
        }
    }

    @Test fun identifiersDoNotSubstituteForCanonicalCapabilityMeaning() = workspace { root ->
        val renamed = tree("deployment-specified")
        steps(renamed).forEach {
            val node = it as ObjectNode
            node.put("id", node.path("id").asText() + "-renamed")
            val dependencies = node.path("requires").map { it.asText() + "-renamed" }
            node.putArray("requires").also { values -> dependencies.forEach(values::add) }
        }
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, evaluate(root, renamed, tree("deployment-specified", "requirements")).state)
    }

    @Test fun dynamicValuesCannotPassAnExactLiteralRequirementFromTheirDefaults() = workspace { root ->
        val proposal = tree("deployment-specified")
        val intent = proposal.path("response").path("normalizedIntent") as ObjectNode
        intent.putArray("inputs").addObject().put("name", "image").put("type", "text").put("default", steps(proposal)[1].path("params").path("image").asText())
        (steps(proposal)[1].path("params") as ObjectNode).put("image", "ref:image")
        val review = evaluate(root, proposal, tree("deployment-specified", "requirements"))
        assertEquals(RequestFidelityState.REVIEW_REQUIRED, review.state)
        assertEquals(FidelityRequirementState.REVIEW_REQUIRED, review.requirements.single { it.id == "digest" }.state)
    }

    @Test fun provisionalExtractionCannotGrantAFidelityPass() = workspace { root ->
        val packet = tree("deployment-specified", "requirements").put("origin", "MODEL_EXTRACTED").put("confirmation", "PROVISIONAL").putNull("reviewerId")
        val review = evaluate(root, tree("deployment-specified"), packet)
        assertTrue(review.requirements.all { it.state == FidelityRequirementState.SATISFIED })
        assertEquals(RequestFidelityState.REVIEW_REQUIRED, review.state)
    }

    @Test fun capturedRequirementsCannotBeChangedByReplacingTheFile() = workspace { root ->
        val file = File(root, "requirements.json").apply { writeText(tree("deployment-specified", "requirements").toString()) }
        val captured = RequestRequirementsReader.read(file)
        file.writeText("{\"confirmation\":\"PROVISIONAL\"}")
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, RequestFidelityEvaluator.evaluate(captured, unit(root, tree("deployment-specified"))).state)
        assertEquals(64, captured.source.sha256.length)
    }

    @Test fun callerMutationOfCompiledRequestEvidenceCannotRebindTheOracle() = workspace { root ->
        val proposal = tree("deployment-specified")
        (proposal.path("request").path("context") as ObjectNode).putObject("knownSystems").put("one", "git").put("two", "standard")
        val compiled = unit(root, proposal)
        val packet = tree("deployment-specified", "requirements")
        packet.set<ObjectNode>("request", proposal.path("request").deepCopy<ObjectNode>())
        val file = File(root, "requirements.json").apply { writeText(packet.toString()) }
        val captured = RequestRequirementsReader.read(file)
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, RequestFidelityEvaluator.evaluate(captured, compiled).state)
        val systems = compiled.requireReviewedAiProposalEvidence().request.context.knownSystems
        (systems as MutableMap<String, String>)["one"] = "changed-after-compilation"
        assertFailsWith<IllegalArgumentException> { RequestFidelityEvaluator.evaluate(captured, compiled) }
    }

    @Test fun originalRequestContextAndModeMustMatchTheIndependentOracle() = workspace { root ->
        for (field in listOf("userText", "context", "mode")) {
            val proposal = tree("deployment-specified")
            val request = proposal.path("request") as ObjectNode
            when (field) {
                "userText" -> request.put(field, request.path(field).asText() + " Changed request.")
                "context" -> request.putObject(field).put("target", "jenkins")
                else -> request.put(field, "EXPLAIN")
            }
            val failure = assertFailsWith<RequestRequirementsException> { evaluate(root, proposal, tree("deployment-specified", "requirements")) }
            assertEquals("FIDELITY_REQUEST_MISMATCH", failure.code)
        }
    }

    @Test fun malformedRequirementsCannotSelfConfirmOrLeakAuthoredValues() = workspace { root ->
        val valid = tree("deployment-specified", "requirements").toString()
        val variants = listOf(
            valid.replaceFirst("{", "{\"formatVersion\":1,"), valid + "{}",
            valid.replace("\"formatVersion\":1", "\"formatVersion\":99"),
            valid.replace("\"CONFIRMED\"", "\"credential-do-not-echo\""),
            valid.replace("\"repository-test-oracle\"", "null"),
            valid.replace("\"capability-count\"", "\"arbitrary-check\""),
            valid.replace("\"minimum\":1", "\"minimum\":\"1\""),
            valid.replace("\"manual approval\"", "\"uncited text\""),
            valid.replace("\"requirements\":[", "\"requirements\":[null,"),
            valid.replace("\"selector\":{", "\"forgedPass\":true,\"selector\":{")
        )
        for (variant in variants) {
            val file = File(root, "malformed.json").apply { writeText(variant) }
            val failure = assertFailsWith<RequestRequirementsException> { RequestRequirementsReader.read(file) }
            assertFalse(failure.message.orEmpty().contains("credential-do-not-echo"))
        }
    }
}
