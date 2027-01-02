// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.validator

import java.util.IdentityHashMap
import org.flowlang.ast.*
import org.flowlang.core.FlowAvailabilityAnalysis
import org.flowlang.core.FlowAvailabilityLimits
import org.flowlang.core.FlowProducerIdentity
import org.flowlang.core.FlowStatementPath
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceLifecycle
import org.flowlang.effects.ResourceState
import org.flowlang.modules.ModuleCatalog
import org.flowlang.modules.ModuleResourceEffect

private sealed interface Part {
    data class Text(val value: String) : Part
    data class Source(val producer: FlowProducerIdentity?, val path: List<String>) : Part
}

private data class Address(val scope: Part?, val type: String, val key: Part?) {
    val exact get() = scope is Part.Text && key is Part.Text
    val identifiable get() = scope != null && key != null

    /** A still-symbolic component may resolve to any literal at runtime. */
    fun mayReferTo(other: Address) = type == other.type &&
        (scope !is Part.Text || scope == other.scope) && (key !is Part.Text || key == other.key)
}

/** Union of possible accesses on the arm. Any non-read needs exclusive access. */
private class ArmEffects {
    val exclusive = mutableMapOf<Address, Boolean>()
    var opaque = false

    fun touch(address: Address, changes: Boolean) {
        exclusive[address] = changes || exclusive[address] == true
    }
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

    private fun sequence(steps: List<StatementNode>, states: KnownStates, arm: ArmEffects? = null): KnownStates? {
        fun alternatives(arms: List<List<StatementNode>>): Boolean {
            var common: KnownStates? = null
            for (alternative in arms) {
                val end = sequence(alternative, states.toMutableMap(), arm) ?: continue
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
                    action(step, states, arm)
                    val handlers = step.handler?.rules?.filterIsInstance<WhenNode>().orEmpty()
                    if (handlers.isNotEmpty()) {
                        handlers.forEach { sequence(it.steps, mutableMapOf(), arm) }
                        states.clear()
                    }
                }
                is IfNode -> {
                    val condition = step.condition as? BooleanLiteralNode
                    if (condition != null) {
                        if (sequence(if (condition.value) step.then else step.otherwise, states, arm) == null) return null
                    } else if (!alternatives(listOf(step.then, step.otherwise))) return null
                }
                is MatchNode -> {
                    val arms = step.cases.map { it.steps } + listOfNotNull(step.defaultSteps, step.errorCase)
                    if (!alternatives(arms)) return null
                }
                is FailNode -> return null
                is ParallelNode -> if (!parallel(step, states, arm)) return null
                is ForNode -> {
                    if ((step.source as? ListLiteralNode)?.items?.isEmpty() == true) continue
                    sequence(step.body, states.toMutableMap(), arm)
                    states.clear() // zero or many iterations
                }
                is RetryNode -> {
                    sequence(step.steps, mutableMapOf(), arm)
                    states.clear()
                }
                is TryNode -> {
                    val success = sequence(step.steps, states.toMutableMap(), arm)
                    val recovery = sequence(step.errorHandler.steps, mutableMapOf(), arm)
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

    /**
     * All arms start with the same facts. Reads can share an address, but the
     * post-state of a changed address must have a unique writer and no sibling
     * readers. Unresolved keys are checked again against the signed run.
     */
    private fun parallel(fork: ParallelNode, states: KnownStates, outer: ArmEffects?): Boolean {
        val siblings = ArmEffects()
        val post = mutableMapOf<Address, ResourceState?>()
        var continues = true
        for (branch in fork.branches) {
            val arm = ArmEffects()
            val end = sequence(branch.steps, states.toMutableMap(), arm)
            if (end == null) continues = false
            if (arm.opaque) siblings.opaque = true
            for ((address, exclusive) in arm.exclusive) {
                val previous = siblings.exclusive[address]
                if (previous != null && (previous || exclusive) && address.identifiable) {
                    issues += ValidationIssue("error", "RESOURCE_PARALLEL_CONFLICT",
                        "Unordered branches share a resource with at least one non-read effect.")
                }
                siblings.touch(address, exclusive)
                if (address.exact)
                    post[address] = if (previous == null || post[address] == end?.get(address)) end?.get(address) else null
            }
        }
        if (siblings.opaque) outer?.opaque = true
        siblings.exclusive.forEach { (address, changes) -> outer?.touch(address, changes) }
        if (!continues) return false
        if (siblings.opaque) {
            states.clear()
        } else {
            for ((address, state) in post) {
                if (state == null) states.remove(address) else states[address] = state
            }
            for ((partial, changes) in siblings.exclusive)
                if (!partial.exact && changes) states.keys.removeAll(partial::mayReferTo)
        }
        return true
    }

    private data class Component(val producer: FlowProducerIdentity, val path: List<String>)
    private val known = mutableMapOf<Component, Part>()

    /**
     * Resolve one scalar through assignments, unambiguous merges and explicitly
     * preserving module outputs. An allocation or an unrelated field is a new
     * symbolic source, never evidence for a particular input value.
     */
    private fun part(node: ActionNode, input: ExpressionNode?, field: String? = null): Part? {
        val pending = ArrayDeque<Component>()
        val visited = mutableSetOf<Component>()
        var result: Part? = null
        fun accept(value: Part): Boolean {
            if (result != null && result != value) return false
            result = value
            return true
        }
        fun collect(at: FlowStatementPath?, value: ExpressionNode?, path: List<String>): Boolean {
            if (path.size > FlowAvailabilityLimits.MAX_DEPTH) return false
            if (value is MapLiteralNode && path.isNotEmpty())
                return collect(at, value.entries[path.first()], path.drop(1))
            if (value is StringLiteralNode && path.isEmpty()) return accept(Part.Text(value.value))
            if (value !is ReferenceNode || at == null || value.safe || value.scope != "auto") return false
            val name = value.path.firstOrNull() ?: return false
            val binding = availability.bindingBefore(at, name)
            if (!binding.safeToRead) return false
            if (binding.external) return accept(Part.Source(null, value.path + path))
            pending.add(Component(binding.uniqueProducer ?: return false, value.path.drop(1) + path))
            return true
        }
        if (!collect(paths[node], input, listOfNotNull(field))) return null
        // All uses of the same merge output still agree when its alternatives
        // have different values. Only identity, not a particular value, is known.
        val fallback = pending.singleOrNull()?.let { Part.Source(it.producer, it.path) }
        while (pending.isNotEmpty()) {
            val item = pending.removeLast()
            if (!visited.add(item)) continue
            val fact = known[item]
            if (fact != null) {
                if (!accept(fact)) return fallback
                continue
            }
            val at = item.producer.statementPath
            when (val source = availability.valueSource(item.producer)) {
                is SetNode -> {
                    val merge = availability.mergeAt(at)
                    if (merge == null) {
                        if (!collect(at, source.value, item.path)) return fallback
                    } else merge.incoming.forEach { pending.add(Component(it.producer, item.path)) }
                }
                is ActionNode -> {
                    val original = preservedInput(source, item)
                    if (original == null) {
                        if (!accept(Part.Source(item.producer, item.path))) return fallback
                    } else if (!collect(at, original, listOf(item.path.last()))) return fallback
                }
                else -> return fallback
            }
        }
        val value = result ?: return fallback
        visited.forEach { known[it] = value }
        return value
    }

    private fun preservedInput(node: ActionNode, item: Component): ExpressionNode? {
        val field = item.path.lastOrNull()
        if (field != "scope" && field != "key") return null
        val result = node.result?.name
        val outputs = listOfNotNull(result) + node.declaredOutputs
        val effects = catalog.findAction(node.module, node.action)?.effects ?: return null
        val role = effects.resourceBindings.map { it.binding }.distinct().singleOrNull {
            it.preservesAs != null && it.matchesOutput(result, outputs, item.producer.binding, item.path.dropLast(1))
        } ?: return null
        return node.params[role.parameter]
    }

    private fun address(node: ActionNode, effect: ModuleResourceEffect): Address {
        val role = effect.binding
        val value = node.params[role.parameter]
        val split = role.scopeParameter
        return if (split == null) Address(part(node, value, "scope"), effect.resource, part(node, value, "key"))
        else Address(part(node, node.params[split]), effect.resource, part(node, value))
    }

    private fun action(node: ActionNode, states: KnownStates, arm: ArmEffects?) {
        val effects = catalog.findAction(node.module, node.action)?.effects ?: return states.clear()
        if (effects.resourceBindings.isEmpty()) {
            // An unbound mutation may invalidate prior knowledge. Labels do not establish identity.
            if (effects.creates.isNotEmpty() || effects.writes.isNotEmpty() || effects.deletes.isNotEmpty() ||
                effects.filesystem.isNotEmpty() || node.semanticEffects.any { it.operation.changesState }) {
                arm?.opaque = true
                states.clear()
            }
            return
        }
        val byAddress = effects.resourceBindings.groupBy { address(node, it) }
        for ((address, aliases) in byAddress) {
            arm?.touch(address, aliases.any { it.bucket.operation != EffectOperation.READ })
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
