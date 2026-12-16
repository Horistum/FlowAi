// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

import org.flowlang.ast.ReferenceNode
import org.flowlang.ast.StringLiteralNode
import org.flowlang.generators.manifest.TargetMappingNote
import org.flowlang.generators.manifest.TargetMaterialization
import org.flowlang.generators.manifest.TargetStep
import org.flowlang.parser.ExpressionParser

/** Native data contracts are scoped to successful, preceding operations in the same lexical block. */
internal object JenkinsDataValueScope {
    data class Bindings(val arguments: Map<String, Map<String, String>>, val producers: Map<String, String>)
    private data class Analysis(val steps: List<TargetStep>, val bindings: Bindings, val errors: List<String>)
    private val fields = mapOf("helm-template" to setOf("chart", "values", "namespace"),
        "test-job" to setOf("suite", "target"), "notification-job" to setOf("channel", "subject", "body"))

    fun reconcile(steps: List<TargetStep>, inputs: Set<String>) = analyze(steps, inputs).steps

    fun requireBound(steps: List<TargetStep>, inputs: Set<String>): Bindings {
        val result = analyze(steps, inputs)
        require(result.errors.isEmpty()) { result.errors.joinToString("; ") }
        return result.bindings
    }

    private fun analyze(steps: List<TargetStep>, inputs: Set<String>): Analysis {
        val arguments = linkedMapOf<String, Map<String, String>>()
        val producers = linkedMapOf<String, String>()
        val errors = mutableListOf<String>()
        val reserved = inputs + steps.flatMap { it.flatten() }.flatMap {
            listOfNotNull(it.params["item"], it.metadata["workflowFailureErrorBinding"])
        }
        var index = 0
        fun variable(): String {
            var name: String
            do { name = "flowNativeText${++index}" } while (name in reserved)
            return name
        }
        fun visit(block: List<TargetStep>, roots: Set<String>, inherited: Map<List<String>, String>): List<TargetStep> {
            val available = inherited.toMutableMap()
            val declared = mutableSetOf<String>()
            return block.map { original ->
                val payload = original.rendererPayload
                val keys = payload?.takeIf { it.kind == JenkinsProjectionPayloadKinds.JENKINS_STEP }?.reference?.let(fields::get)
                var error: String? = null
                if (keys != null) {
                    val parsed = runCatching {
                        keys.associateWith { key ->
                            val source = requireNotNull(payload.bindings[key]?.value) { "Missing native input '$key'." }
                            when (val expression = ExpressionParser.parseSource(source)) {
                                is StringLiteralNode -> {
                                    val value = expression.value
                                    if (key in setOf("chart", "suite", "channel"))
                                        require(value.isNotBlank()) { "Native input '$key' must not be blank." }
                                    if (payload.reference == "helm-template" && key in setOf("chart", "values") && value.isNotEmpty())
                                        ImageBuildProjectionValues.requireLiteralWorkspacePath(value, "Helm $key")
                                    groovyString(value)
                                }
                                is ReferenceNode -> {
                                    require(!expression.safe && payload.reference == "test-job" && key == "target") {
                                        "Only the test input accepts a native produced text value."
                                    }
                                    requireNotNull(available[expression.path]) { "No visible native text result '${expression.path.joinToString(".")}'." }
                                }
                                else -> error("Native input '$key' requires a literal or an explicitly supported result.")
                            }
                        }
                    }
                    parsed.onSuccess { arguments[original.id] = it }.onFailure {
                        error = "Jenkins native data for '${original.id}': ${it.message}"
                    }
                }
                // A try body and its handler never share values established inside either arm.
                val transformed = if (original.type == "try") original.children.map { child ->
                    val locals = if (child.type == "error-handler")
                        original.metadata["workflowFailureErrorBinding"]?.let(::setOf).orEmpty() else emptySet()
                    visit(listOf(child), roots + locals, available.filterKeys { it.first() !in locals }).single()
                } else {
                    val locals = if (original.type == "loop") original.params["item"]?.let(::setOf).orEmpty() else emptySet()
                    visit(original.children, roots + locals, available.filterKeys { it.first() !in locals })
                }
                original.metadata["resultName"]?.let { alias ->
                    require(alias.isNotBlank() && alias !in roots && declared.add(alias)) { "Conflicting Jenkins result alias '$alias'." }
                    available.keys.removeAll { it.first() == alias }
                    if (error == null && payload?.reference == "helm-template" && keys != null &&
                        original.type == "action" && original.module == "helm" && original.action == "template" &&
                        original.children.isEmpty()) {
                        val name = variable()
                        producers[original.id] = name
                        available[listOf(alias, "text")] = name
                    }
                }
                val step = original.copy(children = transformed)
                val failure = error
                if (failure == null) step else {
                    errors += failure
                    step.copy(materialization = TargetMaterialization.adapterRequired(step.materialization.capability,
                        failure, requirements = mapOf("nativeDataBinding" to "required")), rendererPayload = null,
                        mappingNotes = step.mappingNotes + TargetMappingNote("warning", "jenkins", step.id,
                            "operation.value-binding", failure))
                }
            }
        }
        val transformed = visit(steps, inputs, emptyMap())
        return Analysis(transformed, Bindings(arguments, producers), errors)
    }
}
