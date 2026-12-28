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
    private val identifier = Regex("""[a-z0-9][a-z0-9._/-]{0,127}""", RegexOption.IGNORE_CASE)
    private val toolName = Regex("""[a-z][a-z0-9_-]{0,79}""", RegexOption.IGNORE_CASE)
    private val value = Regex("""[a-z0-9/][a-z0-9_./:@-]{0,255}""", RegexOption.IGNORE_CASE)
    private val qualifiers = setOf("and", "or", "but", "then", "when", "if", "unless", "except", "after",
        "before", "without", "only", "never", "not", "with", "using", "-", "—")
    private val locations = setOf("on", "inside", "in")
    private const val PURPOSE = "to"
    private val subjects = setOf("for", "on")
    private val destinations = locations + PURPOSE
    private val reserved = qualifiers + destinations + subjects + "also"
    private val capabilities = StandardCapability.entries.associateBy { it.name.lowercase().split('_') }

    private data class Place(val name: String, val state: String?)
    private data class Work(val operation: String, val resource: String)
    private enum class Placement(val key: String) {
        RUNNER("executionEnvironment"), DESTINATION("workloadEnvironment")
    }
    private data class Located(val placement: Placement, val place: Place, val action: List<String>)
    private data class Heading(val target: String?, val label: String?, val body: List<String>)
    private data class Implementation(val name: String, val body: List<String>)

    private fun place(tokens: List<String>): Place? {
        val words = SourceWords(tokens)
        words.article()
        val state = if (words.keyword in setOf("new", "existing")) words.read()!!.lowercase() else null
        val name = words.remaining
        if (name.size !in 1..6 || name.any { !identifier.matches(it) || it.lowercase() in reserved }) return null
        if (name.size > 4 && name[name.size - 2].lowercase() !in setOf("named", "called")) return null
        return Place(name.joinToString(" "), state)
    }

    private fun work(tokens: List<String>): Work? {
        val words = SourceWords(tokens)
        val capability = if (words.take("create")) StandardCapability.PROVISION else words.label(capabilities) ?: return null
        words.article()
        val resource = words.remaining
        if (resource.size !in 1..2 || resource.any { it.lowercase() in reserved } ||
            resource.size == 2 && !identifier.matches(resource.first()) || !value.matches(resource.last())) return null
        return Work(capability.name.lowercase(), resource.joinToString(" "))
    }

    /** Separate the machine running the tool from a destination of its action. */
    private fun runner(tokens: List<String>): Located? {
        if (tokens.firstOrNull()?.lowercase() !in locations) return null
        val boundary = tokens.indexOfFirst { it.equals("to", true) }
        if (boundary !in 2 until tokens.lastIndex) return null
        val host = place(tokens.subList(1, boundary)) ?: return null
        return Located(Placement.RUNNER, host, tokens.drop(boundary + 1))
    }

    private fun destination(tokens: List<String>, allowFront: Boolean): Located? {
        val front = allowFront && tokens.firstOrNull()?.lowercase() in locations
        val boundary = if (front) tokens.indexOf(",") else tokens.indexOfLast { it.lowercase() in destinations }
        if (boundary !in 1 until tokens.lastIndex) return null
        val site = if (front) tokens.subList(1, boundary) else tokens.drop(boundary + 1)
        val action = if (front) tokens.drop(boundary + 1) else tokens.take(boundary)
        return Located(Placement.DESTINATION, place(site) ?: return null, action)
    }

    private val assignment = Regex("""([A-Za-z][A-Za-z0-9_]{0,63})=([A-Za-z0-9/@][A-Za-z0-9_./:@-]{0,255}|-[1-9][0-9]{0,9})""")
    private val output = Regex("""@([1-9][0-9]{0,2})\.([A-Za-z_][A-Za-z0-9_]{0,63})""")
    private val integer = Regex("""0|-?[1-9][0-9]*""")
    private val reservedInputs = setOf("system", "executionenvironment", "workloadenvironment")

    /** The language adapter produces the same typed occurrence as an independent reviewer. */
    fun scopedOperation(text: String, position: Int, operation: (String) -> RequirementSelector?): OperationOccurrence? {
        val clause = SourceWords(text)
        val command = clause.keyword
        if (!clause.take("run", "using")) return null
        val tool = clause.name(toolName) ?: return null
        val located = if (command == "run") runner(clause.remaining) else {
            if (!clause.take(",")) return null
            destination(clause.remaining, allowFront = false)
        } ?: return null
        if (located.place.state != "existing") return null
        val words = SourceWords(located.action)
        val inputs = mutableMapOf<String, Any>(located.placement.key to located.place.name)
        val references = mutableMapOf<String, OccurrenceOutput>()
        val recognized = operation(located.action.joinToString(" "))
        val capability: StandardCapability
        if (recognized != null) {
            capability = recognized.capability
            inputs.putAll(recognized.parameters)
        } else {
            capability = words.label(capabilities) ?: return null
            val tokens = words.remaining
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
        return OperationOccurrence(position, capability, tool, inputs = inputs, valueFrom = references)
            .takeIf(OperationSequence::valid)
    }

    // An unsupported tail or malformed assignment must not turn a scoped request into
    // unrecognized free prose that could be exported under weaker external criteria.
    fun hasScopeMarker(text: String): Boolean {
        val tokens = SourceWords.tokenize(text)
        return (0 until tokens.size - 2).any { i ->
            toolName.matches(tokens[i + 1]) && when (tokens[i].lowercase()) {
                "run" -> tokens[i + 2].lowercase() in locations
                "using" -> tokens[i + 2] == ","
                else -> false
            }
        }
    }

    fun inspect(original: String, targets: SourceTargetCatalog): SourceGoalCoverage? {
        val tokens = SourceWords.tokenize(original.trim().removeSuffix("."))
        val partial = SourceGoalCoverage(null, listOf(original), partial = true)
        val links = tokens.indices.filter { tokens[it].equals("then", true) }
        if (links.size >= IntentStructure.MAX_STATEMENTS) return partial
        if (links.isNotEmpty()) {
            val steps = mutableListOf<InfrastructureGoal>()
            var start = 0
            for (end in links + tokens.size) {
                val words = tokens.subList(start, end).toMutableList()
                if (end < tokens.size) {
                    if (words.lastOrNull().equals("and", true)) words.removeLast()
                    if (words.lastOrNull() == ",") words.removeLast()
                }
                if (words.isEmpty()) break
                words[words.lastIndex] = words.last().removeSuffix(".")
                steps += read(words, targets) ?: break
                start = end + 1
            }
            if (steps.size == links.size + 1) {
                val targets = steps.mapNotNull { it.orchestrationTarget }.distinct()
                if (targets.size > 1) return partial
                return partial.copy(infrastructure = steps.first().copy(
                    orchestrationTarget = targets.firstOrNull(), following = steps.drop(1)))
            }
        }
        read(tokens, targets)?.let { return partial.copy(infrastructure = it) }
        // A trailing qualification must never erase the preceding scope.
        for ((i, token) in tokens.withIndex()) {
            if ((token == "," || token.lowercase() in qualifiers) && read(tokens.take(i), targets) != null) return partial
            if (token.last() in ";.!?" && read(tokens.take(i) + token.dropLast(1), targets) != null) return partial
        }
        return null
    }

    private fun heading(tokens: List<String>, targets: SourceTargetCatalog): Heading? {
        val words = SourceWords(tokens)
        words.request(allowBuild = true)
        // Consume an installed artifact or target before considering the
        // alternative in which a single tool names an unplaced workflow.
        val target = words.deliverable(targets)
        var tool: String? = null
        if (target == null) {
            words.article()
            if (words.keyword !in SourceWords.containers) {
                tool = words.name(toolName)?.takeUnless { it.lowercase() in reserved } ?: return null
            }
            if (words.keyword !in SourceWords.containers) return null
            words.read()
        }
        words.take(PURPOSE)
        return Heading(target, tool, words.remaining)
    }

    /**
     * A file can introduce a placement without a request verb or a container noun.
     * Check just the first relation after the unknown name. A later destination
     * cannot stand in for the action of an unrecognized opening instruction.
     */
    fun hasUnresolvedPlacement(tokens: List<String>): Boolean {
        val boundary = tokens.indexOfFirst { it.lowercase() in reserved || it == "," }
        if (boundary !in 1 until tokens.lastIndex) return false
        val relation = tokens[boundary].lowercase()
        if (relation != PURPOSE && relation !in subjects) return false
        val start = if (relation == PURPOSE) boundary + 1 else boundary
        val body = tokens.subList(start, tokens.size)
        val placement = if (body.any { it.equals("then", true) })
            inspect(body.joinToString(" "), SourceTargetCatalog.EMPTY)?.infrastructure
        else read(body, SourceTargetCatalog.EMPTY)
        if (placement == null) return false
        // An unqualified subject and companion can also describe ordinary prose.
        return relation == PURPOSE || placement.operation != null || placement.clusterState != null
    }

    /** A tool can explicitly lead or trail the action. Never remove an inner qualifier. */
    private fun implementation(tokens: List<String>): Implementation? {
        val words = SourceWords(tokens)
        if (words.take("using", "with")) {
            val tool = words.name(toolName) ?: return null
            if (!words.take(",")) return null
            return Implementation(tool, words.remaining)
        }
        if (tokens.size < 3 || tokens[tokens.size - 2].lowercase() !in setOf("using", "with")) return null
        return Implementation(tokens.last().takeIf(toolName::matches) ?: return null, tokens.dropLast(2))
    }

    private fun read(tokens: List<String>, targets: SourceTargetCatalog): InfrastructureGoal? {
        val heading = heading(tokens, targets)
        val body = heading?.body ?: tokens
        val words = SourceWords(body)
        val explicitRunner = words.take("run")
        val supplied = if (explicitRunner) Implementation(words.name(toolName) ?: return null, words.remaining)
                       else implementation(body)
        val label = heading?.label
        if (label != null && supplied != null) return null
        val tool = supplied?.name ?: label ?: return null
        val target = heading?.target
        val operands = supplied?.body ?: body
        if (operands.isEmpty()) return null
        fun scope(place: Place, role: String?, op: String?, managed: String?) =
            InfrastructureGoal(place.name, tool, place.state, role, op, managed, target)
        val verb = operands.first().lowercase()
        if (!explicitRunner && verb in subjects && "," !in operands) {
            val subject = place(operands.drop(1)) ?: return null
            return if (subject.state == "new") scope(subject, "provision", "provision", subject.name)
                   else scope(subject, null, null, null)
        }
        val location = if (explicitRunner) runner(operands) ?: return null else destination(operands, allowFront = true)
        if (location != null) {
            val action = work(location.action) ?: return null
            val role = if (location.placement == Placement.RUNNER) "runner" else "reuse"
            return scope(location.place, role, action.operation, action.resource)
        }
        val subject = place(operands.drop(1)) ?: return null
        if (verb in listOf("create", "provision") && subject.state != "existing")
            return scope(subject.copy(state = "new"), "provision", "provision", subject.name)
        if (subject.state == "existing" && listOf(verb) in capabilities)
            return scope(subject, "manage-existing", verb, subject.name)
        return null
    }
}
