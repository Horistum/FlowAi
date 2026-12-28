// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.cli.honest

import java.io.File
import org.flowlang.adapters.contract.AdapterCatalog
import org.flowlang.adapters.yaml.TargetRegistryYamlLoader
import org.flowlang.frontend.ai.SourceTargetCatalog
import org.flowlang.generators.manifest.TargetProjectionProvider
import org.flowlang.generators.manifest.requireProvider

internal fun targetRegistry(root: File) = TargetRegistryYamlLoader.loadDirectory(File(root, "targets")) { file ->
    "contract:${file.relativeTo(root).invariantSeparatorsPath}"
}.also {
    require(it.isNotEmpty()) { "No target registry found in the selected contracts." }
}

/** Contracts declare identities. Only a composed provider can contribute a renderer's file name. */
internal fun sourceTargetCatalog(
    declared: Collection<String>,
    projections: AdapterCatalog<TargetProjectionProvider>
): SourceTargetCatalog {
    val artifacts = projections.targetIds.intersect(declared.toSet()).associateWith { target ->
        projections.requireProvider(target).artifactFileName
    }
    return SourceTargetCatalog.of(declared, artifacts)
}
