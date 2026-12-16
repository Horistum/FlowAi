// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import java.net.URI
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.intent.StandardCapability
import org.flowlang.io.BoundedIo
import org.flowlang.serialization.FlowJson

data class SourceGoalCoverage(
    val contract: SourceGoalContract?,
    val unconsumedClauses: List<String>,
    val partial: Boolean = false,
    val infrastructure: InfrastructureGoal? = null
)

/** Only complete readings of the original request can become compiler-owned obligations. */
sealed interface SourceGoalContract {
    val requirements: RequestRequirementsDocument
    val target: String?

    data class Checkout(val operation: RequirementSelector, override val requirements: RequestRequirementsDocument,
                        override val target: String?) : SourceGoalContract
    data class Sequence(val operations: List<RequirementSelector>, override val requirements: RequestRequirementsDocument,
                        override val target: String?) : SourceGoalContract

    /** The ordered checks are the only operation inventory for a fully bound request. */
    data class Scoped(override val requirements: RequestRequirementsDocument, override val target: String?) : SourceGoalContract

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
        private val deliverable = Regex("""^${PREFIX}${targetPhrase} (?:to |that )""", RegexOption.IGNORE_CASE)
        private val listHeading = Regex("""(?:${PREFIX})?$targetPhrase(?: for (?:this|the) (?:release )?(?:check|build))?:""", RegexOption.IGNORE_CASE)
        internal fun listTarget(heading: String): String? =
            listHeading.matchEntire(heading)?.groups?.get("target")?.value?.let { targets.getValue(it.lowercase()) }

        private val deliverableSentence = Regex(
            """(?:(?:our|the|this) (?:release |build )?(?:job|pipeline) (?:needs|requires) (?:a |an )?|${PREFIX})$targetPhrase""",
            RegexOption.IGNORE_CASE
        )
        internal fun sentenceTarget(text: String): String? =
            deliverableSentence.matchEntire(text)?.groups?.get("target")?.value?.let { targets.getValue(it.lowercase()) }

        private val workspaceSource = Regex("""use $URL at (?:branch |ref )?$BRANCH""", RegexOption.IGNORE_CASE)
        internal fun workspaceSource(text: String): RequirementSelector? {
            val match = workspaceSource.matchEntire(text) ?: return null
            if (!match.groups["url"]!!.value.endsWith(".git")) return null
            return checkoutSelector(match)
        }

        internal fun deliverableTarget(phrase: String): String? = targets[phrase.lowercase()]

        private val whitespace = Regex("""\s+""")
        private val checkoutForms = listOf(
            """$ACTION $URL (?:on|at) (?:the )?branch $BRANCH""",
            """$ACTION (?:the )?branch $BRANCH from $URL"""
        )
        private val checkoutClauses = checkoutForms.map { Regex(it, RegexOption.IGNORE_CASE) }
        private val patterns = (listOf(
            "$declaration$SOURCE_FIELD and $BRANCH_FIELD$ONLY",
            "$declaration$BRANCH_FIELD and $SOURCE_FIELD$ONLY"
        ) + checkoutForms.map { "$destination$it$ONLY" }).map { Regex(it, RegexOption.IGNORE_CASE) }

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

        fun parse(request: AiIntentRequest): SourceGoalContract? = inspect(request).contract

        fun inspect(request: AiIntentRequest): SourceGoalCoverage {
            if (request.userText.length > 4096) return SourceGoalCoverage(null, listOf(request.userText), partial = true)
            val coverage = inspectText(request)
            request.context.operationScope?.let { hint ->
                val partial = SourceGoalCoverage(null, listOf(request.userText), partial = true)
                if (request.mode != NormalizationMode.DRAFT || request.context.copy(operationScope = null, target = null) != AiIntentContext() ||
                    !hint.implementation.matches(Regex("[A-Za-z][A-Za-z0-9_-]{0,79}")) ||
                    hint.subject.codePointCount(0, hint.subject.length) !in 1..160 || hint.subject.isBlank() || hint.subject.any(Char::isISOControl)) return partial
                if (coverage.contract != null) return partial
                val source = coverage.infrastructure
                if (source != null) return if (source.cluster == hint.subject && source.implementation.equals(hint.implementation, true)) coverage else partial
                if (coverage.partial) return partial
                return partial.copy(infrastructure = InfrastructureGoal(hint.subject, hint.implementation, null, null, null, null, null))
            }
            if ((coverage.contract != null || coverage.partial) &&
                (request.mode != NormalizationMode.DRAFT || request.context.copy(target = null) != AiIntentContext())) {
                // A context-qualified instruction needs combined review. It must not fall through
                // to the legacy path for requests with no recognized source obligations.
                return SourceGoalCoverage(null, listOf(request.userText), partial = true)
            }
            return coverage
        }

        private fun inspectText(request: AiIntentRequest): SourceGoalCoverage {
            singleCheckout(request)?.let { return SourceGoalCoverage(it, emptyList()) }
            val coverage = SourceGoalClauses.inspect(request)
            if (coverage.contract != null) return coverage
            InfrastructureGoalReader.inspect(request.userText)?.let { return it }
            if (coverage.partial) return coverage
            // A declaration that explicitly allows only one checkout cannot become the first
            // operation in a longer sequence. Preserve the remaining sentence for review.
            val text = request.userText.trim()
            for (separator in Regex("""[.;,]\s+""").findAll(text).take(4)) {
                if (singleCheckout(request.copy(userText = text.substring(0, separator.range.first))) != null)
                    return SourceGoalCoverage(null, listOf(text.substring(separator.range.last + 1)), partial = true)
            }
            return coverage
        }

        internal fun stripDeliverable(text: String): Pair<String, String?> {
            val match = deliverable.find(text) ?: return text to null
            return text.substring(match.range.last + 1) to targets.getValue(match.groups["target"]!!.value.lowercase())
        }

        private fun singleCheckout(request: AiIntentRequest): Checkout? {
            val text = request.userText.trim()
            // Normalize whitespace only for syntax recognition; keep the original quote in the evidence.
            val sentence = text.replace(whitespace, " ")
            // A terminating period is punctuation; it is illegal at the end of a Git branch name.
            val input = sentence.removeSuffix(".")
            val match = patterns.firstNotNullOfOrNull { it.matchEntire(input) } ?: return null
            val selection = checkoutSelector(match) ?: return null
            val (url, branch) = selection.parameters.getValue("url") to selection.parameters.getValue("branch")
            val target = match.groups["target"]?.value?.let { targets.getValue(it.lowercase()) }
            val selector = RequirementSelector(StandardCapability.CHECKOUT)
            val checks = listOf(
                RequestRequirement("checkout-scope", text, SoleOperation(selector.capability)),
                RequestRequirement("checkout-url", url, LiteralParameter(selector, "url", url)),
                RequestRequirement("checkout-branch", branch, LiteralParameter(selector, "branch", branch))
            )
            return Checkout(selection, RequestRequirementsDocument(6, request, RequirementOrigin.SOURCE_DECLARED,
                RequirementConfirmation.SOURCE_DEFINED, null, checks), target)
        }

        internal fun checkoutClause(text: String): RequirementSelector? =
            checkoutClauses.firstNotNullOfOrNull { it.matchEntire(text)?.let(::checkoutSelector) }

        private fun checkoutSelector(match: MatchResult): RequirementSelector? {
            val branch = match.groups["branch"]!!.value
            val url = match.groups["url"]!!.value
            val uri = runCatching { URI(url) }.getOrNull() ?: return null
            if (uri.host.isNullOrBlank() || uri.port > 65535 || uri.path.endsWith('/') || uri.path.endsWith('.') ||
                branch == "HEAD" || branch.endsWith('.') || branch.contains("..") ||
                branch.split('/').any { it.isEmpty() || it.startsWith('.') || it.endsWith(".lock") }) return null

            return RequirementSelector(StandardCapability.CHECKOUT, parameters = mapOf("url" to url, "branch" to branch))
        }
    }
}
