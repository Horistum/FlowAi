// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.compiler.CompilationUnit
import org.flowlang.modules.SchemaType
import org.flowlang.planner.CanonicalPlanNode
import org.flowlang.planner.PlanDependencyEvidence
import org.flowlang.planner.PlanDependencyKind
import org.flowlang.planner.PlanDependencyRelation
import org.flowlang.planner.PlanDependencyResolution

/**
 * A reviewer names two occurrences and fields. Discover the corresponding local bindings from
 * the authorized consumer and compiler merge, without reproducing the generator's name allocator
 * or its ordering of independent pairs. All local statements and their edges must be accounted for.
 */
internal class OperationJoins(private val unit: CompilationUnit) {
    private data class Assignment(
        val id: String, val expression: String, val path: List<OperationRegion>, val preceding: Int
    )
    private data class Link(val from: String, val to: String, val kind: PlanDependencyKind)
    private data class Evidence(val channel: String?, val reference: String?)

    private val merges = unit.graph.valueMerges.groupBy { it.resultBinding }
    private val locals = mutableMapOf<String, Assignment>()
    private val projections = mutableSetOf<String>()
    private val bindings = mutableMapOf<OutputPair, String>()
    private val expected = mutableMapOf<Link, Evidence>()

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
        expected[Link(source, target, PlanDependencyKind.ORDERING)] = Evidence(null, origin)
        expected[Link(source, target, PlanDependencyKind.VALUE)] = Evidence(channel, value)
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

    fun matches(ops: List<OperationOccurrence>, tasks: List<CanonicalPlanNode>,
                relations: List<PlanDependencyRelation>): Boolean {
        val positions = tasks.mapIndexed { i, task -> task.id to ops[i] }.toMap()
        val localIds = locals.values.map { it.id }.toSet()
        if (localIds.size != locals.size || tasks.any { it.resultName in locals }) return false
        for ((i, op) in ops.withIndex()) {
            val task = tasks[i]
            val prerequisites = mutableSetOf<String>()
            for ((field, ref) in op.valueFrom) {
                if (!compatible(tasks, task, field, ref)) return false
                if (ref !is JoinedOutput) continue
                val name = task.inputs[field] ?: return false
                val prior = bindings.putIfAbsent(ref.join, name)
                if (prior == null) {
                    if (!verifyPair(ref.join, name, ops, tasks)) return false
                } else if (prior != name) return false
                val source = locals.getValue(name).id
                prerequisites += source
                link(source, task.id, name, consumer = task)
            }
            if (task.dependencies.toSet() - positions.keys != prerequisites) return false
        }
        if (bindings.values.toSet() != merges.keys || bindings.size != merges.size ||
            locals.keys != projections + merges.keys) return false

        for (edge in relations) {
            val source = edge.sourceNodeId
            val target = edge.targetNodeId
            if (source !in localIds && target !in localIds) {
                if (edge.kind == PlanDependencyKind.VALUE || edge.kind == PlanDependencyKind.ORDERING) {
                    val producer = positions[source] ?: return false
                    val consumer = positions[target] ?: return false
                    if (!OperationRegions.covers(producer, consumer)) return false
                    if (edge.kind == PlanDependencyKind.VALUE && consumer.valueFrom.values.none {
                            it is OccurrenceOutput && it.step == producer.position
                        }) return false
                }
                continue
            }
            val key = Link(source ?: return false, target, edge.kind)
            if (expected.remove(key) != Evidence(edge.channel, edge.evidenceReference) ||
                edge.resolution != PlanDependencyResolution.RESOLVED ||
                edge.evidence != PlanDependencyEvidence.DATA_REFERENCE ||
                edge.path != listOf(source, target) || edge.candidates.isNotEmpty()) return false
        }
        return expected.isEmpty()
    }
}
