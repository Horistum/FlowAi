// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

/**
 * Cursor for a bounded source clause. Keywords are case-insensitive, values
 * retain the source spelling. Periods, slashes, colons and assignment signs
 * belong to operands. Sentence and list boundaries are handled before decoding.
 */
internal class SourceWords(private val tokens: List<String>) {
    constructor(text: String) : this(tokenize(text))

    private var index = 0
    val untouched get() = index == 0
    val finished get() = index == tokens.size
    val remaining: List<String> get() = tokens.subList(index, tokens.size)
    val keyword: String? get() = tokens.getOrNull(index)?.lowercase()

    fun read(): String? = tokens.getOrNull(index)?.also { index++ }

    fun take(vararg alternatives: String): Boolean {
        val word = keyword ?: return false
        if (word !in alternatives) return false
        index++
        return true
    }

    fun name(pattern: Regex): String? =
        tokens.getOrNull(index)?.takeIf(pattern::matches)?.also { index++ }

    /** A catalog label can be several tokens. Its spelling comes from the installed inventory. */
    fun <T> label(inventory: Map<List<String>, T>): T? {
        val entry = inventory.entries.asSequence().filter { (name, _) ->
            name.size <= tokens.size - index && name.indices.all { name[it].equals(tokens[index + it], true) }
        }.maxByOrNull { it.key.size } ?: return null
        index += entry.key.size
        return entry.value
    }

    /** A request verb and its optional indirect object introduce the requested deliverable. */
    fun request(allowBuild: Boolean = false): Boolean {
        val begin = index
        take("please")
        val matched = take("write", "create", "prepare", "generate") || allowBuild && take("build") ||
            take("give") && take("me")
        if (!matched) index = begin
        return matched
    }

    // A determiner needs a noun. A lone token can itself be a case-sensitive identifier.
    fun article() = remaining.size > 1 && take("our", "the", "a", "an")

    /** A restrictive purpose must belong to the author and carry an explicit limiter. */
    fun exclusivePurpose(): Boolean {
        if (!take("we", "i")) return false
        val narrow = take("only", "just")
        if (!take("want", "need")) return false
        val limited = narrow || take("only", "just")
        if (!take("to")) return false
        return limited || take("only", "just")
    }

    companion object {
        private val token = Regex("""[^\s,]+|,""")
        fun tokenize(text: String): List<String> = token.findAll(text).map { it.value }.toList()
    }
}
