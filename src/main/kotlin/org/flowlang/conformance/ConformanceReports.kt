// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

data class ConformanceSummary(val checks: List<ConformanceCheck>) {
    val passed: Int get() = checks.count { it.passed }
    val failed: Int get() = checks.count { !it.passed }
    val ok: Boolean get() = failed == 0
}

data class ConformanceCheck(val name: String, val passed: Boolean, val message: String? = null)

/** A negative probe passes only for its declared rejection. Unrelated failures reach the enclosing check. */
internal inline fun <reified E : Exception> rejects(
    messagePart: String = "",
    block: () -> Any?
): Boolean {
    try {
        block()
    } catch (failure: Exception) {
        if (failure !is E || !failure.message.orEmpty().contains(messagePart)) throw failure
        return true
    }
    return false
}
