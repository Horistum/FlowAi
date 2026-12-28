// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.intent.StandardCapability

/** Source literals for a local workspace build. Preserve their original spelling in the contract. */
internal object SourceImageBuild {
    private val imageComponent = Regex("""[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*""")
    private val registry = Regex("""[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*""")
    private val tag = Regex("""[A-Za-z0-9_][A-Za-z0-9._-]{0,127}""")
    private val path = Regex("""[A-Za-z0-9._/-]+""")

    private fun buildReference(words: SourceWords): Boolean =
        words.take("it") || words.take("the", "this") && words.take("image", "build")

    /** A reason is redundant only when it restates the success of the same build. */
    fun localOnly(text: String): Boolean {
        val words = SourceWords(text)
        if (!words.take("keep", "retain") || !buildReference(words) || !words.take("local")) return false
        if (words.finished) return true
        if (!words.take(",") || !words.exclusivePurpose() || !words.take("check", "verify")) return false
        words.take("that")
        return buildReference(words) && words.take("builds") && words.finished
    }

    fun operation(text: String, recognized: () -> Unit = {}): RequirementSelector? {
        val words = SourceWords(text)
        if (!words.take("build")) return null
        if (words.take("the")) {
            if (!words.take("image")) return null
        } else words.take("image")
        val image = words.read()?.takeIf(::validImage) ?: return null
        recognized()
        val parameters = mutableMapOf("image" to image)
        if (!words.finished) {
            val directory = when {
                words.take("from") -> {
                    if (!words.take("directory")) return null
                    words.name(path)
                }
                words.take("using") -> {
                    val operand = words.name(path) ?: return null
                    if (!words.take("as")) return null
                    words.take("the")
                    if (!words.take("build") || !words.take("context")) return null
                    operand
                }
                else -> null
            } ?: return null
            if (!words.finished || !validDirectory(directory)) return null
            parameters["path"] = directory
        }
        return RequirementSelector(StandardCapability.BUILD_IMAGE, parameters = parameters)
    }

    fun validDirectory(directory: String): Boolean =
        path.matches(directory) && !directory.startsWith('/') && !directory.removePrefix("./").startsWith('-') &&
            directory.split('/').none { it == ".." }

    fun validImage(image: String): Boolean {
        val name = image.substringBeforeLast(':', "")
        if (name.length !in 1..255 || !tag.matches(image.substringAfterLast(':'))) return false
        val parts = name.split('/')
        if (':' !in parts.first()) return parts.all(imageComponent::matches)
        val host = parts.first().substringBefore(':')
        val port = parts.first().substringAfter(':')
        return parts.size > 1 && registry.matches(host) && port.length in 1..5 && port.all { it in '0'..'9' } &&
            port.toInt() in 1..65535 && parts.drop(1).all(imageComponent::matches)
    }
}
