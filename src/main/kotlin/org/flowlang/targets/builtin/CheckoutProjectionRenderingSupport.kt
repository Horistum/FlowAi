// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

import org.flowlang.generators.manifest.TargetRendererPayload
import org.flowlang.generators.manifest.unquote

/** Shared checkout value validation; repository-host syntax belongs to each adapter. */
object CheckoutProjectionValues {
    fun gitUrl(payload: TargetRendererPayload, name: String, context: String): String =
        singleLineText(payload, name, context)

    fun branch(payload: TargetRendererPayload, name: String, context: String): String =
        singleLineText(payload, name, context)

    private fun singleLineText(payload: TargetRendererPayload, name: String, context: String): String =
        text(payload, name, context).also { value ->
            require(value.isNotBlank() && value.none { it.isISOControl() || it == '\u2028' || it == '\u2029' }) {
                "$context binding '$name' must be non-blank single-line text."
            }
        }

    fun depth(payload: TargetRendererPayload, name: String, context: String): Int {
        val raw = text(payload, name, context)
        val parsed = raw.toIntOrNull()
        require(parsed != null && parsed >= 0) {
            "$context binding '$name' must be a non-negative integer, but was '$raw'."
        }
        return parsed
    }

    fun workspace(payload: TargetRendererPayload, name: String, context: String): String {
        val raw = text(payload, name, context)
        require(raw.isNotBlank()) { "$context binding '$name' must not be blank." }
        return raw
    }

    fun text(payload: TargetRendererPayload, name: String, context: String): String {
        val binding = requireNotNull(payload.bindings[name]) { "$context requires binding '$name'." }
        return unquote(requireNotNull(binding.value) { "$context.bindings.$name is unresolved." })
    }
}
