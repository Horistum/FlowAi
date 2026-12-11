package org.flowlang.notes

import java.io.File
import org.flowlang.io.FlowRepository

object StandardNotesPackageContracts {
    fun baseline(rootDir: File = FlowRepository.root()): List<NotesPackageContract> =
        CanonicalNotesPackageLoader.load(rootDir)
}
