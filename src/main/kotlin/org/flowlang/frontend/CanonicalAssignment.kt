// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend

/** Decode the planner's SET projection once, without interpreting the expression
 * or granting a data dependency. The compiler owns binding and merge identity. */
internal data class CanonicalAssignment(val binding: String, val expression: String) {
    companion object {
        fun read(detail: String?): CanonicalAssignment? {
            val separator = " = "
            val end = detail?.indexOf(separator) ?: return null
            if (end <= 0 || end + separator.length >= detail.length) return null
            return CanonicalAssignment(detail.take(end), detail.substring(end + separator.length))
        }
    }
}
