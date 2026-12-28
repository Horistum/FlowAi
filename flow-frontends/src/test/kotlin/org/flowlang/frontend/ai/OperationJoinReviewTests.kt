// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.io.File
import kotlin.test.*
import org.flowlang.cli.Json
import org.flowlang.compiler.CompilationResult
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.intent.*
import org.flowlang.modules.ModuleRegistry
import org.flowlang.planner.PlanDependencyEvidence
import org.flowlang.planner.PlanDependencyKind
import org.flowlang.planner.PlanDependencyRelation
import org.flowlang.planner.PlanDependencyResolution

class OperationJoinReviewTests {
    private val folder = File("conformance/operation-regions")
    private val review = RequestRequirementsReader.read(File(folder, "joined.requirements.json"))
    private val document = review.document()
    private val ops = document.requirements.map { it.check as OperationOccurrence }
    private val pair = (ops.last().valueFrom.getValue("body") as JoinedOutput).join
    @Test fun evidencePreservesRepeatedQuotesTypedValuesAndOccurrenceOwnership() {
        val quote = "測定 🌊 "
        val revised = document.copy(request = document.request.copy(userText = quote.repeat(3)),
            requirements = document.requirements.map { row ->
                val op = row.check as OperationOccurrence
                row.copy(sourceQuote = quote, check = op.copy(inputs = mapOf("scale" to 1, "full" to true, "unit" to "1")))
            })
        val captured = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(revised))
        val records = OperationEvidence.occurrences(captured)
        for ((i, record) in records.withIndex()) {
            assertEquals(11, record.version)
            assertEquals(RequirementOrigin.REVIEWER_AUTHORED, record.origin)
            assertEquals(i + 1, record.position)
            assertEquals(quote.length * i until quote.length * (i + 1), record.sourceRange)
            assertEquals(quote, captured.request.userText.substring(requireNotNull(record.sourceRange)))
            assertEquals(document.requirements[i].id, record.rule.id)
            assertEquals(ops[i].regionPath, record.occurrence?.regionPath)
            assertEquals(ops[i].valueFrom, record.occurrence?.valueFrom)
            assertEquals(org.flowlang.intent.IntentNumber(1.0, true), record.literals["scale"])
            assertEquals(org.flowlang.intent.IntentBoolean(true), record.literals["full"])
            assertEquals(org.flowlang.intent.IntentString("1"), record.literals["unit"])
        }
        val truncated = revised.copy(request = revised.request.copy(userText = quote.repeat(2)))
        assertFailsWith<RequestRequirementsException> {
            RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(truncated))
        }
    }


    private fun read(steps: List<OperationOccurrence> = ops, version: Int = 11): RequestRequirementsDocument {
        val edited = document.copy(formatVersion = version,
            requirements = document.requirements.mapIndexed { i, row -> row.copy(check = steps[i]) })
        return RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(edited))
    }

    @Test fun explicitPairsAreBoundToOneCompletedDecisionAndItsParent() {
        assertEquals(document, read())
        for (version in 9..10) assertFailsWith<RequestRequirementsException> { read(version = version) }
        val (left, right, consumer) = ops
        fun changed(ref: OperationInputSource) = consumer.copy(valueFrom = mapOf("body" to ref))
        val parent = ConditionArm(1, "then", "outer")
        val nested = ops.map { it.copy(regionPath = listOf(parent) + it.regionPath) }
        assertEquals(nested, read(nested).requirements.map { it.check })
        val later = consumer.copy(regionPath = listOf(ConditionArm(2, "then", "later")))
        read(listOf(left, right, later))
        for (invalid in listOf(
            nested.take(2) + consumer,
            listOf(left, right, consumer.copy(regionPath = right.regionPath)),
            listOf(left, right, changed(pair.then)),
            listOf(left, right, changed(JoinedOutput(OutputPair(pair.otherwise, pair.then)))),
            listOf(left, right, changed(JoinedOutput(pair.copy(otherwise = pair.then)))),
            listOf(left, right, changed(JoinedOutput(pair.copy(then = OccurrenceOutput(0, "name"))))),
            listOf(left, right, changed(JoinedOutput(pair.copy(then = OccurrenceOutput(1, "value.hidden"))))),
            listOf(left, right, consumer.copy(inputs = consumer.inputs + ("Body" to "override"))),
            listOf(left, right, consumer.copy(valueFrom = emptyMap())),
            listOf(left, right.copy(regionPath = listOf(ConditionArm(2, "then", "another"))), consumer)
        )) assertFailsWith<RequestRequirementsException> { read(invalid) }
    }

    private val compiler by lazy {
        ReviewedAiProposalFrontend(FrontendCompilerComposition.compiler(ModuleRegistry.fromDirectory(File("modules"))))
    }

    private fun compile() = assertIs<CompilationResult.Accepted>(compiler.compile(
        ExternalAiProposalReader.read(File(folder, "joined.proposal.json")).proposal)).unit

    @Test fun agreementOnAnUndeclaredOrIncompatibleFieldCannotEstablishAValueEdge() {
        val root = kotlin.io.path.createTempDirectory("signature-review").toFile()
        try {
            val proposal = File(root, "proposal.json")
            val criteria = File(root, "review.json")
            val original = File(folder, "joined.proposal.json").readText()
            for ((left, right, receiver) in listOf(
                Triple("absent", "absent", "body"), Triple("code", "json", "body"),
                Triple("json", "json", "headers")
            )) {
                proposal.writeText(original.replace("ref:primary.json", "ref:primary.$left")
                    .replace("ref:reserve.json", "ref:reserve.$right")
                    .replace("\"body\": \"ref:selected\"", "\"$receiver\": \"ref:selected\""))
                val joined = JoinedOutput(OutputPair(pair.then.copy(output = left), pair.otherwise.copy(output = right)))
                val changed = ops.last().copy(valueFrom = mapOf(receiver to joined))
                Json.mapper.writeValue(criteria, read(ops.dropLast(1) + changed))
                val candidate = compiler.compile(ExternalAiProposalReader.read(proposal).proposal)
                val unit = assertIs<CompilationResult.Accepted>(candidate).unit
                val result = RequestFidelityEvaluator.evaluate(RequestRequirementsReader.read(criteria), unit)
                assertEquals(RequestFidelityState.VIOLATED, result.state)
                assertTrue(result.requirements.all { it.code == "FIDELITY_OPERATION_JOIN" })
            }
        } finally { root.deleteRecursively() }
    }

    @Test fun aDirectReadAfterAJoinNeedsItsOwnDataAndOrderingEvidenceEvenWithExplicitOrdering() {
        val proposal = ExternalAiProposalReader.read(File(folder, "joined.proposal.json")).proposal
        val intent = proposal.response.normalizedIntent
        val workflow = intent.workflows.single()
        val copy = IntentOperation(IntentStep("copyEntry", StandardCapability.CALL_API, uses = "rest.call",
            requires = listOf("recordEntry"), params = mapOf("system" to IntentString("service"),
                "method" to IntentString("POST"), "path" to IntentString("/copy"),
                "body" to IntentRef(listOf("recordEntry", "json")))))
        val extended = workflow.copy(body = requireNotNull(workflow.body) + copy)
        val quote = " Then post the ledger response JSON to /copy."
        val request = proposal.request.copy(userText = proposal.request.userText + quote)
        val candidate = proposal.copy(request = request, response = proposal.response.copy(
            normalizedIntent = intent.copy(workflows = listOf(extended))))
        val unit = assertIs<CompilationResult.Accepted>(compiler.compile(candidate)).unit
        val calls = ops + ops.last().copy(position = 4, inputs = mapOf("method" to "POST", "path" to "/copy"),
            valueFrom = mapOf("body" to OccurrenceOutput(3, "json")))
        val criteria = document.copy(request = request,
            requirements = document.requirements + RequestRequirement("copy", quote, calls.last()))
        val decoded = RequestRequirementsReader.decode(Json.mapper.writeValueAsBytes(criteria))
        assertEquals(List(calls.size) { null }, OperationSequence.review(decoded, unit, candidate.response.normalizedIntent))
        val plan = unit.canonicalPlan
        val edges = plan.dependencyRelations
        val direct = edges.filter { it.targetNodeId == plan.nodes.last().id }
        assertEquals(3, direct.size)
        assertEquals(1, direct.count { it.evidence == PlanDependencyEvidence.DECLARED_ORDERING })
        fun accepts(relations: List<PlanDependencyRelation>): Boolean {
            val joins = OperationJoins(unit)
            val tasks = OperationRegions.match(calls, unit.graph.inputs, plan.nodes, joins) ?: return false
            return joins.invalidReceivers(calls, tasks, relations, extended.operations().associateBy { it.id }).isEmpty()
        }
        assertTrue(accepts(edges.reversed()))
        for (edge in direct) {
            val rest = edges - edge
            assertFalse(accepts(rest))
            assertFalse(accepts(edges + edge))
            assertFalse(accepts(rest + edge.copy(path = edge.path.reversed())))
            assertFalse(accepts(rest + edge.copy(resolution = PlanDependencyResolution.AMBIGUOUS)))
            assertFalse(accepts(rest + edge.copy(evidenceReference = "another.field")))
        }
    }

    @Test fun everyLocalRelationNeedsAnExactWitnessAndOrderingAloneNeverProvesARead() {
        val unit = compile()
        assertEquals(RequestFidelityState.REQUIREMENTS_SATISFIED, RequestFidelityEvaluator.evaluate(review, unit).state)
        val plan = unit.canonicalPlan
        val edges = plan.dependencyRelations
        assertEquals(5, edges.count { it.kind == PlanDependencyKind.VALUE })
        fun accepts(candidate: org.flowlang.planner.CanonicalExecutionPlan): Boolean {
            val joins = OperationJoins(unit)
            val tasks = OperationRegions.match(ops, unit.graph.inputs, candidate.nodes, joins) ?: return false
            val authored = unit.requireReviewedAiProposalEvidence().intent.workflows.single().operations().associateBy { it.id }
            return joins.invalidReceivers(ops, tasks, candidate.dependencyRelations, authored).isEmpty()
        }
        assertTrue(accepts(plan.copy(dependencyRelations = edges.reversed())))
        for (edge in edges) {
            val rest = edges - edge
            assertFalse(accepts(plan.copy(dependencyRelations = rest)))
            assertFalse(accepts(plan.copy(dependencyRelations = edges + edge)))
            assertFalse(accepts(plan.copy(dependencyRelations = rest + edge.copy(channel = "elsewhere"))))
            assertFalse(accepts(plan.copy(dependencyRelations =
                rest + edge.copy(resolution = PlanDependencyResolution.UNRESOLVED))))
        }
        val (branch, merge, consumer) = plan.nodes
        val alias = branch.then.last()
        for (nodes in listOf(
            listOf(branch.copy(then = branch.then.reversed()), merge, consumer),
            listOf(branch.copy(then = branch.then + alias.copy(id = "extra", detail = "unused = primary.json")), merge, consumer),
            listOf(branch, consumer, merge),
            listOf(branch, merge, consumer.copy(dependencies = emptyList())),
            listOf(branch, merge, consumer.copy(inputs = consumer.inputs + ("body" to "primaryField"))),
            listOf(branch, merge.copy(detail = "selected = merge(reserveField, primaryField)"), consumer)
        )) assertFalse(accepts(plan.copy(nodes = nodes)))
    }
}
