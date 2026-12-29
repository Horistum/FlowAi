// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.compiler.CanonicalConditionNode
import org.flowlang.compiler.CanonicalControlOperationNode
import org.flowlang.compiler.CanonicalDependencyEdge
import org.flowlang.compiler.CanonicalDependencyEvidence
import org.flowlang.compiler.CanonicalDependencyKind
import org.flowlang.compiler.CanonicalDependencyResolution
import org.flowlang.compiler.CanonicalNodeId
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.requireAccepted

class ResourceValueOriginsTests {
    private val fixture = ModuleResourceFixture(379)
    private val now = Instant.parse("2026-12-01T10:00:00Z")
    private fun address(scope: String) = """{scope: $scope, type: "${fixture.category}", key: "item"}"""

    @Test fun unsupportedComputationAndUnresolvedEdgesCannotBeReinterpretedAsPublicInputs() {
        val unit = fixture.compileSource("pointer", inputs = "region: text required",
            before = "set cached = region set pointer = ${address("cached")}").requireAccepted()
        val graph = unit.graph
        val task = graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val source = graph.nodes.filterIsInstance<CanonicalControlOperationNode>().single { it.detail == "cached = region" }
        val origins = ResourceValueOrigins(graph)
        assertTrue(origins.supports(source))
        assertEquals(listOf("region"), origins.componentInputs(task))
        for (invalid in listOf("true", "42", "region?.field", "region[0]", "merge(left, right)", "region + region",
            """{scope: region, key: "item"}""", """{scope: region, type: region, key: "item"}""")) {
            val changed = source.copy(detail = "cached = $invalid")
            val altered = ResourceValueOrigins(graph.copy(nodes = graph.nodes.map { if (it.id == source.id) changed else it }))
            assertFalse(altered.supports(changed), invalid)
            assertTrue(altered.componentInputs(task).isEmpty(), invalid)
        }
        val unresolved = CanonicalDependencyEdge(targetNodeId = source.id, kind = CanonicalDependencyKind.VALUE,
            channel = "region", evidence = CanonicalDependencyEvidence.DATA_REFERENCE,
            resolution = CanonicalDependencyResolution.UNRESOLVED)
        val ambiguous = unresolved.copy(resolution = CanonicalDependencyResolution.AMBIGUOUS,
            candidates = listOf(CanonicalNodeId("first"), CanonicalNodeId("second")))
        for (edge in listOf(unresolved, ambiguous)) {
            val altered = ResourceValueOrigins(graph.copy(dependencyEdges = graph.dependencyEdges + edge))
            assertFalse(altered.supports(source))
            assertTrue(altered.componentInputs(task).isEmpty())
        }
    }

    @Test fun independentChoicesComposeUnderRenamingAndReorderingWithoutRelyingOnTheRenderedNames() {
        for (tag in listOf(401, 502, 603, 704)) {
            val module = ModuleResourceFixture(tag)
            val components = listOf("axis$tag", "point$tag")
            val order = if (tag % 2 == 0) components else components.reversed()
            val source = order.joinToString("\n") { name ->
                val pair = listOf("a$name", "z$name")
                val branches = if (name == order.first()) pair else pair.reversed()
                """
                    if use$name { set ${branches[0]} = "first$name" }
                    else { set ${branches[1]} = "second$name" }
                    set $name = merge(${pair.joinToString(", ")})
                """
            }
            val pack = """set packet = {scope: ${components.first()}, type: "${module.category}", key: ${components.last()}}"""
            val unit = module.compileSource("packet",
                inputs = components.joinToString("\n") { "use$it: boolean required" },
                before = "$source $pack").requireAccepted()
            val graph = unit.graph
            val task = graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
            val guards = graph.nodes.filterIsInstance<CanonicalConditionNode>().associateBy { it.condition }
            val time = now.toString()
            val consumer = ObservedInvocation("consume", task.id.value, 1, time, time, ObservationStatus.SUCCEEDED)
            val inspector = ResourceInspector(graph, emptyList(), now)
            val operand = inspector.operand(task, module.input, emptyList(), inputType = "map")
            for (scope in 0..1) for (key in 0..1) {
                val choices = components.zip(listOf(scope, key)).toMap()
                val decisions = order.map { name ->
                    ObservedInvocation(name, guards.getValue("use$name").id.value, 1, time, time,
                        ObservationStatus.SUCCEEDED, branchIndex = choices.getValue(name))
                }
                val run = OperationRunObservation(2, "trace", "0".repeat(64), unit.graphDigest.value, "scan", "a".repeat(32),
                    graph.workflows.single().name, time, time, true, ObservationStatus.SUCCEEDED, sourceSha256 = "1".repeat(64),
                    sourceSizeBytes = 1, invocations = decisions + consumer)
                val trace = RunTraceReviewer(graph, run).verify()
                val expected = ResourceIdentity((if (scope == 0) "first" else "second") + components.first(),
                    module.category, (if (key == 0) "first" else "second") + components.last())
                assertEquals(ResourceOperand.Literal(expected), inspector.materialize(operand, consumer, trace))
                assertEquals("OUTCOME_INVOCATION_PATH", assertFailsWith<UnresolvedOutcome> {
                    RunTraceReviewer(graph, run.copy(invocations = decisions.reversed() + consumer)).verify()
                }.code)
            }
        }
    }

    @Test fun longAssignmentChainsNeedNeitherFakeTaskEventsNorBindingObservationsForLocals() {
        val prefix = buildString {
            appendLine("set ref0 = ${address("\"north\"")}")
            for (index in 1..96) appendLine("set ref$index = ref${index - 1}")
        }
        val unit = fixture.compileSource("ref96", before = prefix).requireAccepted()
        val graph = unit.graph
        val task = graph.nodes.filterIsInstance<CanonicalTaskNode>().single()
        val end = now.toString()
        val event = ObservedInvocation("action", task.id.value, 1, end, end, ObservationStatus.SUCCEEDED)
        val run = OperationRunObservation(2, "trace", "0".repeat(64), unit.graphDigest.value, "scan", "a".repeat(32),
            graph.workflows.single().name, end, end, true, ObservationStatus.SUCCEEDED, sourceSha256 = "1".repeat(64),
            sourceSizeBytes = 1, invocations = listOf(event))
        // The same literal in a local outside the verified path is insufficient.
        val workflow = graph.workflows.single()
        val missing = graph.copy(workflows = listOf(workflow.copy(rootNodeIds = workflow.rootNodeIds.drop(1))))
        assertEquals("OUTCOME_RESOURCE_VALUE_EDGE", assertFailsWith<UnresolvedOutcome> {
            RunTraceReviewer(missing, run).verify()
        }.code)
        val trace = RunTraceReviewer(graph, run).verify()
        val inspector = ResourceInspector(graph, emptyList(), now)
        val operand = inspector.operand(task, fixture.input, emptyList(), inputType = "map")
        assertEquals(ResourceOperand.Literal(fixture.upstream), inspector.materialize(operand, event, trace))
    }
}
