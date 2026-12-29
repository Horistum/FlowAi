// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.ast.*
import org.flowlang.compiler.*
import org.flowlang.intent.StandardCapability
import org.flowlang.parser.ExpressionParser
import org.flowlang.planner.ExpressionRenderer

internal enum class TextParameterMatch { MATCH, MISMATCH, ABSENT, NON_TEXT, DYNAMIC }

/** Compare a reviewer literal to the value stored on the authorized graph. */
internal fun CanonicalExecutionNode.matchTextParameter(name: String, expected: String): TextParameterMatch {
    fun match(value: String) = if (value == expected) TextParameterMatch.MATCH else TextParameterMatch.MISMATCH
    if (this is CanonicalApprovalNode && name == "message") {
        val value = message ?: return TextParameterMatch.ABSENT
        if (value.contains("\${")) {
            val parsed = runCatching { ExpressionParser.parseSource("\"$value\"") }.getOrNull()
            return if (parsed is StringLiteralNode) match(parsed.value) else TextParameterMatch.DYNAMIC
        }
        return match(ExpressionRenderer.approvalDisplayText(value))
    }
    val source = semantics.parameters[name] ?: return TextParameterMatch.ABSENT
    return when (val value = runCatching { ExpressionParser.parseSource(source) }.getOrNull()) {
        is StringLiteralNode -> match(value.value)
        is NumberLiteralNode, is BooleanLiteralNode, is NullLiteralNode, is MapLiteralNode, is ListLiteralNode -> TextParameterMatch.NON_TEXT
        else -> TextParameterMatch.DYNAMIC
    }
}

/** A known mismatch excludes a candidate even when another filter is dynamic. */
internal fun RequirementSelector.match(node: CanonicalExecutionNode, workflowName: String?): TextParameterMatch {
    val actual = if (node is CanonicalApprovalNode) StandardCapability.APPROVE.name else node.semantics.capability?.value
    if (actual != capability.name || nodeId != null && node.id.value != nodeId ||
        workflow != null && workflowName != workflow) return TextParameterMatch.MISMATCH
    var result = TextParameterMatch.MATCH
    for ((field, value) in parameters) {
        when (node.matchTextParameter(field, value)) {
            TextParameterMatch.MATCH -> Unit
            TextParameterMatch.DYNAMIC -> result = TextParameterMatch.DYNAMIC
            else -> return TextParameterMatch.MISMATCH
        }
    }
    return result
}
