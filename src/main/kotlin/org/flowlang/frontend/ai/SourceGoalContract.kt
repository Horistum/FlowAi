package org.flowlang.frontend.ai

import java.net.URI
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.intent.StandardCapability
import org.flowlang.io.BoundedIo
import org.flowlang.serialization.FlowJson

/** A complete, bounded source sentence. Candidate text and model decisions never enter this reader. */
data class SourceGoalContract(val operation: RequirementSelector, val requirements: RequestRequirementsDocument, val target: String?) {
    companion object {
        private const val URL = """(?<url>https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/[A-Za-z0-9._~/-]+)"""
        private const val BRANCH = """(?<branch>[A-Za-z0-9][A-Za-z0-9._/-]{0,199})"""
        private const val TARGET_NAMES = "targets/authoring/checkout-deliverables-v1.json"
        private val targets = loadTargetNames()
        private val targetPhrase = targets.keys.joinToString("|", "(?<target>", ")") { Regex.escape(it) }
        private const val PREFIX = """(?:give me|write|create|prepare|generate) (?:a |an )?"""
        private const val SOURCE_FIELD = """(?:the )?(?:source|repository|repository URL) is $URL"""
        private const val BRANCH_FIELD = """(?:the )?branch is $BRANCH"""
        private val declaration = """${PREFIX}${targetPhrase} (?:with|containing) (?:one|a single) (?:Git )?checkout[.] """
        private const val ACTION = """(?:check out|checks out|fetch|fetches)"""
        private val destination = """(?:${PREFIX}${targetPhrase} (?:to |that ))?"""
        private const val ONLY = """(?:[.] (?:fetching this source|(?:this|that|the) checkout) is the (?:only step|entire job))?"""
        private val whitespace = Regex("""\s+""")
        private val patterns = listOf(
            "$declaration$SOURCE_FIELD and $BRANCH_FIELD$ONLY",
            "$declaration$BRANCH_FIELD and $SOURCE_FIELD$ONLY",
            """$destination$ACTION $URL (?:on|at) (?:the )?branch $BRANCH$ONLY""",
            """$destination$ACTION (?:the )?branch $BRANCH from $URL$ONLY"""
        ).map { Regex(it, RegexOption.IGNORE_CASE) }

        private fun loadTargetNames(): Map<String, String> {
            val text = checkNotNull(SourceGoalContract::class.java.classLoader.getResourceAsStream(TARGET_NAMES)) {
                "Missing source-goal target vocabulary: $TARGET_NAMES"
            }.use { BoundedIo.decodeUtf8(BoundedIo.readBytes(it, 8192)) }
            val document = FlowJson.readTree(text, TARGET_NAMES)
            require(document.isObject && document.size() in 1..64)
            val names = mutableMapOf<String, String>()
            for ((phrase, id) in document.fields()) {
                require(phrase.matches(Regex("[A-Za-z][A-Za-z0-9 -]{0,79}")) &&
                    id.isTextual && id.asText().matches(Regex("[a-z][a-z0-9-]{0,63}")))
                require(names.put(phrase.lowercase(), id.asText()) == null) { "Duplicate deliverable name: $phrase" }
            }
            return names
        }

        fun parse(request: AiIntentRequest): SourceGoalContract? {
            if (request.userText.length > 4096 || request.mode != NormalizationMode.DRAFT ||
                request.context.copy(target = null) != AiIntentContext()) return null
            val text = request.userText.trim()
            // Normalize whitespace only for syntax recognition; keep the original quote in the evidence.
            val sentence = text.replace(whitespace, " ")
            // A terminating period is punctuation; it is illegal at the end of a Git branch name.
            val input = sentence.removeSuffix(".")
            val match = patterns.firstNotNullOfOrNull { it.matchEntire(input) } ?: return null
            val branch = match.groups["branch"]!!.value
            val url = match.groups["url"]!!.value
            val uri = runCatching { URI(url) }.getOrNull() ?: return null
            if (uri.host.isNullOrBlank() || uri.port > 65535 || uri.path.endsWith('/') || uri.path.endsWith('.') ||
                branch == "HEAD" || branch.endsWith('.') || branch.contains("..") ||
                branch.split('/').any { it.isEmpty() || it.startsWith('.') || it.endsWith(".lock") }) return null

            val target = match.groups["target"]?.value?.let { targets.getValue(it.lowercase()) }
            val selector = RequirementSelector(StandardCapability.CHECKOUT)
            val checks = listOf(
                RequestRequirement("checkout-scope", text, SoleOperation(selector.capability)),
                RequestRequirement("checkout-url", url, LiteralParameter(selector, "url", url)),
                RequestRequirement("checkout-branch", branch, LiteralParameter(selector, "branch", branch))
            )
            return SourceGoalContract(selector.copy(parameters = mapOf("url" to url, "branch" to branch)),
                RequestRequirementsDocument(6, request, RequirementOrigin.SOURCE_DECLARED,
                    RequirementConfirmation.SOURCE_DEFINED, null, checks), target)
        }
    }
}
