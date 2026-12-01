package org.flowlang.frontend.ai

import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.intent.StandardCapability

/** Explicit "then" edges and trailing exclusions. Each check quotes the original, unnormalized input. */
internal object SourceGoalClauses {
    private const val NAME = """([A-Za-z0-9][A-Za-z0-9_-]{0,99})"""
    private const val IMAGE = """([A-Za-z0-9._/-]{1,255}:[A-Za-z0-9_][A-Za-z0-9._-]{0,127})"""
    private val imageComponent = Regex("""[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*""")
    private const val DIRECTORY = """([A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*)"""
    private val whitespace = Regex("""\s+""")
    private val separator = Regex("""(?:(?:\s*[,.;]\s*|\s+)then\s+)|[.;]\s+""", RegexOption.IGNORE_CASE)
    private val build = Regex("""build (?:the )?image $IMAGE(?: from directory $DIRECTORY)?""", RegexOption.IGNORE_CASE)
    private val verify = Regex("""verify resource $NAME""", RegexOption.IGNORE_CASE)
    private val backup = Regex("""back up $NAME to $NAME""", RegexOption.IGNORE_CASE)
    private val prohibition = Regex("""(?:do not|never) (deploy|push(?: the image)?)""", RegexOption.IGNORE_CASE)
    private const val MAX_CLAUSES = 12

    private fun operation(text: String): RequirementSelector? {
        SourceGoalContract.checkoutClause(text)?.let { return it }
        build.matchEntire(text)?.let { match ->
            val image = match.groupValues[1]
            if (image.substringBefore(':').split('/').any { !imageComponent.matches(it) }) return null
            val parameters = mutableMapOf("image" to image)
            match.groups[2]?.let { parameters["path"] = it.value }
            return RequirementSelector(StandardCapability.BUILD_IMAGE, parameters = parameters)
        }
        verify.matchEntire(text)?.let {
            return RequirementSelector(StandardCapability.VERIFY, parameters = mapOf("resource" to it.groupValues[1]))
        }
        backup.matchEntire(text)?.let {
            return RequirementSelector(StandardCapability.BACKUP, parameters = mapOf("subject" to it.groupValues[1], "destination" to it.groupValues[2]))
        }
        return null
    }

    fun inspect(request: AiIntentRequest): SourceGoalCoverage {
        val text = request.userText.trim()
        val source = text.removeSuffix(".")
        val links = separator.findAll(source).take(MAX_CLAUSES).toList()
        val clauses = separator.split(source, MAX_CLAUSES + 1)
        if (clauses.size !in 2..MAX_CLAUSES) return SourceGoalCoverage(null, listOf(text), clauses.size > MAX_CLAUSES)
        val operations = mutableListOf<RequirementSelector>()
        val checks = mutableListOf<RequestRequirement>()
        val uncovered = mutableListOf<String>()
        val forbidden = mutableSetOf<StandardCapability>()
        var target: String? = null
        for ((index, quote) in clauses.withIndex()) {
            val clause = quote.trim().replace(whitespace, " ")
            val action = if (index == 0) SourceGoalContract.stripDeliverable(clause).let {
                target = it.second
                it.first
            } else clause
            val ban = prohibition.matchEntire(action)
            if (ban != null && operations.isNotEmpty()) {
                val capability = if (ban.groupValues[1].equals("deploy", true)) StandardCapability.DEPLOY else StandardCapability.PUSH_IMAGE
                if (forbidden.add(capability)) {
                    checks += RequestRequirement("forbid-${capability.name.lowercase().replace('_', '-')}", quote, ForbiddenCapability(capability))
                    if (capability == StandardCapability.PUSH_IMAGE)
                        checks += RequestRequirement("forbid-build-push", quote, DisabledOption(StandardCapability.BUILD_IMAGE, "push"))
                }
                continue
            }
            val selector = operation(action)
            val ordered = index == 0 || links[index - 1].value.trimEnd().endsWith("then", ignoreCase = true)
            // Overlapping selectors cannot identify distinct occurrences in a candidate.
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
                val relation = links[index - 1].value + quote
                checks += RequestRequirement("order-${number - 1}-$number", relation, RequiredOrdering(before, selector))
            }
            operations += selector
        }
        if (uncovered.isNotEmpty() || operations.isEmpty())
            return SourceGoalCoverage(null, uncovered.ifEmpty { clauses }, operations.isNotEmpty())
        checks.add(0, RequestRequirement("operation-scope", text, ExactOperations(operations)))
        val document = RequestRequirementsDocument(7, request, RequirementOrigin.SOURCE_DECLARED,
            RequirementConfirmation.SOURCE_DEFINED, null, checks)
        return SourceGoalCoverage(SourceGoalContract.Sequence(operations, document, target), emptyList())
    }
}
