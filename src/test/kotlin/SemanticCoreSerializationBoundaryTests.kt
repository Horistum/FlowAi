// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue
import org.flowlang.architecture.SemanticSerializationBoundary
import org.flowlang.core.SemanticCorePackageBoundary

class SemanticCoreSerializationBoundaryTests {
    @Test
    fun everySemanticCorePackageIsFreeOfJacksonAndYamlImports() {
        val root = File(".").canonicalFile
        val sourceRoot = File(root, "src/main/kotlin/org/flowlang")
        val semanticPackages = SemanticCorePackageBoundary.packages
        val missingDirectories = semanticPackages.filterNot { File(sourceRoot, it).isDirectory }
        assertTrue(missingDirectories.isEmpty(), "Semantic boundary references missing packages: $missingDirectories")

        val offenders = semanticPackages.flatMap { packageName ->
            File(sourceRoot, packageName).walkTopDown()
                .filter { it.isFile && it.extension == "kt" }
                .filter { file -> SemanticSerializationBoundary.forbiddenTokens.any(file.readText()::contains) }
                .map { it.relativeTo(root).invariantSeparatorsPath }
                .toList()
        }.sorted()

        assertTrue(
            offenders.isEmpty(),
            "Semantic Core packages must not depend on Jackson or YAML infrastructure: ${offenders.joinToString()}"
        )
    }
}
