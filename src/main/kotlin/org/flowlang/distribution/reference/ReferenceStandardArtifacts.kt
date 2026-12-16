// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import java.io.File
import org.flowlang.io.FlowRepository
import org.flowlang.artifacts.StandardSurface
import org.flowlang.artifacts.TargetSemanticsMatrixReport
import org.flowlang.targets.TargetRegistryYamlLoader

/** Concrete catalog selection belongs only to this explicit reference composition. */
object ReferenceStandardArtifacts {
    fun targetSemanticsMatrix(rootDir: File = FlowRepository.root()): TargetSemanticsMatrixReport =
        StandardSurface.targetSemanticsMatrix(
            TargetRegistryYamlLoader.loadDirectory(File(rootDir, "targets")),
            ReferenceTargetProjections.nativeCatalogs
        )
}
