// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.intent.IntentBoolean
import org.flowlang.intent.IntentNumber
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentValue
import org.flowlang.intent.OperationCapability

/**
 * Read-only projection of an admitted operation inventory. Retain the original criterion for
 * identity, direct and joined references and enclosing controls. Legacy portable selectors
 * have no installed binding. Never fabricate one from a capability or a resource name.
 */
internal class OperationEvidence private constructor(
    val version: Int,
    val origin: RequirementOrigin,
    val rule: RequestRequirement,
    val position: Int,
    val capability: OperationCapability,
    val literals: Map<String, IntentValue>,
    val sourceRange: IntRange?
) {
    val occurrence: OperationOccurrence? get() = rule.check as? OperationOccurrence

    companion object {
        /** Generation can enter only with a grammar-owned source contract. */
        fun declared(contract: SourceGoalContract): List<OperationEvidence> {
            require(contract.requirements.origin == RequirementOrigin.SOURCE_DECLARED)
            val selectors = when (contract) {
                is SourceGoalContract.Checkout -> listOf(contract.operation)
                is SourceGoalContract.Sequence -> contract.operations
                is SourceGoalContract.Scoped -> return occurrences(contract.requirements)
            }
            val criteria = contract.requirements.requirements.filter { it.check is SoleOperation || it.check is CapabilityCount }
            require(criteria.size == selectors.size)
            return collect(contract.requirements, criteria) { index -> selectors[index].let { it.capability to it.parameters } }
        }

        /** Independent criteria stay on the review side of the host boundary. */
        fun occurrences(document: RequestRequirementsDocument): List<OperationEvidence> {
            require(document.formatVersion in 9..11)
            val criteria = document.requirements.filter { it.check is OperationOccurrence }
            return collect(document, criteria) { index ->
                val op = criteria[index].check as OperationOccurrence
                require(op.position == index + 1)
                op.capability to op.inputs
            }
        }

        private fun collect(
            document: RequestRequirementsDocument,
            criteria: List<RequestRequirement>,
            fields: (Int) -> Pair<OperationCapability, Map<String, Any>>
        ): List<OperationEvidence> {
            val text = document.request.userText
            var cursor = 0
            return criteria.mapIndexed { index, rule ->
                val (capability, inputs) = fields(index)
                val literals = inputs.mapValues { (_, value) ->
                    when (value) {
                        is Boolean -> IntentBoolean(value)
                        is Int -> IntentNumber(value.toDouble(), isInteger = true)
                        is String -> IntentString(value)
                        else -> error("Unsupported operation literal")
                    }
                }
                // Independent quotes partition the original. Legacy source fragments may overlap
                // a delimiter or occur in a heading. Do not assign an invented span to such text.
                val range = if (document.origin == RequirementOrigin.REVIEWER_AUTHORED) {
                    require(text.startsWith(rule.sourceQuote, cursor))
                    val start = cursor
                    cursor += rule.sourceQuote.length
                    start until cursor
                } else null
                OperationEvidence(document.formatVersion, document.origin, rule, index + 1, capability, literals, range)
            }.also {
                if (document.origin == RequirementOrigin.REVIEWER_AUTHORED) require(cursor == text.length)
            }
        }
    }
}
