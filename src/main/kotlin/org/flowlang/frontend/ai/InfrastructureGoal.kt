// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.intent.IntentStructure
import org.flowlang.intent.StandardCapability

/** Source literals for one operation. The historical cluster fields also carry other environments. */
data class InfrastructureGoal(
    val cluster: String,
    val implementation: String,
    val clusterState: String?,
    val clusterRole: String?,
    val operation: String?,
    val managedResource: String?,
    val orchestrationTarget: String?,
    val following: List<InfrastructureGoal> = emptyList()
)

/** Compose a deliverable, tool, location and operation; only the compiler inventory decides availability. */
internal object InfrastructureGoalReader {
    private const val ID = """[a-z0-9][a-z0-9._/-]{0,127}"""
    private const val TOOL = """[a-z][a-z0-9_-]{0,79}"""
    private const val ARTICLE = """(?:(?:our|the|an?) )?"""
    private fun pattern(value: String) = Regex(value, RegexOption.IGNORE_CASE)
    private val whitespace = Regex("""\s+""")
    private val header = pattern("""^(?:(?:please )?(?:create|build|write|prepare|generate|give me) )?$ARTICLE(?:(?:(?<label>$TOOL(?: $TOOL){0,2}) )?(?<kind>pipeline|workflow)|(?<file>${TOOL}file)) (?:to )?""")
    private val clauseBoundary = pattern("""[;,.!?](?= |$)| (?:and|or|but|then|when|if|unless|except|after|before|without|only|never|not|with|using|[-—]) """)
    private val implementation = pattern("""(?:^| )(?:using|with) ($TOOL)(?=,|$)""")
    private val runTool = pattern("""^run ($TOOL) (?:on|inside|in) (.+?) to (.+)$""")
    private val location = pattern(""" (?:on|inside|in|to) """)
    private val frontLocation = pattern("""^(?:on|inside|in) (.+?), (.+)$""")
    private val environment = pattern("""$ARTICLE(?:(new|existing) )?($ID(?: $ID){0,3}(?: (?:named|called) $ID)?)""")
    private const val VALUE = """[a-z0-9/][a-z0-9_./:@-]{0,255}"""
    private val resource = pattern("""$ARTICLE((?:$ID )?$VALUE)""")
    private val reserved = pattern("""(?:^| )(?:and|or|but|then|when|if|unless|except|after|before|without|only|never|not|using|with|on|inside|for|to|in|also)(?= |$)""")
    private val capabilities = StandardCapability.entries.associateBy { it.name.lowercase().replace('_', ' ') }
    private val operationNames = capabilities.keys.sortedByDescending(String::length)
    private data class Place(val name: String, val state: String?)
    private data class Work(val operation: String, val resource: String)

    private fun place(text: String): Place? {
        val match = environment.matchEntire(text) ?: return null
        val name = match.groupValues[2]
        if (reserved.containsMatchIn(name)) return null
        return Place(name, match.groups[1]?.value?.lowercase())
    }

    private fun work(text: String): Work? {
        val words = text.replaceFirst(pattern("^create "), "provision ")
        val verb = operationNames.firstOrNull { words.startsWith("$it ", ignoreCase = true) } ?: return null
        val argument = resource.matchEntire(words.drop(verb.length + 1))?.groupValues?.get(1) ?: return null
        if (reserved.containsMatchIn(argument)) return null
        return Work(capabilities.getValue(verb).name.lowercase(), argument)
    }

    private val destination = pattern("""^using ($TOOL), (.+) (?:on|inside|in|to) (.+)$""")
    private val assignment = Regex("""([A-Za-z][A-Za-z0-9_]{0,63})=([A-Za-z0-9/@][A-Za-z0-9_./:@-]{0,255}|-[1-9][0-9]{0,9})""")
    private val output = Regex("""@([1-9][0-9]{0,2})\.([A-Za-z_][A-Za-z0-9_]{0,63})""")
    private val integer = Regex("""0|-?[1-9][0-9]*""")
    private val reservedInputs = setOf("system", "executionenvironment", "workloadenvironment")

    /** The language adapter produces the same typed occurrence as an independent reviewer. */
    fun scopedOperation(text: String, position: Int, operation: (String) -> RequirementSelector?): OperationOccurrence? {
        val runner = runTool.matchEntire(text)
        val match = runner ?: destination.matchEntire(text) ?: return null
        val environment = place(match.groupValues[if (runner != null) 2 else 3]) ?: return null
        if (environment.state != "existing") return null
        val words = match.groupValues[if (runner != null) 3 else 2]
        val role = if (runner != null) "executionEnvironment" else "workloadEnvironment"
        val inputs = mutableMapOf<String, Any>(role to environment.name)
        val references = mutableMapOf<String, OccurrenceOutput>()
        val recognized = operation(words)
        val capability: StandardCapability
        if (recognized != null) {
            capability = recognized.capability
            inputs.putAll(recognized.parameters)
        } else {
            val verb = operationNames.firstOrNull { words.startsWith("$it ", ignoreCase = true) } ?: return null
            capability = capabilities.getValue(verb)
            val tokens = words.drop(verb.length + 1).split(' ')
            if (tokens.size !in 1..16) return null
            for (token in tokens) {
                val (key, value) = assignment.matchEntire(token)?.destructured ?: return null
                if (key.lowercase() in reservedInputs || key in inputs || key in references || value.endsWith('.')) return null
                if (value.startsWith('@')) {
                    val (number, name) = output.matchEntire(value)?.destructured ?: return null
                    references[key] = OccurrenceOutput(number.toInt(), name)
                } else inputs[key] = when {
                    integer.matches(value) -> value.toIntOrNull() ?: return null
                    value == "true" || value == "false" -> value.toBoolean()
                    else -> value
                }
            }
        }
        return OperationOccurrence(position, capability, match.groupValues[1], inputs = inputs, valueFrom = references)
            .takeIf(OperationSequence::valid)
    }

    // An unsupported tail or malformed assignment must not turn a scoped request into
    // unrecognized free prose that could be exported under weaker external criteria.
    private val scopeMarker = pattern("""(?:^|\s)(?:run $TOOL (?:on|inside|in) |using $TOOL, )""")
    fun hasScopeMarker(text: String): Boolean = scopeMarker.containsMatchIn(text)

    fun inspect(original: String): SourceGoalCoverage? {
        val text = original.trim().removeSuffix(".").replace(whitespace, " ")
        val parts = text.split(pattern(""" (?:and )?then """), limit = IntentStructure.MAX_STATEMENTS + 1)
        if (parts.size > IntentStructure.MAX_STATEMENTS) return SourceGoalCoverage(null, listOf(original), partial = true)
        if (parts.size > 1) {
            val steps = parts.map { read(it.trim().removeSuffix(",").removeSuffix(".")) }
            if (steps.all { it != null }) {
                val sequence = steps.filterNotNull()
                val targets = sequence.mapNotNull { it.orchestrationTarget }.distinct()
                if (targets.size <= 1) {
                    val first = sequence.first().copy(orchestrationTarget = targets.firstOrNull(), following = sequence.drop(1))
                    return SourceGoalCoverage(null, listOf(original), partial = true, infrastructure = first)
                }
                return SourceGoalCoverage(null, listOf(original), partial = true)
            }
        }
        val goal = read(text)
        if (goal != null) return SourceGoalCoverage(null, listOf(original), partial = true, infrastructure = goal)
        // A complete scoped prefix remains an obligation when an extra clause qualifies it.
        // Incidental words such as "on main" and "using the required input" do not establish a scope.
        val qualified = clauseBoundary.findAll(text).any { read(text.substring(0, it.range.first)) != null }
        return if (qualified) SourceGoalCoverage(null, listOf(original), partial = true) else null
    }

    private fun read(text: String): InfrastructureGoal? {
        val heading = header.find(text)
        var body = text.substring(heading?.range?.let { it.last + 1 } ?: 0)
        val label = heading?.groups?.get("label")?.value
        val file = heading?.groups?.get("file")?.value
        val deliverable = file ?: listOfNotNull(label, heading?.groups?.get("kind")?.value).joinToString(" ")
        val knownTarget = SourceGoalContract.deliverableTarget(deliverable)
        val toolClauses = implementation.findAll(body).toList()
        val runner = runTool.matchEntire(body)
        val toolLabel = label != null && knownTarget == null && toolClauses.isEmpty() && runner == null
        val tool = when {
            runner != null -> runner.groupValues[1]
            toolClauses.size == 1 -> toolClauses.single().groupValues[1]
            toolLabel -> label
            else -> null
        }
        if (tool == null) return null
        val target = knownTarget ?: label?.takeUnless { toolLabel }?.lowercase()?.replace(' ', '-')
        if (file != null && knownTarget == null) return null
        if (runner != null) {
            val host = place(runner.groupValues[2]) ?: return null
            val action = work(runner.groupValues[3]) ?: return null
            return InfrastructureGoal(host.name, tool, host.state, "runner", action.operation, action.resource, target)
        }
        if (toolClauses.isNotEmpty()) {
            val clause = toolClauses.single()
            if (clause.range.first != 0 && clause.range.last != body.lastIndex) return null
            body = body.removeRange(clause.range).trim().removePrefix(",").trim()
        }
        return readRoles(body, tool, target)
    }

    private fun readRoles(body: String, tool: String, target: String?): InfrastructureGoal? {
        fun scope(place: Place, role: String?, op: String?, managed: String?) =
            InfrastructureGoal(place.name, tool, place.state, role, op, managed, target)
        val subjectPrefix = pattern("^(?:for|on) ").find(body)
        if (subjectPrefix != null && ',' !in body) {
            val subject = place(body.drop(subjectPrefix.value.length)) ?: return null
            return if (subject.state == "new") scope(subject, "provision", "provision", subject.name)
                   else scope(subject, null, null, null)
        }
        val front = frontLocation.matchEntire(body)
        val parts = if (front != null) listOf(front.groupValues[2], front.groupValues[1]) else location.split(body)
        if (parts.size == 2) {
            val action = work(parts[0]) ?: return null
            val destination = place(parts[1]) ?: return null
            return scope(destination, "reuse", action.operation, action.resource)
        }
        val verb = body.substringBefore(' ').lowercase()
        val subject = place(body.substringAfter(' ', "")) ?: return null
        if (verb in listOf("create", "provision") && subject.state != "existing")
            return scope(subject.copy(state = "new"), "provision", "provision", subject.name)
        if (subject.state == "existing" && verb in capabilities)
            return scope(subject, "manage-existing", verb, subject.name)
        return null
    }
}
