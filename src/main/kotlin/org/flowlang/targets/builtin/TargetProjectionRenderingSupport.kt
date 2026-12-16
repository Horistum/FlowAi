// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

import org.flowlang.generators.manifest.AdapterManifestLowering
import org.flowlang.generators.manifest.TargetProjectionIdentityChecks
import org.flowlang.generators.manifest.TargetInput
import org.flowlang.generators.manifest.TargetManifest
import org.flowlang.generators.manifest.TargetStep
import org.flowlang.projection.ProjectionBindingKind

/** Concrete adapters supply syntax; shared traversal never selects a platform. */
interface ProjectionValueSyntax {
    fun renderOpaque(name: String): String
    fun renderInput(name: String): String
    fun renderInputInterpolation(name: String): String = renderInput(name)
    fun mappingNote(name: String): String?
    fun structuredMappingNote(name: String): String? = null
}

/** Append an entire diagnostic as one physical comment line, including its keys and metadata. */
fun StringBuilder.appendProjectionComment(line: String) {
    appendLine(buildString {
        line.forEachIndexed { index, character ->
            when {
                character.isISOControl() || character == '\u2028' || character == '\u2029' -> append(' ')
                character == '\\' && line.getOrNull(index + 1) == 'u' -> append("[backslash]")
                else -> append(character)
            }
        }
    })
}

object TargetProjectionDiagnostics {
    fun append(
        syntax: ProjectionValueSyntax,
        step: TargetStep,
        inputs: List<TargetInput>,
        sb: StringBuilder,
        indent: String,
        prefix: String
    ) {
        val inputNames = inputs.map { it.name }.toSet()
        step.params.forEach { (key, value) ->
            sb.appendProjectionComment("$indent$prefix Flow param $key: ${TargetProjectionValue.render(syntax, value, inputNames)}")
            legacyOpaqueNames(value).forEach { name ->
                sb.appendProjectionComment("$indent$prefix projection requirement: opaque value $name for param $key as ${syntax.renderOpaque(name)}")
                sb.appendProjectionComment("$indent$prefix runtime environment reference for param $key: \"${TargetProjectionValue.runtimeEnvName(name)}\"")
                syntax.mappingNote(name)?.let { note -> sb.appendProjectionComment("$indent$prefix $note") }
                syntax.structuredMappingNote(name)?.lines()?.forEach { line ->
                    sb.appendProjectionComment("$indent$prefix $line")
                }
            }
        }
        step.rendererPayload?.bindings.orEmpty().forEach { (name, binding) ->
            sb.appendProjectionComment("$indent$prefix Flow binding $name: ${binding.kind}")
        }
    }

    fun opaqueNames(manifest: TargetManifest): List<String> = manifest.jobs
        .flatMap { job -> job.steps.flatMap { it.flatten() } }
        .flatMap { opaqueNames(it) }
        .distinct()

    fun opaqueNames(step: TargetStep): List<String> {
        val legacy = step.params.values.flatMap(::legacyOpaqueNames)
        val typed = step.rendererPayload?.bindings.orEmpty().values
            .filter { it.kind == ProjectionBindingKind.SECRET }
            .mapNotNull { it.name }
        return (legacy + typed).distinct()
    }

    private fun legacyOpaqueNames(value: String): List<String> = opaqueRefRegex.findAll(value)
        .map { it.groupValues[1] }.distinct().toList()
}

object TargetProjectionValue {
    fun render(syntax: ProjectionValueSyntax, value: String, inputNames: Set<String>): String {
        val opaqueRendered = opaqueRefRegex.replace(value) { match -> syntax.renderOpaque(match.groupValues[1]) }
        if (opaqueRendered in inputNames) return syntax.renderInput(opaqueRendered)
        return displayInterpolation.replace(opaqueRendered) { match ->
            val expression = match.groupValues[2].trim()
            when {
                match.groupValues[1].isNotEmpty() -> match.value.drop(1)
                expression in inputNames -> syntax.renderInputInterpolation(expression)
                else -> match.value
            }
        }
    }

    private val displayInterpolation = Regex("""(\\?)""" + Regex.escape("\${") + "([^}]+)}")

    fun runtimeEnvName(name: String): String = "$" + safeEnvName(name)
}

private val opaqueRefRegex = Regex("secret:([A-Za-z0-9_.-]+)")
fun safeEnvName(value: String): String = "FLOW_SECRET_" + value.uppercase()
    .replace(Regex("[^A-Z0-9_]+"), "_").trim('_').ifBlank { "OPAQUE" }
fun safeIdentifier(value: String): String = value.replace(Regex("[^A-Za-z0-9_-]+"), "_")
    .trim('_').ifBlank { "flow" }
fun yamlScalar(value: String): String = buildString {
    append('"')
    for (character in value) {
        when (character) {
            '"' -> append("\\\"")
            '\\' -> append("\\\\")
            '\n' -> append("\\n")
            '\r' -> append("\\r")
            '\t' -> append("\\t")
            else -> if (character.isISOControl() || character == '\u2028' || character == '\u2029') {
                append("\\u").append(character.code.toString(16).padStart(4, '0'))
            } else append(character)
        }
    }
    append('"')
}
fun TargetStep.flatten(): List<TargetStep> = listOf(this) + children.flatMap { it.flatten() }

/** Shared checks accept the concrete adapter's name projections rather than selecting a target by id. */
object TargetRenderingIdentityChecks {
    fun requireValid(manifest: TargetManifest, inputName: (String) -> String, payloadName: (String) -> String,
        secretNames: List<String> = TargetProjectionDiagnostics.opaqueNames(manifest)) {
        val checks = TargetProjectionIdentityChecks
        checks.requireNames("render.jobs", manifest.jobs.map { it.id }, AdapterManifestLowering::id)
        checks.requireNames("render.inputs", manifest.inputs.map { it.name }, inputName)
        checks.requireNames("render.secret-environment", secretNames, ::safeEnvName)
        manifest.jobs.forEach { job ->
            val steps = job.steps.flatMap { it.flatten() }
            checks.requireNames("render.jobs.${job.id}.steps", steps.map { it.id }, AdapterManifestLowering::id)
            steps.forEach { step ->
                checks.requireNames("render.steps.${step.id}.bindings", step.rendererPayload?.bindings.orEmpty().keys.toList(), payloadName)
            }
        }
    }
}
