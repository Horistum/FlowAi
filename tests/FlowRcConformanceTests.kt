// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.tests

import kotlin.test.Test
import kotlin.test.assertFailsWith
import kotlin.test.assertSame
import kotlin.test.assertTrue
import org.flowlang.conformance.ConformanceCheck

class FlowRcConformanceTests {
    @Test
    fun rcConformanceRunnerPasses() {
        val summary = checkoutConformance
        assertTrue(summary.ok, summary.checks.filter { !it.passed }.joinToString { it.name + ": " + it.message })
    }

    @Test
    fun checkoutChecksAreSharedReadOnlyWithinTheWorker() {
        val summary = checkoutConformance
        val first = summary.checks.first()
        assertFailsWith<UnsupportedOperationException> {
            (summary.checks as MutableList<ConformanceCheck>)[0] = first
        }
        assertSame(summary, checkoutConformance)
    }
}
