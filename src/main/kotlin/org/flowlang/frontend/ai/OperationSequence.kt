// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.annotation.JsonInclude
import com.fasterxml.jackson.annotation.JsonSubTypes
import com.fasterxml.jackson.annotation.JsonTypeInfo
import org.flowlang.ast.BooleanLiteralNode
import org.flowlang.ast.NumberLiteralNode
import org.flowlang.ast.ReferenceNode
import org.flowlang.ast.StringLiteralNode
import org.flowlang.compiler.CanonicalTaskNode
import org.flowlang.compiler.CanonicalTriggerKind
import org.flowlang.compiler.CompilationUnit
import org.flowlang.intent.IntentBoolean
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.IntentNumber
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentValue
import org.flowlang.intent.IntentRef
import org.flowlang.intent.OperationCapability
import org.flowlang.intent.ModuleCapability
import org.flowlang.intent.operations
import org.flowlang.parser.ExpressionParser

/** The position belongs to the request. Provider-chosen step names cannot select an occurrence. */
data class OperationOccurrence(
    val position: Int,
    val capability: OperationCapability,
    val implementation: String,
    val action: String? = null,
    val inputs: Map<String, Any>,
    val valueFrom: Map<String, OperationInputSource> = emptyMap(),
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val regionPath: List<OperationRegion> = emptyList()
) : FidelityCheck

/** Disjoint wire shapes keep direct references byte-compatible with the earlier contracts. */
@JsonTypeInfo(use = JsonTypeInfo.Id.DEDUCTION)
@JsonSubTypes(JsonSubTypes.Type(OccurrenceOutput::class), JsonSubTypes.Type(JoinedOutput::class))
sealed interface OperationInputSource

data class OccurrenceOutput(val step: Int, val output: String) : OperationInputSource
data class JoinedOutput(val join: OutputPair) : OperationInputSource
data class OutputPair(val then: OccurrenceOutput, val otherwise: OccurrenceOutput)

/** A closed sequence. Repeated operations may have identical literals and different consumers. */
internal object OperationSequence {
    private val implementation = Regex("[A-Za-z][A-Za-z0-9_-]{0,79}")
    private val field = Regex("[A-Za-z_][A-Za-z0-9_]{0,63}")
    internal val placement = setOf("workloadEnvironment", "executionEnvironment")

    fun valid(op: OperationOccurrence): Boolean {
        if (op.capability is ModuleCapability &&
            (op.action == null || op.capability.name.substringBefore(':') != op.implementation)) return false
        val fields = op.inputs.keys + op.valueFrom.keys
        if (!implementation.matches(op.implementation) || op.action?.let { !implementation.matches(it) } == true ||
            fields.size > 64 || fields.size != op.inputs.size + op.valueFrom.size ||
            fields.any { !field.matches(it) || it.equals("system", true) } ||
            fields.map { it.lowercase() }.distinct().size != fields.size) return false
        fun earlier(ref: OccurrenceOutput) = ref.step in 1 until op.position && field.matches(ref.output)
        for ((key, ref) in op.valueFrom) {
            if (key in placement) return false
            when (ref) {
                is OccurrenceOutput -> if (!earlier(ref)) return false
                is JoinedOutput -> if (!earlier(ref.join.then) || !earlier(ref.join.otherwise)) return false
            }
        }
        return op.inputs.all { (key, value) ->
            (key !in placement || value is String && value.isNotBlank() && value == value.trim()) &&
                when (value) {
                    is String -> value.length in 1..1000 && value.none(Char::isISOControl) &&
                        !value.startsWith('$') && listOf("expr:", "ref:", "secret:").none { value.startsWith(it) }
                    is Int, is Boolean -> true
                    else -> false
                }
        }
    }

    fun validate(document: RequestRequirementsDocument) {
        require(document.request.mode == org.flowlang.ai.normalization.NormalizationMode.DRAFT)
        val rules = document.requirements
        require(rules.size in 1..256 && rules.distinctBy { it.id }.size == rules.size)
        val automatic = document.origin == RequirementOrigin.SOURCE_DECLARED
        require(!automatic || document.formatVersion == 9)
        if (!automatic) {
            require(document.origin == RequirementOrigin.REVIEWER_AUTHORED &&
                document.confirmation == RequirementConfirmation.CONFIRMED && !document.reviewerId.isNullOrBlank())
        }
        for (rule in rules) {
            require(rule.sourceQuote.isNotBlank() && rule.sourceQuote in document.request.userText)
            require(rule.id.matches(Regex("[a-z][a-z0-9-]{0,63}")))
            when (val item = rule.check) {
                is OperationOccurrence -> {
                    require(valid(item))
                    if (!automatic) require(item.action != null)
                }
                is ForbiddenCapability, is DisabledOption -> require(automatic)
                else -> error("Expected an operation occurrence")
            }
        }
        val operations = OperationEvidence.occurrences(document).map { requireNotNull(it.occurrence) }
        require(operations.isNotEmpty())
        val joins = operations.flatMap { it.valueFrom.values }.filterIsInstance<JoinedOutput>().toSet()
        require(joins.isNotEmpty() == (document.formatVersion == 11))
        if (document.formatVersion in 10..11) OperationRegions.validate(operations, joins.size)
    }

    private fun literal(source: String?, argument: IntentValue?, expected: IntentValue): Boolean {
        if (source == null || argument != expected) return false
        return when (val parsed = runCatching { ExpressionParser.parseSource(source) }.getOrNull()) {
            is BooleanLiteralNode -> expected is IntentBoolean && expected.value == parsed.value
            is StringLiteralNode -> expected is IntentString && expected.value == parsed.value
            is NumberLiteralNode -> expected is IntentNumber && expected.isInteger && parsed.isInteger && parsed.value == expected.value
            else -> false
        }
    }

    fun review(document: RequestRequirementsDocument, unit: CompilationUnit, intent: IntentDocument): List<String?> {
        val evidence = OperationEvidence.occurrences(document)
        val ops = evidence.map { requireNotNull(it.occurrence) }
        val graph = unit.graph
        val authored = intent.workflows.singleOrNull()?.operations().orEmpty().associateBy { it.id }
        val structured = document.formatVersion in 10..11
        val lineage = OperationJoins(unit)
        // V10 accepts region controls but never local SET or merge statements.
        val joins = lineage.takeIf { document.formatVersion == 11 }
        if (graph.workflows.size != 1 || graph.nodes.count { it is CanonicalTaskNode } != ops.size || authored.size != ops.size ||
            !structured && (graph.nodes.size != ops.size || graph.inputs.isNotEmpty()) ||
            graph.triggers.any { it.kind != CanonicalTriggerKind.MANUAL } || intent.systems.any { it.config.isNotEmpty() })
            return List(ops.size) { "FIDELITY_OPERATION_INVENTORY" }
        val plan = unit.canonicalPlan
        val nodes = if (structured) {
            OperationRegions.match(ops, graph.inputs, plan.nodes, joins)
                ?: return List(ops.size) { "FIDELITY_OPERATION_REGION" }
        } else plan.nodes
        if (nodes.size != ops.size || nodes.map { it.sourceId }.toSet() != authored.keys)
            return List(ops.size) { "FIDELITY_OPERATION_INVENTORY" }

        val unproved = lineage.invalidReceivers(ops, nodes, plan.dependencyRelations, authored)
        if (joins != null && unproved.isNotEmpty())
            return List(ops.size) { "FIDELITY_OPERATION_JOIN" }

        val bySource = nodes.mapIndexed { index, node -> node.sourceId to ops[index] }.toMap()
        return ops.mapIndexed { i, op ->
            val task = nodes[i]
            val step = authored.getValue(requireNotNull(task.sourceId))
            val exactOwner = op.capability is ModuleCapability || document.origin == RequirementOrigin.SOURCE_DECLARED && op.action != null
            if (task.semanticCapability != op.capability.name || step.capability != op.capability ||
                !op.implementation.equals(task.module, ignoreCase = !exactOwner) || task.action == null ||
                op.action != null && op.action != task.action || step.uses != "${task.module}.${task.action}")
                return@mapIndexed "FIDELITY_OPERATION_BINDING"
            if (structured && step.requires.any { id -> bySource[id]?.let { OperationRegions.covers(it, op) } != true })
                return@mapIndexed "FIDELITY_OPERATION_ORDER"
            if (i > 0 && ops[i - 1].regionPath == op.regionPath && nodes[i - 1].id !in task.dependencies)
                return@mapIndexed "FIDELITY_OPERATION_ORDER"
            val fields = op.inputs.keys + op.valueFrom.keys
            if (task.inputs.keys != fields || step.params.keys - "system" != fields ||
                evidence[i].literals.any { (name, value) -> !literal(task.inputs[name], step.params[name], value) })
                return@mapIndexed "FIDELITY_OPERATION_INPUT"
            for ((name, reference) in op.valueFrom) {
                if (reference is JoinedOutput) {
                    val binding = joins?.binding(reference.join)
                    if (binding == null || step.params[name] != IntentRef(listOf(binding)) ||
                        task.inputs[name] != binding) return@mapIndexed "FIDELITY_OPERATION_JOIN"
                    continue
                }
                check(reference is OccurrenceOutput)
                val producer = nodes[reference.step - 1]
                val result = producer.resultName ?: return@mapIndexed "FIDELITY_OPERATION_PRODUCER"
                val expression = runCatching { ExpressionParser.parseSource(task.inputs.getValue(name)) }.getOrNull()
                val path = listOf(result, reference.output)
                if (step.params[name] != IntentRef(path) || expression !is ReferenceNode || expression.safe ||
                    expression.scope != "auto" || expression.path != path) return@mapIndexed "FIDELITY_OPERATION_PRODUCER"
            }
            if (task.id !in unproved) null
            else if (op.valueFrom.isEmpty()) "FIDELITY_OPERATION_ORDER" else "FIDELITY_OPERATION_PRODUCER"
        }
    }
}
