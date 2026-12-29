// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import org.flowlang.ast.BooleanLiteralNode
import org.flowlang.ast.ReferenceNode
import org.flowlang.compiler.*
import org.flowlang.frontend.CanonicalAssignment
import org.flowlang.frontend.ai.OperationRegions
import org.flowlang.frontend.ai.hasOnlyDeclaredReads
import org.flowlang.parser.ExpressionParser

/** One structural check for pending observer metadata and authenticated replay. */
internal class RunTraceShape(
    graph: CanonicalExecutionGraph,
    private val origins: ResourceValueOrigins = ResourceValueOrigins(graph)
) {
    private val constants = mutableMapOf<CanonicalNodeId, Boolean>()
    private val decisions = mutableMapOf<CanonicalNodeId, List<List<CanonicalNodeId>>>()
    private val nodes = graph.nodes.associateBy { it.id }
    private val forkMembers = mutableMapOf<CanonicalNodeId, MutableMap<String, Int>>()
    private val armByNode = mutableMapOf<CanonicalNodeId, Map<CanonicalNodeId, Int>>()
    var visited = 0
        private set

    init {
        if (graph.nodes.size > 2000 || graph.dependencyEdges.size > 10000) unresolved("OUTCOME_REVIEW_LIMIT")
        val workflow = graph.workflows.singleOrNull() ?: unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        if (workflow.failurePolicy.handler != null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        shape(workflow.rootNodeIds)
    }

    fun members(fork: CanonicalNodeId): Map<String, Int> = forkMembers.getValue(fork)
    fun arms(node: CanonicalNodeId): Map<CanonicalNodeId, Int>? = armByNode[node]
    fun decision(node: CanonicalNodeId) = decisions[node]

    fun targets(componentInputs: (CanonicalTaskNode) -> List<String>): List<InvocationTarget> =
        nodes.values.mapNotNull { node ->
            val count = decisions[node.id]?.size
            val capability = when {
                node is CanonicalTaskNode -> requireNotNull(node.semantics.capability).value
                node is CanonicalApprovalNode -> "APPROVE"
                count != null -> node.kind.name
                else -> return@mapNotNull null
            }
            val path = arms(node.id).orEmpty()
            InvocationTarget(
                node.id.value, capability,
                outputs = if (node is CanonicalTaskNode) node.semantics.outputs else emptyList(),
                componentInputs = if (node is CanonicalTaskNode) componentInputs(node) else emptyList(),
                parallelPath = path.mapKeys { it.key.value },
                branchCount = count,
                failFastForks = path.keys.filter { (nodes.getValue(it) as CanonicalParallelNode).failFast }.map { it.value }
            )
        }

    /** Structural choices are explicit signed events. A constant condition has
     * only one reachable arm. Evaluating a dynamic predicate belongs to the caller. */
    fun selected(node: CanonicalExecutionNode, index: Int?, values: RunValueLineage): List<CanonicalNodeId> {
        val options = decisions.getValue(node.id)
        val arm = index?.let { options.getOrNull(it) } ?: unresolved("OUTCOME_BRANCH_SELECTION")
        // Match predicates use the matched result as their implicit scope.
        // A bare field there never identifies a workflow local.
        fun constant(value: String) = boolean(value) { name ->
            if (node is CanonicalConditionNode) values.guardProducer(name) else null
        }
        when (node) {
            is CanonicalConditionNode -> constant(node.condition)?.let {
                if (it != (index == 0)) unresolved("OUTCOME_BRANCH_CONTRADICTION")
            }
            is CanonicalMatchNode -> {
                if (node.cases.take(index).any { constant(it.condition) == true } ||
                    node.cases.getOrNull(index)?.let { constant(it.condition) } == false)
                    unresolved("OUTCOME_BRANCH_CONTRADICTION")
            }
            else -> unresolved("OUTCOME_BRANCH_SELECTION")
        }
        return arm
    }

    /** Fold only compiler-bound Boolean constants. A dynamic predicate needs
     * independent evidence of the selected arm, never an inferred task order. */
    private fun boolean(source: String, producer: (String) -> CanonicalNodeId?): Boolean? {
        val value = runCatching { ExpressionParser.parseSource(source) }.getOrNull()
        if (value is BooleanLiteralNode) return value.value
        if (value !is ReferenceNode || value.safe || value.scope != "auto") return null
        val name = value.path.singleOrNull() ?: return null
        return producer(name)?.let(constants::get)
    }

    private fun alternatives(node: CanonicalExecutionNode): List<List<CanonicalNodeId>>? = when (node) {
        is CanonicalConditionNode -> listOf(node.thenNodeIds, node.otherwiseNodeIds)
        is CanonicalMatchNode -> {
            if (node.errorNodeIds.isNotEmpty()) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
            node.cases.map { it.nodeIds } + listOf(node.defaultNodeIds)
        }
        else -> null
    }

    private fun unresolved(code: String): Nothing = throw UnresolvedOutcome(code)
    private fun shape(
        ids: List<CanonicalNodeId>, depth: Int = 0, inTry: Boolean = false, inRetry: Boolean = false,
        handler: Boolean = false, arms: Map<CanonicalNodeId, Int> = emptyMap()
    ) {
        if (depth > 8) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
        ids.forEachIndexed { index, id ->
            if (++visited > 10000) unresolved("OUTCOME_REVIEW_LIMIT")
            val node = nodes.getValue(id)
            val choices = alternatives(node)
            if (arms.isNotEmpty() && (node is CanonicalTaskNode || node is CanonicalApprovalNode || choices != null)) {
                if (armByNode.put(id, arms) != null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                arms.forEach { (fork, branch) -> forkMembers.getValue(fork)[id.value] = branch }
            }
            if (choices != null) {
                if (choices.size !in 1..256) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                decisions[id] = choices
                choices.forEach { shape(it, depth + 1, inTry, inRetry, arms = arms) }
                return@forEachIndexed
            }
            when (node) {
                is CanonicalTaskNode -> {
                    if (node.semantics.capability == null) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    if (inTry && "error" in node.semantics.outputs) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    if (inRetry && !node.hasOnlyDeclaredReads()) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                }
                is CanonicalApprovalNode -> if (inRetry) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                is CanonicalParallelNode -> {
                    if (inRetry || node.branches.size !in 1..256) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    forkMembers[id] = mutableMapOf()
                    node.branches.forEachIndexed { branch, arm ->
                        if (arm.nodeIds.isEmpty()) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                        shape(arm.nodeIds, depth + 1, inTry, arms = arms + (id to branch))
                    }
                }
                is CanonicalRetryNode -> {
                    if (inRetry || node.bodyNodeIds.isEmpty() || !OperationRegions.boundedRetry(node.max, node.delay, node.backoff))
                        unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    shape(node.bodyNodeIds, depth + 1, inTry, true, arms = arms)
                }
                is CanonicalTryNode -> {
                    if (inTry || inRetry || node.bodyNodeIds.isEmpty() || node.errorHandlerNodeIds.isEmpty())
                        unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    shape(node.bodyNodeIds, depth + 1, true, arms = arms)
                    shape(node.errorHandlerNodeIds, depth + 1, true, handler = true, arms = arms)
                }
                is CanonicalControlOperationNode -> when (node.operation) {
                    CanonicalControlOperationKind.SET -> {
                        val assignment = CanonicalAssignment.read(node.detail) ?: unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                        val constant = boolean(assignment.expression) { name -> origins.producer(node, name) {} }
                        if (constant != null) constants[id] = constant
                        else if (!origins.supports(node)) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    }
                    CanonicalControlOperationKind.RETHROW_CAUGHT_FAILURE ->
                        if (!handler || index != ids.lastIndex) unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                    else -> unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
                }
                else -> unresolved("OUTCOME_UNSUPPORTED_RUN_SHAPE")
            }
        }
    }
}
