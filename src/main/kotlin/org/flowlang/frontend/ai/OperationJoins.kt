// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.compiler.CompilationUnit
import org.flowlang.intent.IntentStep
import org.flowlang.modules.SchemaType
import org.flowlang.planner.CanonicalPlanNode
import org.flowlang.planner.PlanDependencyEvidence
import org.flowlang.planner.PlanDependencyKind
import org.flowlang.planner.PlanDependencyRelation

/**
 * Direct and joined reads share the same signature and dependency checks. For an explicit
 * pair, discover local bindings from the authorized consumer and compiler merge, independent
 * of generated names and of the ordering of independent pairs.
 */
internal class OperationJoins(private val unit: CompilationUnit) {
    private data class Assignment(
        val id: String, val expression: String, val path: List<OperationRegion>, val preceding: Int
    )

    private val merges = unit.graph.valueMerges.groupBy { it.resultBinding }
    private val locals = mutableMapOf<String, Assignment>()
    private val projections = mutableSetOf<String>()
    private val bindings = mutableMapOf<OutputPair, String>()
    // A reference to two fields of one producer shares one pair of graph edges.
    // An explicit ordering constraint on that producer is independent of the read.
    private val expected = mutableSetOf<PlanDependencyRelation>()

    fun binding(pair: OutputPair): String? = bindings[pair]

    enum class Local { MERGE, PROJECTION }

    fun record(node: CanonicalPlanNode, path: List<OperationRegion>, preceding: Int): Local? {
        val detail = node.detail ?: return null
        val name = detail.substringBefore(" = ")
        val expression = detail.substringAfter(" = ", "")
        if (expression.isEmpty() || name in locals || node.dependencies.isNotEmpty()) return null
        locals[name] = Assignment(node.id, expression, path, preceding)
        return if (name in merges) Local.MERGE else Local.PROJECTION
    }

    private fun link(source: String, target: String, channel: String, merge: String? = null,
                     consumer: CanonicalPlanNode? = null) {
        val origin = merge?.let { "flow.merge:$it:$channel" }
        val value = consumer?.let { "${it.module}.${it.action}.params.$channel" } ?: origin
        val order = PlanDependencyRelation(source, target, PlanDependencyKind.ORDERING,
            evidence = PlanDependencyEvidence.DATA_REFERENCE, path = listOf(source, target), evidenceReference = origin)
        expected += order
        expected += order.copy(kind = PlanDependencyKind.VALUE, channel = channel, evidenceReference = value)
    }

    private fun verifyPair(pair: OutputPair, name: String, ops: List<OperationOccurrence>,
                           tasks: List<CanonicalPlanNode>): Boolean {
        val merge = merges[name]?.singleOrNull() ?: return false
        val result = locals[name] ?: return false
        val arm = ops[pair.then.step - 1].regionPath
        if (result.path != arm.dropLast(1) || result.preceding != arm.last().node || merge.inputs.size != 2)
            return false

        val sources = listOf(pair.then, pair.otherwise).map { ref ->
            val producer = tasks[ref.step - 1]
            val root = producer.resultName ?: return false
            val path = ops[ref.step - 1].regionPath
            // A VALUE edge identifies the root only. Verify the complete field on the local SET.
            val input = merge.inputs.singleOrNull { input ->
                val projection = locals[input.binding]
                projection != null && projection.path == path && projection.expression == "$root.${ref.output}"
            } ?: return false
            if (input.binding in merges || !projections.add(input.binding)) return false
            val alias = locals.getValue(input.binding)
            link(producer.id, alias.id, root)
            link(alias.id, result.id, input.binding, merge = name)
            input.binding
        }
        return result.expression == "merge(${sources.joinToString(", ")})"
    }

    /** A local assignment can erase the type of its expression. Recover it from the
     * bound action signatures, independently of both the proposal and the reviewer. */
    private fun compatible(tasks: List<CanonicalPlanNode>, consumer: CanonicalPlanNode,
                           field: String, reference: OperationInputSource): Boolean {
        val input = unit.inputField(consumer.module ?: return false, consumer.action ?: return false, field)
            ?: return false
        if (input.sensitive || input.type == SchemaType.SECRET) return false
        val sources = when (reference) {
            is OccurrenceOutput -> listOf(reference)
            is JoinedOutput -> listOf(reference.join.then, reference.join.otherwise)
        }
        val types = sources.map { ref ->
            val producer = tasks.getOrNull(ref.step - 1) ?: return false
            val output = unit.outputField(producer.module ?: return false, producer.action ?: return false, ref.output)
                ?: return false
            if (output.sensitive || output.type == SchemaType.SECRET || output.type == SchemaType.ANY ||
                input.required && !output.required) return false
            output.type
        }
        val type = types.distinct().singleOrNull() ?: return false
        return input.type == SchemaType.ANY || input.type == type
    }

    private fun registerPair(pair: OutputPair, name: String, ops: List<OperationOccurrence>,
                             tasks: List<CanonicalPlanNode>): String? {
        val prior = bindings.putIfAbsent(pair, name)
        if (prior == null) {
            if (!verifyPair(pair, name, ops, tasks)) return null
        } else if (prior != name) return null
        return locals[name]?.id
    }

    /** Return the receivers whose evidence is missing or inconsistent. Unowned edges and
     * malformed local inventories invalidate the entire graph, even without a named receiver. */
    fun invalidReceivers(ops: List<OperationOccurrence>, tasks: List<CanonicalPlanNode>,
                         relations: List<PlanDependencyRelation>, authored: Map<String, IntentStep>): Set<String> {
        val positions = tasks.mapIndexed { i, task -> task.sourceId to i }.toMap()
        val taskIds = tasks.map { it.id }.toSet()
        val invalid = mutableSetOf<String>()
        val localIds = locals.values.map { it.id }.toSet()
        if (localIds.size != locals.size || tasks.any { it.resultName in locals }) return taskIds
        for ((i, op) in ops.withIndex()) {
            val task = tasks[i]
            val prerequisites = mutableSetOf<String>()
            val step = authored[task.sourceId] ?: return taskIds
            for (id in step.requires) {
                val index = positions[id] ?: return taskIds
                if (!OperationRegions.covers(ops[index], op)) invalid += task.id
                val source = tasks[index].id
                prerequisites += source
                expected += PlanDependencyRelation(source, task.id, PlanDependencyKind.ORDERING,
                    evidence = PlanDependencyEvidence.DECLARED_ORDERING, path = listOf(source, task.id))
            }
            for ((field, ref) in op.valueFrom) {
                if (!compatible(tasks, task, field, ref)) invalid += task.id
                val (source, channel) = when (ref) {
                    is OccurrenceOutput -> {
                        if (!OperationRegions.covers(ops[ref.step - 1], op)) invalid += task.id
                        val producer = tasks[ref.step - 1]
                        producer.id to (producer.resultName ?: return taskIds)
                    }
                    is JoinedOutput -> {
                        val name = task.inputs[field] ?: return taskIds
                        val merge = registerPair(ref.join, name, ops, tasks) ?: return taskIds
                        merge to name
                    }
                }
                prerequisites += source
                link(source, task.id, channel, consumer = task)
            }
            if (task.dependencies.size != prerequisites.size || task.dependencies.toSet() != prerequisites) invalid += task.id
        }
        if (bindings.values.toSet() != merges.keys || bindings.size != merges.size ||
            locals.keys != projections + merges.keys) return taskIds

        for (edge in relations) {
            // Workspace and state continuity belong to the module contract, never to a local SET.
            if (edge.kind != PlanDependencyKind.VALUE && edge.kind != PlanDependencyKind.ORDERING &&
                edge.sourceNodeId !in localIds && edge.targetNodeId !in localIds) continue
            if (!expected.remove(edge)) invalid += edge.targetNodeId
        }
        expected.mapTo(invalid) { it.targetNodeId }
        return if (taskIds.containsAll(invalid)) invalid else taskIds
    }
}
