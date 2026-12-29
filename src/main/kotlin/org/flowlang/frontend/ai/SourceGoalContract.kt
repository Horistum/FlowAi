// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import com.fasterxml.jackson.annotation.JsonIgnore
import java.net.URI
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.NormalizationMode
import org.flowlang.intent.StandardCapability

data class SourceGoalCoverage @JvmOverloads constructor(
    val contract: SourceGoalContract?,
    val unconsumedClauses: List<String>,
    val partial: Boolean = false,
    val infrastructure: InfrastructureGoal? = null,
    // An embedded phrase can veto a lossy template without declaring a source
    // contract for a longer request that has its own independent review.
    @get:JsonIgnore internal val embeddedOperand: Boolean = false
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
        private val urlSyntax = Regex("""https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/[A-Za-z0-9._~/-]+""", RegexOption.IGNORE_CASE)
        private val branchSyntax = Regex("""[A-Za-z0-9][A-Za-z0-9._/-]{0,199}""")
        private val sentenceBreak = Regex("""\.\s+""")

        private fun requestedTarget(words: SourceWords, targets: SourceTargetCatalog): String? {
            if (!words.request()) return null
            return words.deliverable(targets)
        }

        internal fun listTarget(heading: String, targets: SourceTargetCatalog): String? {
            if (!heading.endsWith(':')) return null
            val label = heading.dropLast(1).trimEnd()
            fun read(request: Boolean): String? {
                val words = SourceWords(label)
                val target = if (request) requestedTarget(words, targets)
                    else words.deliverable(targets, allowArticle = false)
                if (target == null) return null
                if (words.take("for")) {
                    if (!words.take("this", "the")) return null
                    words.take("release")
                    if (!words.take("check", "build")) return null
                }
                return target.takeIf { words.finished }
            }
            // The first word can be either an imperative or part of a registered name.
            val candidates = setOfNotNull(targets.heading(label), read(request = false), read(request = true))
            if (candidates.size > 1) throw SourceTargetCatalog.Ambiguous()
            return candidates.singleOrNull()
        }

        internal fun sentenceTarget(text: String, targets: SourceTargetCatalog): String? {
            val words = SourceWords(text)
            val target = if (words.take("our", "the", "this")) {
                words.take("release", "build")
                if (!words.take("job", "pipeline") || !words.take("needs", "requires")) return null
                words.deliverable(targets)
            } else requestedTarget(words, targets)
            return target?.takeIf { words.finished }
        }

        internal fun workspaceSource(text: String, recognized: () -> Unit): RequirementSelector? {
            val words = SourceWords(text)
            if (!words.take("use")) return null
            val url = words.name(urlSyntax)?.takeIf { it.endsWith(".git") } ?: return null
            if (!words.take("at")) return null
            words.take("branch", "ref")
            val branch = words.name(branchSyntax) ?: return null
            recognized()
            return if (words.finished) checkoutSelector(url, branch) else null
        }

        @JvmOverloads
        fun parse(request: AiIntentRequest, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): SourceGoalContract? =
            inspect(request, targets).contract

        @JvmOverloads
        fun inspect(request: AiIntentRequest, targets: SourceTargetCatalog = SourceTargetCatalog.EMPTY): SourceGoalCoverage {
            if (request.userText.length > 4096) return SourceGoalCoverage(null, listOf(request.userText), partial = true)
            val coverage = try {
                inspectText(request, targets)
            } catch (_: SourceTargetCatalog.Ambiguous) {
                return SourceGoalCoverage(null, listOf(request.userText), partial = true)
            }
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

        private fun inspectText(request: AiIntentRequest, targets: SourceTargetCatalog): SourceGoalCoverage {
            singleCheckout(request, targets)?.let { return SourceGoalCoverage(it, emptyList()) }
            val coverage = SourceGoalClauses.inspect(request, targets)
            if (coverage.contract != null) return coverage
            InfrastructureGoalReader.inspect(request.userText, targets)?.let { return it }
            if (coverage.partial) return coverage
            // A declaration that explicitly allows only one checkout cannot become the first
            // operation in a longer sequence. Preserve the remaining sentence for review.
            val text = request.userText.trim()
            if (unresolvedDeliverable(text, targets)) return SourceGoalCoverage(null, listOf(text), partial = true)
            for (separator in Regex("""[.;,]\s+""").findAll(text).take(4)) {
                if (singleCheckout(request.copy(userText = text.substring(0, separator.range.first)), targets) != null)
                    return SourceGoalCoverage(null, listOf(text.substring(separator.range.last + 1)), partial = true)
            }
            return coverage
        }

        /** Removing a provider must not turn a named deliverable into unrestricted prose. */
        private fun unresolvedDeliverable(text: String, targets: SourceTargetCatalog): Boolean {
            val words = SourceWords(text.removeSuffix("."))
            val requested = words.request(allowBuild = true)
            if (requested && words.deliverable(targets) != null) return true
            words.article()
            val rest = words.remaining
            val container = rest.indexOfFirst { it.lowercase() in SourceWords.containers }
            if (container > 0) {
                // Recheck the structure without the unknown name. Its absence
                // cannot turn the explicit tool into a target or erase the scope.
                val unnamed = rest.drop(container).joinToString(" ")
                if (InfrastructureGoalReader.inspect(unnamed, SourceTargetCatalog.EMPTY)?.infrastructure != null) return true
            }
            // A removed artifact can have spaces and any extension. Look for
            // a complete action, within the opening sentence, after its name.
            val statement = sentenceBreak.split(rest.joinToString(" "), limit = 2).first()
            val tokens = SourceWords.tokenize(statement)
            if (container < 0 && InfrastructureGoalReader.hasUnresolvedPlacement(tokens)) return true
            if (!requested && container <= 0) return false
            for (i in 1 until tokens.lastIndex) {
                if (!requested && i != container + 1) continue
                when (tokens[i].lowercase()) {
                    "with", "containing" -> if (singleOperation(SourceWords(tokens.drop(i + 1)))) return true
                    "to", "that" -> {
                        val action = tokens.drop(i + 1).joinToString(" ")
                        if (SourceGoalClauses.startsWithOperation(action)) return true
                    }
                }
            }
            return false
        }

        internal fun stripDeliverable(text: String, targets: SourceTargetCatalog): Pair<String, String?> {
            val words = SourceWords(text)
            val target = requestedTarget(words, targets)
            if (target == null || !words.take("to", "that") || words.finished) return text to null
            return words.remaining.joinToString(" ") to target
        }

        private fun singleCheckout(request: AiIntentRequest, targets: SourceTargetCatalog): Checkout? {
            val text = request.userText.trim()
            // The declaration, its operands and any exclusivity claim must be fully consumed.
            val statements = sentenceBreak.split(text.removeSuffix("."), limit = 4).iterator()
            val words = SourceWords(statements.next())
            val target = requestedTarget(words, targets)
            if (target == null && !words.untouched) return null
            val selection = if (target != null && words.take("with", "containing")) {
                if (!singleOperation(words) || !statements.hasNext()) return null
                declaredCheckout(SourceWords(statements.next()))
            } else {
                if (target != null && !words.take("to", "that")) return null
                checkoutClause(words)
            } ?: return null
            if (statements.hasNext() && !exclusiveScope(SourceWords(statements.next()))) return null
            if (statements.hasNext()) return null
            val (url, branch) = selection.parameters.getValue("url") to selection.parameters.getValue("branch")
            val capability = StandardCapability.CHECKOUT
            val selector = RequirementSelector(capability)
            val checks = listOf(
                RequestRequirement("checkout-scope", text, SoleOperation(capability)),
                RequestRequirement("checkout-url", url, LiteralParameter(selector, "url", url)),
                RequestRequirement("checkout-branch", branch, LiteralParameter(selector, "branch", branch))
            )
            return Checkout(selection, RequestRequirementsDocument(6, request, RequirementOrigin.SOURCE_DECLARED,
                RequirementConfirmation.SOURCE_DEFINED, null, checks), target)
        }

        private fun singleOperation(words: SourceWords): Boolean {
            if (!words.take("one")) {
                words.take("a")
                if (!words.take("single")) return false
            }
            words.take("git")
            return words.take("checkout") && words.finished
        }

        private enum class ScopeRole { CHECKOUT, EXCLUSIVE }

        /** Resolve both sides independently. A statement about another task cannot narrow the scope. */
        private fun exclusiveScope(words: SourceWords): Boolean {
            val sides = words.remaining
            val split = sides.indexOfFirst { it.equals("is", true) }
            if (split !in 1 until sides.lastIndex) return false
            val subject = scopeRole(SourceWords(sides.take(split))) ?: return false
            val predicate = scopeRole(SourceWords(sides.drop(split + 1))) ?: return false
            return subject != predicate
        }

        private fun scopeRole(words: SourceWords): ScopeRole? {
            val sourceAction = words.take("fetching", "retrieving")
            val referenced = words.take("this", "that", "the")
            val role = when {
                sourceAction -> {
                    if (!referenced || !words.take("source", "repository")) return null
                    ScopeRole.CHECKOUT
                }
                words.take("only", "sole", "single") -> {
                    if (!words.take("step", "operation", "action", "task")) return null
                    ScopeRole.EXCLUSIVE
                }
                words.take("entire", "whole") -> {
                    if (!words.take("job", "workflow", "pipeline")) return null
                    ScopeRole.EXCLUSIVE
                }
                referenced -> {
                    words.take("git")
                    if (!words.take("checkout")) return null
                    ScopeRole.CHECKOUT
                }
                else -> return null
            }
            return role.takeIf { words.finished }
        }

        /** Each declared field belongs to exactly one role, independent of declaration order. */
        private fun declaredCheckout(words: SourceWords): RequirementSelector? {
            var url: String? = null
            var branch: String? = null
            do {
                words.take("the")
                when {
                    words.take("branch") -> {
                        if (branch != null || !words.take("is")) return null
                        branch = words.name(branchSyntax) ?: return null
                    }
                    words.take("source", "repository") -> {
                        words.take("url")
                        if (url != null || !words.take("is")) return null
                        url = words.name(urlSyntax) ?: return null
                    }
                    else -> return null
                }
            } while (words.take("and"))
            if (!words.finished || url == null || branch == null) return null
            return checkoutSelector(url, branch)
        }

        internal fun checkoutClause(text: String, recognized: () -> Unit): RequirementSelector? =
            checkoutClause(SourceWords(text), recognized)

        private fun checkoutClause(words: SourceWords, recognized: () -> Unit = {}): RequirementSelector? {
            if (!words.take("fetch", "fetches") && !(words.take("check", "checks") && words.take("out"))) return null
            val url: String
            val branch: String
            if (words.keyword == "branch" || words.keyword == "the") {
                words.take("the")
                if (!words.take("branch")) return null
                branch = words.name(branchSyntax) ?: return null
                if (!words.take("from")) return null
                url = words.name(urlSyntax) ?: return null
            } else {
                url = words.name(urlSyntax) ?: return null
                if (!words.take("on", "at")) return null
                words.take("the")
                if (!words.take("branch")) return null
                branch = words.name(branchSyntax) ?: return null
            }
            recognized()
            return if (words.finished) checkoutSelector(url, branch) else null
        }

        internal fun validRepository(url: String): Boolean {
            if (!urlSyntax.matches(url)) return false
            val uri = runCatching { URI(url) }.getOrNull() ?: return false
            return !uri.host.isNullOrBlank() && uri.port <= 65535 && !uri.path.endsWith('/') && !uri.path.endsWith('.')
        }

        internal fun validRevision(branch: String): Boolean =
            branchSyntax.matches(branch) && branch != "HEAD" && !branch.endsWith('.') && !branch.contains("..") &&
                branch.split('/').none { it.isEmpty() || it.startsWith('.') || it.endsWith(".lock") }

        private fun checkoutSelector(url: String, branch: String): RequirementSelector? {
            if (!validRepository(url) || !validRevision(branch)) return null
            return RequirementSelector(StandardCapability.CHECKOUT, parameters = mapOf("url" to url, "branch" to branch))
        }
    }
}
