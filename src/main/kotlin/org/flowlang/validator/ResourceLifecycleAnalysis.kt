// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.validator

import java.util.IdentityHashMap
import org.flowlang.ast.*
import org.flowlang.core.FlowAvailabilityAnalysis
import org.flowlang.core.FlowProducerIdentity
import org.flowlang.core.FlowStatementPath
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceLifecycle
import org.flowlang.effects.ResourceState
import org.flowlang.modules.ModuleCatalog
import org.flowlang.modules.ModuleResourceEffect

private data class Address(val scope: String?, val type: String, val key: String?) {
    val exact get() = scope != null && key != null
    fun mayReferTo(other: Address) = type == other.type &&
        (scope == null || scope == other.scope) && (key == null || key == other.key)
}
private typealias KnownStates = MutableMap<Address, ResourceState>

/**
 * Reject contradictions on a successful path when the exact address is known.
 * A join retains only facts common to every continuing arm. No source order is
 * assigned to concurrent work or to invocations reached only through failure.
 */
internal class ResourceLifecycleAnalysis(
    private val catalog: ModuleCatalog,
    private val availability: FlowAvailabilityAnalysis
) {
    private val issues = mutableListOf<ValidationIssue>()
    private val paths = IdentityHashMap<ActionNode, FlowStatementPath?>()

    fun register(node: ActionNode, path: FlowStatementPath) {
        // Programmatic ASTs may reuse the same statement object. Never select
        // one occurrence's producer on behalf of another.
        paths[node] = if (node in paths) null else path
    }

    fun check(flow: FlowNode): List<ValidationIssue> {
        if (paths.isEmpty()) return emptyList()
        sequence(flow.steps, mutableMapOf())
        flow.errorHandler?.let { sequence(it.steps, mutableMapOf()) }
        return issues
    }

    private fun sequence(steps: List<StatementNode>, states: KnownStates): KnownStates? {
        fun alternatives(arms: List<List<StatementNode>>): Boolean {
            var common: KnownStates? = null
            for (arm in arms) {
                val end = sequence(arm, states.toMutableMap()) ?: continue
                val shared = common
                if (shared == null) common = end else shared.entries.retainAll(end.entries)
            }
            states.clear()
            states.putAll(common ?: return false)
            return true
        }
        for (step in steps) {
            when (step) {
                is ActionNode -> {
                    action(step, states)
                    val handlers = step.handler?.rules?.filterIsInstance<WhenNode>().orEmpty()
                    if (handlers.isNotEmpty()) {
                        handlers.forEach { sequence(it.steps, mutableMapOf()) }
                        states.clear()
                    }
                }
                is IfNode -> {
                    val condition = step.condition as? BooleanLiteralNode
                    if (condition != null) {
                        if (sequence(if (condition.value) step.then else step.otherwise, states) == null) return null
                    } else if (!alternatives(listOf(step.then, step.otherwise))) return null
                }
                is MatchNode -> {
                    val arms = step.cases.map { it.steps } + listOfNotNull(step.defaultSteps, step.errorCase)
                    if (!alternatives(arms)) return null
                }
                is FailNode -> return null
                is ParallelNode -> {
                    // Interleavings can invalidate facts even between steps of one branch.
                    // Per-call role validation still applies in the main validator.
                    states.clear()
                }
                is ForNode -> {
                    if ((step.source as? ListLiteralNode)?.items?.isEmpty() == true) continue
                    sequence(step.body, states.toMutableMap())
                    states.clear() // zero or many iterations
                }
                is RetryNode -> {
                    sequence(step.steps, mutableMapOf())
                    states.clear()
                }
                is TryNode -> {
                    val success = sequence(step.steps, states.toMutableMap())
                    val recovery = sequence(step.errorHandler.steps, mutableMapOf())
                    states.clear()
                    if (success == null && recovery == null) return null
                    states.putAll(success ?: requireNotNull(recovery))
                    if (recovery != null) states.entries.retainAll(recovery.entries)
                }
                else -> Unit
            }
        }
        return states
    }

    private data class Component(val producer: FlowProducerIdentity, val field: String?)
    private val known = mutableMapOf<Component, String?>()

    /** Follow the same resolved assignments as operand validation. A merge can
     * retain a shared scope even if its keys differ. No evaluation of user code. */
    private fun text(node: ActionNode, input: ExpressionNode?, field: String? = null): String? {
        val pending = ArrayDeque<Component>()
        val visited = mutableSetOf<Component>()
        var literal: String? = null
        fun accept(value: String?): Boolean {
            if (value == null || literal != null && literal != value) return false
            literal = value
            return true
        }
        fun collect(at: FlowStatementPath?, value: ExpressionNode?, part: String?): Boolean {
            if (value is MapLiteralNode && part != null) return collect(at, value.entries[part], null)
            if (value is StringLiteralNode && part == null) return accept(value.value)
            if (value !is ReferenceNode || at == null || value.safe || value.scope != "auto") return false
            val name = value.path.singleOrNull() ?: return false
            val binding = availability.bindingBefore(at, name)
            if (!binding.safeToRead) return false
            pending.add(Component(binding.uniqueProducer ?: return false, part))
            return true
        }
        if (!collect(paths[node], input, field)) return null
        while (pending.isNotEmpty()) {
            val item = pending.removeLast()
            if (!visited.add(item)) continue
            if (item in known) {
                if (!accept(known[item])) return null
                continue
            }
            val source = availability.valueSource(item.producer) as? SetNode ?: return null
            val at = item.producer.statementPath
            val merge = availability.mergeAt(at)
            if (merge == null) {
                if (!collect(at, source.value, item.field)) return null
            } else merge.incoming.forEach { pending.add(Component(it.producer, item.field)) }
        }
        if (literal != null) visited.forEach { known[it] = literal }
        return literal
    }

    private fun address(node: ActionNode, effect: ModuleResourceEffect): Address {
        val role = effect.binding
        val value = node.params[role.parameter]
        val scope = role.scopeParameter
        if (scope != null) return Address(text(node, node.params[scope]), effect.resource, text(node, value))
        return Address(text(node, value, "scope"), effect.resource, text(node, value, "key"))
    }

    private fun action(node: ActionNode, states: KnownStates) {
        val effects = catalog.findAction(node.module, node.action)?.effects ?: return states.clear()
        if (effects.resourceBindings.isEmpty()) {
            // An unbound mutation may invalidate prior knowledge. Labels do not establish identity.
            if (effects.creates.isNotEmpty() || effects.writes.isNotEmpty() || effects.deletes.isNotEmpty() ||
                effects.filesystem.isNotEmpty() || node.semanticEffects.any { it.operation.changesState }) states.clear()
            return
        }
        val byAddress = effects.resourceBindings.groupBy { address(node, it) }
        for ((address, aliases) in byAddress) {
            if (!address.exact) continue
            val operations = aliases.map { it.bucket.operation }.toSet()
            val current = ResourceLifecycle(states[address] ?: ResourceState.UNKNOWN)
            when (val step = current.advance(operations)) {
                is ResourceLifecycle.Accepted -> states[address] = step.next.state
                is ResourceLifecycle.Rejected -> {
                    val roles = aliases.map { it.binding.parameter }.distinct().sorted().joinToString()
                    issues += ValidationIssue("error", "RESOURCE_" + step.conflict.name,
                        "Resource role(s) $roles conflict with the declared lifecycle on this path.", node.sourceLocation)
                }
            }
        }
        // A dynamic create/upsert might restore a deleted key. A dynamic
        // removal might invalidate a present one. Never assume a fresh key.
        for ((partial, effectsAtAddress) in byAddress) {
            if (partial.exact) continue
            val invalidated = effectsAtAddress.mapNotNull { effect ->
                when (effect.bucket.operation) {
                    EffectOperation.CREATE, EffectOperation.UPSERT -> ResourceState.ABSENT
                    EffectOperation.DELETE -> ResourceState.PRESENT
                    else -> null
                }
            }.toSet()
            if (invalidated.isNotEmpty())
                states.entries.removeAll { it.value in invalidated && partial.mayReferTo(it.key) }
        }
    }
}
