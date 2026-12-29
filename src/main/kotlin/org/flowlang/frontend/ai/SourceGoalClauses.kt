// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.intent.SourceCapabilityLabels
import org.flowlang.intent.StandardCapability
import org.flowlang.intent.OperationCapability
import org.flowlang.intent.ModuleCapability

/** Linear instructions. Evidence uses slices of the original request, including the ordering marker. */
internal object SourceGoalClauses {
    private val name = Regex("""[\p{L}\p{N}][\p{L}\p{M}\p{N}_-]{0,99}""")
    // Broad enough to reserve malformed selectors. OperationSequence validates both names.
    private val selectorToken = Regex("""[A-Za-z_-][A-Za-z0-9_-]*\.[A-Za-z0-9_.-]*""")
    private val whitespace = Regex("""\s+""")
    private val separator = Regex("""(?:(?:\s*[,.;]\s*|\s+)then\s+)|[.;]\s+""", RegexOption.IGNORE_CASE)
    private val listItem = Regex("""(?m)^[ \t]*(\d{1,4})[.)][ \t]+""")
    private const val MAX_CLAUSES = 12

    /** Recognize a complete operand even when a remaining qualifier prevents acceptance. */
    private fun operation(text: String, recognized: () -> Unit): RequirementSelector? {
        if ('=' in text) return SourceArguments.read(SourceWords.tokenize(text), recognized)?.portable()
        SourceGoalContract.checkoutClause(text, recognized)?.let { return it }
        SourceImageBuild.operation(text, recognized)?.let { return it }
        val words = SourceWords(text)
        val selection = when {
            words.take("verify") -> {
                words.take("the")
                if (!words.take("resource")) return null
                val resource = words.name(name) ?: return null
                RequirementSelector(StandardCapability.VERIFY, parameters = mapOf("resource" to resource))
            }
            words.take("backup") || words.take("back") && words.take("up") -> {
                val subject = words.name(name) ?: return null
                if (!words.take("to")) return null
                val destination = words.name(name) ?: return null
                RequirementSelector(StandardCapability.BACKUP, parameters = mapOf("subject" to subject, "destination" to destination))
            }
            else -> return null
        }
        recognized()
        return selection.takeIf { words.finished }
    }

    /** A selector identifies a binding, never a capability or a placement. */
    private fun namedOperation(text: String, position: Int, recognized: () -> Unit): OperationOccurrence? {
        val words = SourceWords(text)
        if (!words.take("use")) return null
        // A URL, path, dotted assignment or quoted name cannot select an action.
        val selector = words.name(selectorToken) ?: return null
        recognized()
        val args = SourceArguments.read(words.remaining, allowEmpty = true) ?: return null
        return OperationOccurrence(position, args.capability, selector.substringBefore('.'), selector.substringAfter('.'),
            args.literals, args.references).takeIf(OperationSequence::valid)
    }

    fun startsWithOperation(text: String): Boolean {
        val first = sentences(text).first().words
        var recognized = false
        namedOperation(first, 1) { recognized = true }
        operation(first) { recognized = true }
        return recognized || InfrastructureGoalReader.hasScopeMarker(first)
    }

    private data class Clause(val text: String, val marker: String, val ordered: Boolean) {
        val words get() = text.trim().replace(whitespace, " ")
    }

    fun inspect(request: AiIntentRequest, targets: SourceTargetCatalog): SourceGoalCoverage {
        val text = request.userText.trim()
        val items = listItem.findAll(text).take(MAX_CLAUSES + 1).toList()
        if (items.isEmpty()) {
            val clauses = sentences(withoutSentencePeriod(text))
            val target = SourceGoalContract.sentenceTarget(clauses.first().words, targets)
            return if (target == null) readClauses(request, clauses, null, targets)
                else readClauses(request, clauses.drop(1), target, targets)
        }
        val heading = text.take(items.first().range.first).trim()
        val target = SourceGoalContract.listTarget(heading, targets)
        if (items.size > MAX_CLAUSES || (heading.isNotEmpty() && target == null) ||
            items.withIndex().any { (index, item) -> item.groupValues[1] != (index + 1).toString() })
            return SourceGoalCoverage(null, listOf(text), partial = true)
        val clauses = items.mapIndexed { index, item ->
            val end = items.getOrNull(index + 1)?.range?.first ?: text.length
            Clause(withoutSentencePeriod(text.substring(item.range.last + 1, end).trimEnd()), item.value, true)
        }
        return readClauses(request, clauses, target, targets)
    }

    private val dotComponent = Regex("""(?:^|[\s/])\.{1,2}$""")

    private fun withoutSentencePeriod(text: String): String =
        if (dotComponent.containsMatchIn(text)) text else text.removeSuffix(".")

    private fun sentences(text: String): List<Clause> {
        val clauses = mutableListOf<Clause>()
        var start = 0
        var marker = ""
        fun append(end: Int) {
            clauses += Clause(text.substring(start, end), marker, start == 0 || marker.trimEnd().endsWith("then", true))
        }
        for (link in separator.findAll(text).take(MAX_CLAUSES)) {
            val end = link.range.first
            // A standalone "." or ".." before the next sentence still names a path.
            val keepDot = link.value.startsWith('.') && dotComponent.containsMatchIn(text.substring(start, end + 1))
            append(if (keepDot) end + 1 else end)
            start = link.range.last + 1
            marker = link.value
        }
        append(text.length)
        return clauses
    }

    private fun excludedCapability(action: String, operations: List<RequirementSelector>): OperationCapability? {
        SourceCapabilityLabels.denied(SourceWords.tokenize(action))?.let { return it }
        if (SourceImageBuild.localOnly(action) && operations.lastOrNull()?.capability == StandardCapability.BUILD_IMAGE &&
            operations.count { it.capability == StandardCapability.BUILD_IMAGE } == 1)
            return StandardCapability.PUSH_IMAGE
        return null
    }

    private fun readClauses(
        request: AiIntentRequest, clauses: List<Clause>, headingTarget: String?, targets: SourceTargetCatalog
    ): SourceGoalCoverage {
        if (clauses.isEmpty() || clauses.size > MAX_CLAUSES) return SourceGoalCoverage(null, listOf(request.userText.trim()), partial = true)
        val operations = mutableListOf<RequirementSelector>()
        var boundCount = 0
        var namedCount = 0
        val checks = mutableListOf<RequestRequirement>()
        val uncovered = mutableListOf<String>()
        val forbidden = mutableSetOf<OperationCapability>()
        var target = headingTarget
        var recognized = false
        var embedded = false
        var workspaceIndex: Int? = null
        for ((index, clause) in clauses.withIndex()) {
            // A complete opening operand claims the start of the declaration. Later
            // prose fragments alone cannot claim unrelated preceding sentences.
            val onOperand = { if (index == 0) recognized = true else embedded = true }
            val quote = clause.text
            val words = clause.words
            val action = if (index == 0 && headingTarget == null) SourceGoalContract.stripDeliverable(words, targets).let {
                target = it.second
                it.first
            } else words
            val capability = excludedCapability(action, operations)
            if (capability != null) {
                if (capability is ModuleCapability && namedCount == 0) {
                    uncovered += quote
                    recognized = true
                    continue
                }
                if (forbidden.add(capability)) {
                    val key = if (capability is ModuleCapability) "module-$index" else capability.name.lowercase().replace('_', '-')
                    checks += RequestRequirement("forbid-$key", quote, ForbiddenCapability(capability))
                    if (capability == StandardCapability.PUSH_IMAGE)
                        checks += RequestRequirement("forbid-build-push", quote, DisabledOption(StandardCapability.BUILD_IMAGE, "push"))
                }
                recognized = true
                continue
            }
            val named = namedOperation(action, boundCount + 1, onOperand)
            val bound = named ?: InfrastructureGoalReader.scopedOperation(action, boundCount + 1) { operation(it, onOperand) }
            if (bound != null) {
                recognized = true
                if (!clause.ordered || forbidden.isNotEmpty()) uncovered += quote
                else {
                    boundCount++
                    if (named != null) namedCount++
                    checks += RequestRequirement("operation-$boundCount", clause.marker + quote, bound)
                }
                continue
            }
            if (InfrastructureGoalReader.hasScopeMarker(action)) recognized = true
            // Unowned assignments can veto a lossy template. They do not
            // establish an operation or pre-empt independent scope review.
            if ('=' in action) embedded = true
            val source = SourceGoalContract.workspaceSource(action, onOperand)
            // "Use URL at REF" names a source, not an unconditional extra checkout.
            // A following build with a workspace path is its consumer.
            val suppliesWorkspace = source != null && clauses.getOrNull(index + 1)?.let {
                SourceImageBuild.operation(it.words)?.parameters?.containsKey("path")
            } == true
            val selector = if (suppliesWorkspace) source else operation(action, onOperand)
            if (selector != null || source != null) recognized = true
            val consumesWorkspace = workspaceIndex == index - 1
            val ordered = index == 0 || clause.ordered || consumesWorkspace
            val overlaps = selector != null && operations.any { other ->
                other.capability == selector.capability && other.parameters.none { (key, value) ->
                    selector.parameters[key]?.let { it != value } == true
                }
            }
            if (selector == null || !ordered || overlaps || forbidden.isNotEmpty()) {
                uncovered += quote
                continue
            }
            val number = operations.size + 1
            checks += RequestRequirement("operation-$number", quote, CapabilityCount(selector, 1, 1))
            operations.lastOrNull()?.let { before ->
                val relation = if (consumesWorkspace && !clause.ordered) clauses[index - 1].text + clause.marker + quote else clause.marker + quote
                checks += RequestRequirement("order-${number - 1}-$number", relation, RequiredOrdering(before, selector))
            }
            if (suppliesWorkspace) workspaceIndex = index
            operations += selector
        }
        // A scope cannot implicitly extend over a neighboring unscoped instruction.
        if (boundCount > 0) {
            if (namedCount in 1 until boundCount || operations.isNotEmpty() || uncovered.isNotEmpty())
                return SourceGoalCoverage(null, uncovered.ifEmpty { clauses.map { it.text } }, partial = true)
            val document = RequestRequirementsDocument(9, request, RequirementOrigin.SOURCE_DECLARED,
                RequirementConfirmation.SOURCE_DEFINED, null, checks)
            return SourceGoalCoverage(SourceGoalContract.Scoped(document, target), emptyList())
        }
        if (uncovered.isNotEmpty() || operations.isEmpty())
            return SourceGoalCoverage(null, uncovered.ifEmpty { clauses.map { it.text } }, recognized || target != null,
                embeddedOperand = embedded && !recognized && target == null)
        checks.add(0, RequestRequirement("operation-scope", request.userText.trim(), ExactOperations(operations)))
        val document = RequestRequirementsDocument(7, request, RequirementOrigin.SOURCE_DECLARED,
            RequirementConfirmation.SOURCE_DEFINED, null, checks)
        return SourceGoalCoverage(SourceGoalContract.Sequence(operations, document, target), emptyList())
    }
}
