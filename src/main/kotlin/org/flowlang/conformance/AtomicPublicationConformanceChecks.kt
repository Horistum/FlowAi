// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.conformance

import java.io.File
import kotlin.io.path.createTempDirectory
import org.flowlang.artifacts.ArtifactContent
import org.flowlang.artifacts.ArtifactPublicationVerifier
import org.flowlang.artifacts.AtomicArtifactWriter

internal class AtomicPublicationConformanceChecks {
    fun checks(): List<ConformanceCheck> = listOf(
        check("architecture-recovery.artifacts.actual-byte-publication") { root ->
            val destination = File(root, "published")
            val receipt = AtomicArtifactWriter().publish(destination, mapOf("result.txt" to ArtifactContent.encode("result.txt", "actual bytes")))
            val report = ArtifactPublicationVerifier().verify(destination, receipt.manifest)
            require(report.publication!!.coveredFiles.single().sizeBytes == File(destination, "result.txt").length())
            File(destination, "result.txt").appendText("changed")
            require(rejects<IllegalArgumentException>("Publication bytes or validation differ") { ArtifactPublicationVerifier().verify(destination) })
        },
        check("architecture-recovery.artifacts.failed-preparation-never-publishes") { root ->
            val destination = File(root, "published")
            require(rejects<IllegalStateException>("Injected validation failure") {
                AtomicArtifactWriter().publish(destination, mapOf("result.txt" to ArtifactContent.encode("result.txt", "actual bytes"))) {
                    require(File(it.directory, "result.txt").isFile)
                    error("Injected validation failure")
                }
            })
            require(!destination.exists() && root.listFiles()!!.isEmpty())
        }
    )

    private fun check(name: String, action: (File) -> Unit): ConformanceCheck {
        val root = createTempDirectory("atomic-publication-conformance-").toFile()
        val result = try { runCatching { action(root) } } finally { root.deleteRecursively() }
        return ConformanceCheck(name, result.isSuccess, result.exceptionOrNull()?.message)
    }
}
