// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.adapters.yaml

import org.flowlang.capabilities.TargetCapability
import org.flowlang.targets.TargetRegistryDocument
import java.io.File

/**
 * Adapter-facing entry point for target registry YAML loading.
 */
object TargetRegistryYamlLoader {
    fun load(file: File): TargetRegistryDocument = org.flowlang.targets.TargetRegistryYamlLoader.load(file)
    fun loadDirectory(dir: File): Map<String, TargetCapability> =
        org.flowlang.targets.TargetRegistryYamlLoader.loadDirectory(dir)
    fun loadDirectory(dir: File, sourceIdentity: (File) -> String): Map<String, TargetCapability> =
        org.flowlang.targets.TargetRegistryYamlLoader.loadDirectory(dir, sourceIdentity)
}
