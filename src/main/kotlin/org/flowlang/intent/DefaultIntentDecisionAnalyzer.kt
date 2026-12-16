// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.intent

import org.flowlang.modules.ModuleCatalog
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

/** Distribution convenience for callers using the installed standard policy. */
fun IntentDecisionAnalyzer(registry: ModuleCatalog): IntentDecisionAnalyzer =
    IntentDecisionAnalyzer(registry, StandardEnvironmentSafetyPolicyNotes.policy())
