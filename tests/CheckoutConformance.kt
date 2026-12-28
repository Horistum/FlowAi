// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.tests

import java.util.Collections
import org.flowlang.conformance.ConformanceRunner
import org.flowlang.conformance.ConformanceSummary

/**
 * One snapshot of the unchanged checkout per test worker. Tests with modified
 * inputs must run their own runner. The installed CLI always runs independently.
 */
internal val checkoutConformance: ConformanceSummary by lazy {
    val result = ConformanceRunner().run()
    ConformanceSummary(Collections.unmodifiableList(result.checks.toList()))
}
