// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.annotation.JsonSubTypes
import com.fasterxml.jackson.annotation.JsonTypeInfo
import org.flowlang.ast.ReferenceNode
import org.flowlang.compiler.CanonicalGraphInput
import org.flowlang.intent.IntentStructure
import org.flowlang.parser.ExpressionParser
import org.flowlang.planner.CanonicalPlanNode

/** Sibling positions belong to the enclosing block. No provider-generated identifier participates. */
@JsonTypeInfo(use = JsonTypeInfo.Id.NAME, include = JsonTypeInfo.As.PROPERTY, property = "kind")
@JsonSubTypes(
    JsonSubTypes.Type(ConditionArm::class, name = "condition"),
    JsonSubTypes.Type(AttemptArm::class, name = "try"),
    JsonSubTypes.Type(RetryBody::class, name = "retry")
)
sealed interface OperationRegion {
    val node: Int
    val arm: String
}

data class ConditionArm(override val node: Int, override val arm: String, val condition: String) : OperationRegion
data class AttemptArm(override val node: Int, override val arm: String, val propagate: Boolean) : OperationRegion
data class RetryBody(override val node: Int, override val arm: String, val max: Int, val delay: String,
                     val backoff: String) : OperationRegion

internal object OperationRegions {
    private val input = Regex("[A-Za-z_][A-Za-z0-9_]{0,63}")
    private val seconds = Regex("(0|[1-9][0-9]{0,3})s")

    fun boundedRetry(max: Int, delay: String, backoff: String): Boolean =
        max in 1..100 && backoff == "fixed" && seconds.matches(delay) && delay.dropLast(1).toInt() <= 3600

    /** A direct value must already exist upon entering the consumer's arm. No implicit joins. */
    fun covers(source: OperationOccurrence, consumer: OperationOccurrence) =
        source.position < consumer.position && consumer.regionPath.take(source.regionPath.size) == source.regionPath

    /** Consume the declared preorder once. An arm cannot reopen or silently change its control. */
    fun validate(ops: List<OperationOccurrence>, joinCount: Int = 0) {
        require(ops.any { it.regionPath.isNotEmpty() })
        for (op in ops) {
            require(op.regionPath.size <= IntentStructure.MAX_DEPTH)
            for (ref in op.valueFrom.values) when (ref) {
                is OccurrenceOutput -> require(covers(ops[ref.step - 1], op))
                is JoinedOutput -> {
                    val left = ops[ref.join.then.step - 1].regionPath
                    val right = ops[ref.join.otherwise.step - 1].regionPath
                    val decision = left.lastOrNull() as? ConditionArm ?: error("Expected a condition")
                    val parent = left.dropLast(1)
                    require(decision.arm == "then" && right == parent + decision.copy(arm = "otherwise"))
                    require(ref.join.then.step < ref.join.otherwise.step)
                    require(op.regionPath.take(parent.size) == parent)
                    require(op.regionPath.size == parent.size || op.regionPath[parent.size].node > decision.node)
                }
            }
        }
        var cursor = 0
        var statements = 3 * joinCount
        fun consume(parent: List<OperationRegion>) {
            val start = cursor
            var position = 0
            while (cursor < ops.size) {
                val path = ops[cursor].regionPath
                if (path.take(parent.size) != parent) break
                require(++statements <= IntentStructure.MAX_STATEMENTS)
                position++
                val region = path.getOrNull(parent.size)
                if (region == null) {
                    cursor++
                    continue
                }
                require(region.node == position)
                when (region) {
                    is ConditionArm -> {
                        require(region.arm == "then" && input.matches(region.condition))
                        // A literal or operator must not stand in for a similarly named workflow input.
                        require(ExpressionParser.parseSource(region.condition) is ReferenceNode)
                        require(parent.none { it is ConditionArm && it.condition == region.condition })
                        consume(parent + region)
                        val other = parent + region.copy(arm = "otherwise")
                        if (ops.getOrNull(cursor)?.regionPath?.take(other.size) == other) consume(other)
                    }
                    is AttemptArm -> {
                        require(region.arm == "body" && parent.none { it is RetryBody })
                        consume(parent + region)
                        consume(parent + region.copy(arm = "errorHandler"))
                    }
                    is RetryBody -> {
                        require(region.arm == "body" && parent.none { it is RetryBody })
                        require(boundedRetry(region.max, region.delay, region.backoff))
                        consume(parent + region)
                    }
                }
            }
            require(cursor > start)
        }
        consume(emptyList())
        require(cursor == ops.size)
    }

    /** Extract actual arms from the authorized plan. Only a terminal rethrow constitutes propagation. */
    fun match(ops: List<OperationOccurrence>, inputs: List<CanonicalGraphInput>,
              roots: List<CanonicalPlanNode>, joins: OperationJoins? = null): List<CanonicalPlanNode>? {
        val predicates = ops.flatMap { it.regionPath }.filterIsInstance<ConditionArm>().map { it.condition }.toSet()
        if (inputs.size != predicates.size || inputs.map { it.name }.toSet() != predicates ||
            inputs.any { !it.required || it.type.value != "boolean" || it.defaultValue != null ||
                it.defaultExpression != null || it.choices.isNotEmpty() }) return null
        val tasks = mutableListOf<CanonicalPlanNode>()
        fun walk(nodes: List<CanonicalPlanNode>, path: List<OperationRegion>): Boolean {
            if (nodes.isEmpty() || path.size > IntentStructure.MAX_DEPTH) return false
            var pos = 0
            var tail = false
            for (node in nodes) {
                if (joins != null && node.kind == "set") {
                    // Local projections close the arm. A merge follows the decision at its parent.
                    when (joins.record(node, path, pos)) {
                        OperationJoins.Local.MERGE -> if (tail) return false
                        OperationJoins.Local.PROJECTION -> tail = true
                        null -> return false
                    }
                    continue
                }
                if (tail) return false
                pos++
                when (node.kind) {
                    "condition" -> {
                        val arm = ConditionArm(pos, "then", node.condition ?: return false)
                        if (!walk(node.then, path + arm) ||
                            node.otherwise.isNotEmpty() && !walk(node.otherwise, path + arm.copy(arm = "otherwise"))) return false
                    }
                    "try" -> {
                        val handler = node.errorHandler
                        val propagate = handler.lastOrNull()?.kind == "rethrow-caught-failure"
                        val arm = AttemptArm(pos, "body", propagate)
                        if (!walk(node.body, path + arm) || !walk(if (propagate) handler.dropLast(1) else handler,
                                path + arm.copy(arm = "errorHandler"))) return false
                    }
                    "retry" -> {
                        val retry = RetryBody(pos, "body", node.max ?: return false, node.delay ?: return false,
                            node.backoff ?: return false)
                        if (!walk(node.body, path + retry)) return false
                    }
                    else -> {
                        if (node.module == null || node.action == null || ops.getOrNull(tasks.size)?.regionPath != path)
                            return false
                        tasks += node
                    }
                }
            }
            return true
        }
        if (!walk(roots, emptyList()) || tasks.size != ops.size) return null
        return tasks
    }
}
