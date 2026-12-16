// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.architecture

/** Infrastructure dependencies forbidden from semantic source packages. */
object SemanticSerializationBoundary {
    val forbiddenTokens: List<String> = listOf(
        "com.fasterxml.jackson",
        "org.yaml.snakeyaml",
        "YAMLFactory",
        "ObjectMapper"
    )
}
