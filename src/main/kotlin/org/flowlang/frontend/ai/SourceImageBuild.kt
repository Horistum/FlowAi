// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.intent.StandardCapability

/** Source literals for a local workspace build. Preserve their original spelling in the contract. */
internal object SourceImageBuild {
    private val build = Regex("""build (?:(?:the )?image )?(\S+)(?: from directory (\S+)| using (\S+) as (?:the )?build context)?""", RegexOption.IGNORE_CASE)
    private val imageComponent = Regex("""[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*""")
    private val registry = Regex("""[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*""")
    private val tag = Regex("""[A-Za-z0-9_][A-Za-z0-9._-]{0,127}""")
    private val path = Regex("""[A-Za-z0-9._/-]+""")
    private val keepLocal = Regex(
        """keep (?:it|the (?:image|build)) local(?:, (?:we|I) only (?:want|need) to (?:check|verify) (?:that )?it builds)?""",
        RegexOption.IGNORE_CASE
    )
    fun localOnly(text: String): Boolean = keepLocal.matches(text)

    fun operation(text: String): RequirementSelector? {
        val match = build.matchEntire(text) ?: return null
        val image = match.groupValues[1]
        if (!validImage(image)) return null
        val parameters = mutableMapOf("image" to image)
        val directory = (match.groups[2] ?: match.groups[3])?.value
        if (directory != null) {
            if (!path.matches(directory) || directory.startsWith('/') || directory.removePrefix("./").startsWith('-') ||
                directory.split('/').any { it == ".." }) return null
            parameters["path"] = directory
        }
        return RequirementSelector(StandardCapability.BUILD_IMAGE, parameters = parameters)
    }

    private fun validImage(image: String): Boolean {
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
