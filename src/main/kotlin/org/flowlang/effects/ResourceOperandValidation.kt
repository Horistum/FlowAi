// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.effects

import org.flowlang.ast.ExpressionNode
import org.flowlang.ast.MapLiteralNode
import org.flowlang.ast.ReferenceNode
import org.flowlang.ast.StringLiteralNode
import org.flowlang.intent.IntentExpression
import org.flowlang.intent.IntentObject
import org.flowlang.intent.IntentRef
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentValue
import org.flowlang.modules.Effects

/** Reject malformed addresses before rendering can erase their structure.
 * A reference is a deferred identity, never proof of a particular instance. */
internal object ResourceOperandValidation {
    private val addressFields = setOf("scope", "type", "key")

    // Only token sequences that keep the same reference on the plan wire.
    private fun validPath(path: List<String>) = path.isNotEmpty() && path.all { part ->
        part.isNotEmpty() && (part.first().isLetter() || part.first() == '_') &&
            part.all { it.isLetterOrDigit() || it == '_' }
    }

    fun invalidIntent(effects: Effects, values: Map<String, IntentValue>) = invalid(
        effects, values, fields = { (it as? IntentObject)?.fields },
        text = { (it as? IntentString)?.value }, deferred = { it is IntentRef && validPath(it.path) || it is IntentExpression }
    )

    fun invalidAction(effects: Effects, values: Map<String, ExpressionNode>) = invalid(
        effects, values, fields = { (it as? MapLiteralNode)?.entries },
        text = { (it as? StringLiteralNode)?.value }, deferred = { it is ReferenceNode && !it.safe && it.scope == "auto" && validPath(it.path) }
    )

    private fun <T : Any> invalid(
        effects: Effects,
        values: Map<String, T>,
        fields: (T) -> Map<String, T>?,
        text: (T) -> String?,
        deferred: (T) -> Boolean
    ): Set<String> {
        if (effects.resourceBindings.isEmpty()) return emptySet()
        fun component(value: T?): Boolean = value != null && (deferred(value) ||
            text(value)?.let { it.isNotBlank() && it.length <= 1000 } == true)
        val invalid = mutableSetOf<String>()
        for ((_, type, binding) in effects.resourceBindings) {
            val (key, scope) = binding
            if (scope != null) {
                if (!component(values[key])) invalid += key
                if (!component(values[scope])) invalid += scope
            } else {
                val value = values[key]
                if (value != null && deferred(value)) continue
                val address = value?.let(fields)
                if (address == null || address.keys != addressFields ||
                    text(address.getValue("type")) != type ||
                    !component(address["key"]) || !component(address["scope"])) invalid += key
            }
        }
        return invalid
    }
}
