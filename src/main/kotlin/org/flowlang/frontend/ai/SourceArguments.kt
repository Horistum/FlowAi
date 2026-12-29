// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.intent.SourceCapabilityLabels
import org.flowlang.intent.StandardCapability
import org.flowlang.intent.OperationCapability
import org.flowlang.intent.ModuleCapability
import org.flowlang.standard.OperandForm
import org.flowlang.standard.StandardIntentCatalog

/** A single decoder for named inputs. The owning contract decides which fields are legal. */
internal class SourceArguments private constructor(
    val capability: OperationCapability,
    val literals: Map<String, Any>,
    val references: Map<String, OccurrenceOutput>
) {
    /** Portable v7 selectors describe exact text only. Never stringify a typed value or a reference. */
    fun portable(): RequirementSelector? {
        if (capability !is StandardCapability) return null
        val contract = StandardIntentCatalog.byCapability[capability] ?: return null
        if (references.isNotEmpty() || !literals.keys.containsAll(contract.requiredParams)) return null
        val fields = (contract.requiredParams + contract.optionalParams) - contract.bindingOnlyParams.toSet()
        val operands = StandardIntentCatalog.portableOperands(capability)
        if (operands.any { (key, rule) -> rule.required && key !in literals }) return null
        val parameters = linkedMapOf<String, String>()
        for ((key, value) in literals) {
            if (key !in fields || value !is String) return null
            val valid = when (operands[key]?.form ?: OperandForm.TEXT) {
                OperandForm.TEXT -> true
                OperandForm.HTTPS_REPOSITORY -> SourceGoalContract.validRepository(value)
                OperandForm.REVISION -> SourceGoalContract.validRevision(value)
                OperandForm.TAGGED_IMAGE -> SourceImageBuild.validImage(value)
                OperandForm.WORKSPACE_DIRECTORY -> SourceImageBuild.validDirectory(value)
                OperandForm.BOOLEAN, OperandForm.SECRET -> false
            }
            if (!valid) return null
            parameters[key] = value
        }
        return RequirementSelector(capability, parameters = parameters)
    }

    companion object {
        private val assignment = Regex("""([A-Za-z][A-Za-z0-9_]{0,63})=([\p{L}\p{N}/@][\p{L}\p{M}\p{N}_./:@-]{0,255}|-[1-9][0-9]{0,9})""")
        private val output = Regex("""@([1-9][0-9]{0,2})\.([A-Za-z_][A-Za-z0-9_]{0,63})""")
        private val integer = Regex("""0|-?[1-9][0-9]*""")
        private val reserved = (OperationSequence.placement + "system").map { it.lowercase() }.toSet()

        fun read(tokens: List<String>, recognized: () -> Unit = {}, allowEmpty: Boolean = false): SourceArguments? {
            fun label(words: List<String>): OperationCapability? =
                SourceCapabilityLabels.match(words) ?: if (allowEmpty) words.singleOrNull()?.let(ModuleCapability::parse) else null
            val first = tokens.indexOfFirst { '=' in it }
            if (first < 0 && allowEmpty) {
                val capability = label(tokens) ?: return null
                return SourceArguments(capability, emptyMap(), emptyMap())
            }
            if (first < 1) return null
            val capability = label(tokens.take(first)) ?: return null
            recognized()
            if (tokens.size - first !in 1..16) return null
            val literals = linkedMapOf<String, Any>()
            val references = linkedMapOf<String, OccurrenceOutput>()
            val keys = reserved.toMutableSet()
            for (token in tokens.drop(first)) {
                val (key, value) = assignment.matchEntire(token)?.destructured ?: return null
                if (!keys.add(key.lowercase()) || value.endsWith('.')) return null
                if (value.startsWith('@')) {
                    val (number, name) = output.matchEntire(value)?.destructured ?: return null
                    references[key] = OccurrenceOutput(number.toInt(), name)
                } else literals[key] = when {
                    integer.matches(value) -> value.toIntOrNull() ?: return null
                    value == "true" || value == "false" -> value.toBoolean()
                    listOf("expr:", "ref:", "secret:").any { value.startsWith(it, true) } -> return null
                    else -> value
                }
            }
            return SourceArguments(capability, literals, references)
        }
    }
}
