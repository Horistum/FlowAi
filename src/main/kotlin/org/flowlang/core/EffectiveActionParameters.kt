// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.core

import org.flowlang.ast.ActionNode
import org.flowlang.ast.ExpressionNode
import org.flowlang.ast.SystemNode
import org.flowlang.modules.ModuleCatalogIndex

/** Both safety and rendering use the same schema-declared expressions. */
internal class EffectiveActionParameters(systems: List<SystemNode>, catalog: ModuleCatalogIndex) {
    private val bySystem = systems.associate { system ->
        val declared = catalog.findSystemType(system.systemType)?.second?.input.orEmpty()
        system.name to system.config.filterKeys { it in declared }.toSortedMap()
    }

    /** Preserve the original action order and add inherited fields in stable order. */
    fun forAction(action: ActionNode): Map<String, ExpressionNode> {
        val inherited = action.target.path.firstOrNull()?.let(bySystem::get)
        if (inherited.isNullOrEmpty()) return action.params
        return buildMap {
            putAll(action.params)
            inherited.forEach { (key, value) -> if (key !in this) put(key, value) }
        }
    }
}
