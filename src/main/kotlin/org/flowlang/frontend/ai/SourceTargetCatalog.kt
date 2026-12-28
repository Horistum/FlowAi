// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.util.Collections

/**
 * An immutable view of names, never evidence of executable support. The
 * composition root supplies declared target IDs and the files actually
 * produced by installed renderers. No adapter code is loaded by the reader.
 */
class SourceTargetCatalog private constructor(
    private val identities: Map<List<String>, Set<String>>,
    private val artifacts: Map<List<String>, Set<String>>
) {
    internal class Ambiguous : IllegalArgumentException()

    internal fun target(name: List<String>): Set<String> = identities[name].orEmpty()
    internal fun artifact(name: List<String>): Set<String> = artifacts[name].orEmpty()
    /** A bare list heading can carry the declared identifier verbatim. */
    internal fun heading(name: String): String? {
        val key = SourceWords.tokenize(name.lowercase())
        if (name !in target(key)) return null
        if (artifact(key).any { it != name }) throw Ambiguous()
        return name
    }
    internal val maxWords = maxOf(
        identities.keys.maxOfOrNull { it.size + 1 } ?: 0,
        artifacts.keys.maxOfOrNull { it.size } ?: 0
    )

    companion object {
        val EMPTY = SourceTargetCatalog(emptyMap(), emptyMap())

        fun of(declared: Collection<String>, artifacts: Map<String, String> = emptyMap()): SourceTargetCatalog {
            val ids = declared.toSet()
            require(ids.size == declared.size && ids.containsAll(artifacts.keys)) {
                "Each artifact must belong to one declared target."
            }
            val identities = mutableMapOf<List<String>, MutableSet<String>>()
            val files = mutableMapOf<List<String>, MutableSet<String>>()
            fun index(names: MutableMap<List<String>, MutableSet<String>>, label: String, id: String) {
                require(label.isNotBlank() && label.none(Char::isISOControl)) { "Invalid source target name." }
                val key = SourceWords.tokenize(label.lowercase())
                names.getOrPut(key) { linkedSetOf() }.add(id)
            }
            for (id in ids) {
                require(id.isNotBlank() && id == id.trim()) { "Invalid target ID." }
                index(identities, id, id)
                val words = id.replace('-', ' ').replace('_', ' ')
                if (words.isNotBlank()) index(identities, words, id)
                artifacts[id]?.let { file ->
                    require(file == file.trim() && file !in setOf(".", "..") && '/' !in file && '\\' !in file) {
                        "Expected a file name."
                    }
                    index(files, file, id)
                }
            }
            return SourceTargetCatalog(
                identities.mapValues { Collections.unmodifiableSet(it.value) },
                files.mapValues { Collections.unmodifiableSet(it.value) }
            )
        }
    }
}
