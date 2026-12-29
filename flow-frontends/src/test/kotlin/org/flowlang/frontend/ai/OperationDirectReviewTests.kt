// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.io.File
import kotlin.test.*
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.cli.Json
import org.flowlang.compiler.CompilationResult
import org.flowlang.compiler.CompilationUnit
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.intent.*
import org.flowlang.modules.ModuleRegistry
import org.flowlang.planner.PlanDependencyKind
import org.flowlang.planner.PlanDependencyResolution

class OperationDirectReviewTests {
    private val fixture = ExternalAiProposalReader.read(File("examples/proposals/accepted.json")).proposal

    private class Trial(val unit: CompilationUnit, val criteria: RequestRequirementsDocument) {
        val intent = unit.requireReviewedAiProposalEvidence().intent
        val issues = OperationSequence.review(criteria, unit, intent)
    }

    private fun compile(version: Int, output: String = "type: boolean, required: true",
                        input: String = "type: boolean, required: true", source: String = "east",
                        extraLocal: Boolean = false): Trial {
        val modules = ModuleRegistry.fromDescriptors(listOf("""
            kind: FlowModule
            name: relay
            version: "1.0"
            description: Relay
            systemTypes:
              relay: {input: {}}
            actions:
              inspect:
                kind: action
                implements: [VERIFY]
                targetTypes: [relay]
                input: {site: {type: text, required: true}}
                output: {ok: {$output}}
                effects: {reads: [relay.state]}
                safety: {destructive: false}
              send:
                kind: action
                implements: [NOTIFY]
                targetTypes: [relay]
                input: {receipt: {$input}}
                output: {sent: {type: boolean}}
                effects: {writes: [relay.log]}
                safety: {destructive: false}
        """.trimIndent()))
        val structured = version == 10
        val quotes = listOf(if (structured) "If open, inspect West. " else "Inspect West. ",
            "Then inspect East. ", "Send the result of the second inspection.")
        val request = AiIntentRequest(quotes.joinToString(""))
        val path = if (structured) listOf(ConditionArm(1, "then", "open")) else emptyList()
        val calls = listOf(
            OperationOccurrence(1, StandardCapability.VERIFY, "relay", "inspect", mapOf("site" to "West"), regionPath = path),
            OperationOccurrence(2, StandardCapability.VERIFY, "relay", "inspect", mapOf("site" to "East"), regionPath = path),
            OperationOccurrence(3, StandardCapability.NOTIFY, "relay", "send", emptyMap(),
                mapOf("receipt" to OccurrenceOutput(2, "ok")), path))
        val criteria = RequestRequirementsDocument(version, request, RequirementOrigin.REVIEWER_AUTHORED,
            RequirementConfirmation.CONFIRMED, "observer", calls.mapIndexed { i, op ->
                RequestRequirement("call-$i", quotes[i], op)
            })
        val system = mapOf("system" to IntentString("station"))
        val steps = listOf(
            IntentStep("west", StandardCapability.VERIFY, uses = "relay.inspect",
                params = system + ("site" to IntentString("West"))),
            IntentStep("east", StandardCapability.VERIFY, uses = "relay.inspect", requires = listOf("west"),
                params = system + ("site" to IntentString("East"))),
            IntentStep("report", StandardCapability.NOTIFY, uses = "relay.send", requires = listOf("east"),
                params = system + ("receipt" to IntentRef(listOf(source, "ok")))))
        val flow = if (structured) {
            val body = steps.map(::IntentOperation) + if (extraLocal)
                listOf(IntentLocalValue("unused", IntentRef(listOf("east", "ok")))) else emptyList()
            IntentWorkflow("main", IntentWorkflowKind.CUSTOM,
                body = listOf(IntentBranch("gate", IntentRef(listOf("open")), body)))
        } else IntentWorkflow("main", IntentWorkflowKind.CUSTOM, steps)
        val intent = IntentDocument(intentVersion = if (structured) "3.1" else "2.0", name = "read",
            inputs = if (structured) listOf(IntentInput("open", "boolean", required = true)) else emptyList(),
            systems = listOf(IntentSystem("station", "relay")), workflows = listOf(flow))
        val proposal = fixture.copy(request = request, response = fixture.response.copy(normalizedIntent = intent))
        val result = ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(modules)).compile(proposal)
        val unit = assertIs<CompilationResult.Accepted>(result, result.toString()).unit
        return Trial(unit, RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(criteria)))
    }

    @Test fun directReadsRequireAConcretePublicOutputAndAGuaranteeForRequiredInputs() {
        for (version in 9..10) {
            for (output in listOf("type: boolean", "type: any, required: true", "type: boolean, sensitive: true, required: true")) {
                assertEquals(listOf(null, null, "FIDELITY_OPERATION_PRODUCER"), compile(version, output).issues, output)
            }
            assertEquals(listOf(null, null, null), compile(version, output = "type: boolean", input = "type: any").issues)
            assertEquals(listOf(null, null, "FIDELITY_OPERATION_PRODUCER"), compile(version, source = "west").issues)
        }
        assertEquals(List(3) { "FIDELITY_OPERATION_REGION" }, compile(10, extraLocal = true).issues)
    }

    @Test fun explicitOrderAndDataReferencesNeedIndependentResolvedRelations() {
        for (version in 9..10) {
            val trial = compile(version)
            assertEquals(listOf(null, null, null), trial.issues)
            val plan = trial.unit.canonicalPlan
            val tasks = if (version == 10) plan.nodes.single().then else plan.nodes
            val calls = trial.criteria.requirements.map { it.check as OperationOccurrence }
            val authored = trial.intent.workflows.single().operations().associateBy { it.id }
            val edges = plan.dependencyRelations
            assertEquals(1, edges.count { it.kind == PlanDependencyKind.VALUE })
            assertEquals(3, edges.count { it.kind == PlanDependencyKind.ORDERING })
            for (edge in edges) {
                val rest = edges - edge
                for (changed in listOf(rest, edges + edge, rest + edge.copy(channel = "elsewhere"),
                        rest + edge.copy(resolution = PlanDependencyResolution.AMBIGUOUS))) {
                    val invalid = OperationJoins(trial.unit).invalidReceivers(calls, tasks, changed, authored)
                    assertEquals(setOf(edge.targetNodeId), invalid)
                }
            }
        }
    }
}
