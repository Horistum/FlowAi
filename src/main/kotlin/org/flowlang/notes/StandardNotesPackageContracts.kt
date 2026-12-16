// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.notes

import java.io.File
import org.flowlang.io.FlowRepository

object StandardNotesPackageContracts {
    fun baseline(rootDir: File = FlowRepository.root()): List<NotesPackageContract> =
        CanonicalNotesPackageLoader.load(rootDir)
}
