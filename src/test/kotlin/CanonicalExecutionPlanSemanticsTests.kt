// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.tests

import com.fasterxml.jackson.databind.JsonNode
import com.fasterxml.jackson.databind.node.ObjectNode
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import org.flowlang.cli.Json
import org.flowlang.conformance.CanonicalExecutionPlanKindConformanceOracle
import org.flowlang.effects.EffectDomain
import org.flowlang.effects.EffectOperation
import org.flowlang.conformance.JsonSchemaSmokeValidator
import org.flowlang.effects.ResourceOperandBinding
import org.flowlang.effects.SemanticEffect
import org.flowlang.planner.TryPlanNode
import org.flowlang.intent.StandardCapability
import org.flowlang.planner.CanonicalExecutionPlanSemanticsAuthority
import org.flowlang.planner.CanonicalPlanNodeKind
import org.flowlang.planner.ControlNode
import org.flowlang.planner.DataOpNode
import org.flowlang.planner.ExecutionPlan
import org.flowlang.planner.ExecutionPlanCanonicalizer
import org.flowlang.planner.TaskNode

class CanonicalExecutionPlanSemanticsTests {
    @Test
    fun executionPlanSchemaUsesExactlyTheClosedCanonicalNodeKindVocabulary() {
        val schema = Json.mapper.readTree(File("schemas/execution-plan.schema.json"))
        val schemaKinds = schema.path("\$defs").path("node").path("properties").path("kind").path("enum")
            .map { it.asText() }
            .toSet()
        val typedKinds = CanonicalPlanNodeKind.entries.map { it.wireValue }.toSet()

        assertEquals(typedKinds, schemaKinds)
    }

    @Test
    fun planViewsRetainTheirOwnNodeKindsAndShareTheResourceContract() {
        val schema = Json.mapper.readTree(File("schemas/execution-plan.schema.json"))
        val role = ResourceOperandBinding("item", "partition")
        val effect = SemanticEffect(EffectDomain.UNKNOWN, EffectOperation.UPDATE, "entry", resourceBinding = role)
        val task = TaskNode("a", module = "inventory", action = "move", target = "here",
            semanticCapability = "inventory:MOVE", effectModel = listOf(effect))
        val plan = ExecutionPlan("example", nodes = listOf(TryPlanNode("group", errorHandler = listOf(task))))
        val implementation = Json.mapper.valueToTree<JsonNode>(plan)
        val canonical = Json.mapper.valueToTree<JsonNode>(ExecutionPlanCanonicalizer.canonicalize(plan))
        for (view in listOf(implementation, canonical)) {
            JsonSchemaSmokeValidator.validate(view, schema)
            val nested = "/nodes/0/errorHandler/0"
            val otherKind = if (view.has("tasks")) "task" else "Task"
            val changed = view.deepCopy<JsonNode>()
            (changed.at(nested) as ObjectNode).put("kind", otherKind)
            assertFailsWith<IllegalArgumentException> { JsonSchemaSmokeValidator.validate(changed, schema) }
            val paths = if (view.has("tasks")) listOf(nested, "/tasks/0") else listOf(nested)
            for (path in paths) {
                val damaged = view.deepCopy<JsonNode>()
                val binding = damaged.at("$path/effectModel/0/resourceBinding") as ObjectNode
                assertEquals("item", binding.remove("parameter").asText())
                assertFailsWith<IllegalArgumentException> { JsonSchemaSmokeValidator.validate(damaged, schema) }
            }
        }
    }

    @Test
    fun semanticCapabilityOwnsTaskKind() {
        StandardCapability.entries.forEach { capability ->
            val expected = CanonicalExecutionPlanKindConformanceOracle.expectedTaskKind(capability.name)
            val actual = CanonicalExecutionPlanSemanticsAuthority.kindForSemanticCapability(capability.name).wireValue
            assertEquals(expected, actual, "Unexpected canonical task kind for ${capability.name}")
        }
    }

    @Test
    fun implementationLabelsCannotChangeAnyCanonicalTaskClassification() {
        val cases = linkedMapOf(
            StandardCapability.ROLLBACK to "rollback",
            StandardCapability.NOTIFY to "notification",
            StandardCapability.PACKAGE to "artifact",
            StandardCapability.SECRET_ROTATE to "secret",
            StandardCapability.BUILD to "task"
        )

        cases.forEach { (semanticCapability, expectedKind) ->
            val baseline = task(
                id = "baseline-${semanticCapability.name.lowercase()}",
                semanticCapability = semanticCapability.name,
                module = "standard",
                action = "execute",
                target = "local",
                requiredCapabilities = emptyList(),
                effectResource = "ordinary.resource"
            )
            val misleading = task(
                id = "misleading-${semanticCapability.name.lowercase()}",
                semanticCapability = semanticCapability.name,
                module = "notify-artifact-secret-provider",
                action = "rollback",
                target = "artifact-store",
                requiredCapabilities = listOf("secret.inject", "artifact.publish", "rollback.execute"),
                effectResource = "artifact.secret.rollback.notification"
            )

            val kinds = ExecutionPlanCanonicalizer.canonicalize(
                ExecutionPlan(
                    flowName = "label-invariance-${semanticCapability.name.lowercase()}",
                    nodes = listOf(baseline, misleading)
                )
            ).nodes.map { it.kind }

            assertEquals(
                listOf(expectedKind, expectedKind),
                kinds,
                "Implementation metadata changed canonical kind for ${semanticCapability.name}"
            )
        }
    }

    @Test
    fun implementationFolkloreCannotPromoteOrdinaryTask() {
        val task = task(
            id = "folklore",
            semanticCapability = StandardCapability.BUILD.name,
            module = "notify",
            action = "rollback",
            target = "artifact-store",
            requiredCapabilities = listOf("secret.read"),
            effectResource = "artifact.payload"
        )

        val canonical = ExecutionPlanCanonicalizer.canonicalize(
            ExecutionPlan(flowName = "folklore", nodes = listOf(task))
        )

        assertEquals("task", canonical.nodes.single().kind)
    }

    @Test
    fun absentOrUnknownSemanticCapabilityRemainsGenericTaskInBothIndependentBoundaries() {
        listOf(null, "NOT_A_STANDARD_CAPABILITY").forEach { capability ->
            assertEquals(
                "task",
                CanonicalExecutionPlanKindConformanceOracle.expectedTaskKind(capability)
            )
            assertEquals(
                CanonicalPlanNodeKind.TASK,
                CanonicalExecutionPlanSemanticsAuthority.kindForSemanticCapability(capability)
            )
        }
    }

    @Test
    fun legacyDataAndControlKindsAreClosedAndFailOnUnknownValues() {
        val valid = ExecutionPlanCanonicalizer.canonicalize(
            ExecutionPlan(
                flowName = "closed-kinds",
                nodes = listOf(
                    DataOpNode(id = "transform", kind = "Transform"),
                    DataOpNode(id = "validate", kind = "Validate"),
                    ControlNode(id = "expect", kind = "Expect")
                )
            )
        )
        assertEquals(listOf("transform", "validate", "expect"), valid.nodes.map { it.kind })

        assertFailsWith<IllegalStateException> {
            ExecutionPlanCanonicalizer.canonicalize(
                ExecutionPlan(flowName = "bad-data-kind", nodes = listOf(DataOpNode(id = "bad", kind = "ArtifactByName")))
            )
        }
        assertFailsWith<IllegalStateException> {
            ExecutionPlanCanonicalizer.canonicalize(
                ExecutionPlan(flowName = "bad-control-kind", nodes = listOf(ControlNode(id = "bad", kind = "NotifyByName")))
            )
        }
    }

    private fun task(
        id: String,
        semanticCapability: String?,
        module: String,
        action: String,
        target: String,
        requiredCapabilities: List<String>,
        effectResource: String
    ): TaskNode = TaskNode(
        id = id,
        module = module,
        action = action,
        target = target,
        semanticCapability = semanticCapability,
        requiredCapabilities = requiredCapabilities,
        effectModel = listOf(
            SemanticEffect(
                domain = EffectDomain.SOFTWARE_DELIVERY,
                operation = EffectOperation.EXECUTE,
                resource = effectResource,
                sourceCapability = semanticCapability
            )
        )
    )
}
