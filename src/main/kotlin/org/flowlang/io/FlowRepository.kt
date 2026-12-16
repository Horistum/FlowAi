// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.io

import java.io.File

/** Source-backed APIs use the checkout that supplied the code, or a root explicitly selected by the caller. */
object FlowRepository {
    private const val PROPERTY = "flow.repository.root"

    fun root(): File {
        val explicit = System.getProperty(PROPERTY)
        if (explicit != null) {
            val root = File(explicit)
            require(root.isAbsolute && isCheckout(root)) { "$PROPERTY must identify an absolute Flow repository root." }
            return root.canonicalFile
        }
        val origin = FlowRepository::class.java.protectionDomain.codeSource?.location
        if (origin?.protocol == "file") {
            val location = File(origin.toURI()).canonicalFile
            // Build output can be a classes directory, a project JAR or a locally installed distribution.
            generateSequence(location.parentFile) { it.parentFile }
                .filter { it.name == "build" }
                .forEach { build ->
                    for (candidate in listOfNotNull(build.parentFile, build.parentFile?.parentFile)) {
                        if (isCheckout(candidate)) return candidate
                    }
                }
        }
        throw IllegalStateException("Flow repository inputs require an explicit root. Pass rootDir or set -D$PROPERTY=/path/to/FlowAi.")
    }

    private fun isCheckout(root: File): Boolean =
        File(root, "settings.gradle.kts").isFile && File(root, "gradle/frontends-sources.txt").isFile
}
