// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import com.fasterxml.jackson.databind.node.NullNode
import org.flowlang.intent.*
import org.flowlang.standard.FlowStandardVersions

/** Preserve the established 2.0 artifact shape and publish structured Intent in its reloadable wire format. */
internal object CliIntentDocument {
    fun schema(version: String): String = when (version) {
        FlowStandardVersions.INTENT_VERSION -> "schemas/intent.schema.json"
        FlowStandardVersions.STRUCTURED_INTENT_VERSION -> "schemas/intent-v3.schema.json"
        FlowStandardVersions.RECOVERY_INTENT_VERSION -> "schemas/intent-v3.1.schema.json"
        else -> error("No published Intent schema for version '$version'.")
    }

    fun wire(intent: IntentDocument): Any {
        if (intent.intentVersion == FlowStandardVersions.INTENT_VERSION) return intent
        return structured(intent)
    }

    private fun structured(intent: IntentDocument): Map<String, Any?> = with(intent) {
        mapOf("intentVersion" to intentVersion, "kind" to kind, "name" to name, "description" to description,
            "inputs" to inputs.map { input -> mapOf("name" to input.name, "type" to input.type,
                "required" to input.required, "default" to input.default?.let(::literal)) },
            "systems" to systems.map { system -> mapOf("name" to system.name, "type" to system.type,
                "purpose" to system.purpose, "config" to fields(system.config)) },
            "triggers" to triggers.map { trigger -> mapOf("id" to trigger.id, "type" to trigger.type,
                "workflows" to trigger.workflows, "schedule" to trigger.schedule, "event" to trigger.event,
                "params" to fields(trigger.params)) },
            "workflows" to workflows.map { workflow ->
                mapOf("name" to workflow.name, "kind" to workflow.kind, "body" to requireNotNull(workflow.body).map(::statement))
            },
            "policies" to policies, "failure" to failure)
    }

    private fun fields(fields: Map<String, IntentValue>) = fields.mapValues { literal(it.value) }

    private fun literal(value: IntentValue): Any = when (value) {
        is IntentString -> value.value
        is IntentNumber -> if (value.isInteger) value.value.toLong() else value.value
        is IntentBoolean -> value.value
        is IntentNull -> NullNode.instance // An explicit JSON null differs from an absent field or default.
        is IntentSecretRef, is IntentRef, is IntentExpression -> requireNotNull(value.asTextOrNull())
        is IntentList -> value.items.map(::literal)
        is IntentObject -> value.fields.mapValues { literal(it.value) }
    }

    private fun step(step: IntentStep) = mapOf("id" to step.id, "capability" to step.capability,
        "description" to step.description, "uses" to step.uses, "params" to fields(step.params),
        "produces" to step.produces, "requires" to step.requires)

    private fun statement(node: IntentStatement): Map<String, Any?> = when (node) {
        is IntentOperation -> step(node.operation) + ("kind" to "operation")
        is IntentBranch -> mapOf("kind" to "branch", "id" to node.id, "when" to literal(node.condition),
            "then" to node.then.map(::statement), "otherwise" to node.otherwise.map(::statement))
        is IntentLocalValue -> mapOf("kind" to "value", "id" to node.id, "value" to literal(node.value))
        is IntentMerge -> mapOf("kind" to "merge", "id" to node.id, "sources" to node.sources.map(::literal))
        is IntentAttempt -> mapOf("kind" to "attempt", "id" to node.id, "body" to node.body.map(::statement),
            "onFailure" to node.onFailure.map(::statement), "disposition" to node.disposition.name.lowercase())
        is IntentRetry -> mapOf("kind" to "retry", "id" to node.id, "maxAttempts" to node.maxAttempts,
            "delaySeconds" to node.delaySeconds, "body" to node.body.map(::statement))
    }
}
