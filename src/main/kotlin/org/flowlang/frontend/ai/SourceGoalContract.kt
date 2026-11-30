package org.flowlang.frontend.ai

import java.net.URI
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.intent.StandardCapability

/** A complete, bounded source sentence. Candidate text and model decisions never enter this reader. */
data class SourceGoalContract(val operation: RequirementSelector, val requirements: RequestRequirementsDocument, val target: String?) {
    companion object {
        private const val URL = """(?<url>https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/[A-Za-z0-9._~/-]+)"""
        private const val BRANCH = """(?<branch>[A-Za-z0-9][A-Za-z0-9._/-]{0,199})"""
        private const val TARGET = """(?<target>Jenkinsfile|Jenkins pipeline|GitHub Actions workflow)"""
        private const val PREFIX = """(?:give me|write|create|prepare|generate) (?:a |an )?"""
        private const val SOURCE_FIELD = """(?:the )?(?:source|repository|repository URL) is $URL"""
        private const val BRANCH_FIELD = """(?:the )?branch is $BRANCH"""
        private const val DECLARATION = """${PREFIX}${TARGET} (?:with|containing) (?:one|a single) (?:Git )?checkout[.] """
        private const val ACTION = """(?:check out|checks out|fetch|fetches)"""
        private const val DESTINATION = """(?:${PREFIX}${TARGET} (?:to |that ))?"""
        private const val ONLY = """(?:[.] (?:fetching this source|(?:this|that|the) checkout) is the (?:only step|entire job))?"""
        private val whitespace = Regex("""\s+""")
        private val patterns = listOf(
            "$DECLARATION$SOURCE_FIELD and $BRANCH_FIELD$ONLY",
            "$DECLARATION$BRANCH_FIELD and $SOURCE_FIELD$ONLY",
            """$DESTINATION$ACTION $URL (?:on|at) (?:the )?branch $BRANCH$ONLY""",
            """$DESTINATION$ACTION (?:the )?branch $BRANCH from $URL$ONLY"""
        ).map { Regex(it, RegexOption.IGNORE_CASE) }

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

            val target = when (match.groups["target"]?.value?.lowercase()) {
                "jenkinsfile", "jenkins pipeline" -> "jenkins"
                "github actions workflow" -> "github-actions"
                else -> null
            }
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
