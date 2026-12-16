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

    /** A direct value must already exist upon entering the consumer's arm. No implicit joins. */
    fun covers(source: OperationOccurrence, consumer: OperationOccurrence) =
        source.position < consumer.position && consumer.regionPath.take(source.regionPath.size) == source.regionPath

    /** Consume the declared preorder once. An arm cannot reopen or silently change its control. */
    fun validate(ops: List<OperationOccurrence>) {
        require(ops.any { it.regionPath.isNotEmpty() })
        for (op in ops) {
            require(op.regionPath.size <= IntentStructure.MAX_DEPTH)
            require(op.valueFrom.values.all { covers(ops[it.step - 1], op) })
        }
        var cursor = 0
        var statements = 0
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
                        require(region.max in 1..100 && region.backoff == "fixed" && seconds.matches(region.delay) &&
                            region.delay.dropLast(1).toInt() <= 3600)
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
              roots: List<CanonicalPlanNode>): List<CanonicalPlanNode>? {
        val predicates = ops.flatMap { it.regionPath }.filterIsInstance<ConditionArm>().map { it.condition }.toSet()
        if (inputs.size != predicates.size || inputs.map { it.name }.toSet() != predicates ||
            inputs.any { !it.required || it.type.value != "boolean" || it.defaultValue != null ||
                it.defaultExpression != null || it.choices.isNotEmpty() }) return null
        val tasks = mutableListOf<CanonicalPlanNode>()
        fun walk(nodes: List<CanonicalPlanNode>, path: List<OperationRegion>): Boolean {
            if (nodes.isEmpty() || path.size > IntentStructure.MAX_DEPTH) return false
            for ((index, node) in nodes.withIndex()) {
                val pos = index + 1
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
