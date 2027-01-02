// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.kernel

import kotlin.test.*
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceLifecycle
import org.flowlang.effects.ResourceState

class ResourceLifecycleTests {
    @Test fun allSuccessfulPrefixesAgreeWithAnIndependentExistenceModel() {
        val actions = EffectOperation.entries - EffectOperation.UNKNOWN
        fun explore(state: ResourceLifecycle, exists: Boolean?, generation: Int, remaining: Int) {
            if (remaining == 0) return
            for (operation in actions) {
                val result = state.advance(setOf(operation))
                val allowed = when (operation) {
                    EffectOperation.CREATE -> exists != true
                    EffectOperation.UPSERT -> true
                    else -> exists != false
                }
                if (!allowed) {
                    assertIs<ResourceLifecycle.Rejected>(result)
                    continue
                }
                val next = assertIs<ResourceLifecycle.Accepted>(result).next
                val present = operation != EffectOperation.DELETE
                val ordinal = if (exists == true) generation else generation + 1
                assertEquals(ordinal, next.generation)
                assertEquals(if (present) ResourceState.PRESENT else ResourceState.ABSENT, next.state)
                explore(next, present, ordinal, remaining - 1)
            }
        }
        explore(ResourceLifecycle(), null, 0, 5)
    }

    @Test fun aliasesAreOneUnorderedInvocationAndCannotSupplyAConvenientEffectOrder() {
        val operations = EffectOperation.entries - EffectOperation.UNKNOWN
        for (a in operations) for (b in operations) {
            val one = ResourceLifecycle().advance(setOf(a, b))
            val two = ResourceLifecycle().advance(setOf(b, a))
            assertEquals(one, two)
        }
        val incompatible = ResourceLifecycle.Rejected(ResourceLifecycle.Conflict.INCOMPATIBLE_EFFECTS)
        for (pair in listOf(
            setOf(EffectOperation.UPDATE, EffectOperation.DELETE),
            setOf(EffectOperation.CREATE, EffectOperation.READ),
            setOf(EffectOperation.CREATE, EffectOperation.DELETE)
        )) assertEquals(incompatible, ResourceLifecycle().advance(pair))
        assertFailsWith<IllegalArgumentException> { ResourceLifecycle().advance(emptySet()) }
        assertFailsWith<IllegalArgumentException> { ResourceLifecycle().advance(setOf(EffectOperation.UNKNOWN)) }
    }
}
