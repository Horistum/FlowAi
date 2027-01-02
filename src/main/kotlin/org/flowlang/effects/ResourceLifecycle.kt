// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.effects

/**
 * One address, one successful invocation at a time. The caller owns identity and
 * execution order. Multiple effects on aliases form a single unordered set.
 * A generation is local to the history and never substitutes for an instance ID.
 */
data class ResourceLifecycle(
    val state: ResourceState = ResourceState.UNKNOWN,
    val generation: Int = 0
) {
    enum class Conflict { ALREADY_PRESENT, NOT_PRESENT, INCOMPATIBLE_EFFECTS }

    sealed interface Step
    data class Accepted(val before: ResourceState, val next: ResourceLifecycle) : Step
    data class Rejected(val conflict: Conflict) : Step

    fun advance(operations: Set<EffectOperation>): Step {
        require(operations.isNotEmpty() && EffectOperation.UNKNOWN !in operations)
        val transitions = operations.mapNotNull(SemanticEffect::defaultTransition)
        val required = transitions.map { it.from }.filter { it != ResourceState.UNKNOWN }.toMutableSet()
        // A non-mutating use needs a live resource, including when a second
        // parameter aliases it. Effects on a call cannot be reordered to fit.
        if (operations.any { !it.changesState }) required += ResourceState.PRESENT
        val resulting = transitions.map { it.to }.toSet()
        if (required.size > 1 || resulting.size > 1) return Rejected(Conflict.INCOMPATIBLE_EFFECTS)
        val expected = required.singleOrNull() ?: ResourceState.UNKNOWN
        if (expected == ResourceState.ABSENT && state == ResourceState.PRESENT) return Rejected(Conflict.ALREADY_PRESENT)
        if (expected == ResourceState.PRESENT && state == ResourceState.ABSENT) return Rejected(Conflict.NOT_PRESENT)
        val before = if (state == ResourceState.UNKNOWN) expected else state
        val after = resulting.singleOrNull() ?: before
        val starts = generation == 0 || before == ResourceState.ABSENT && after == ResourceState.PRESENT
        return Accepted(before, ResourceLifecycle(after, if (starts) generation + 1 else generation))
    }
}
