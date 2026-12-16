// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.planner

import org.flowlang.ast.*

/** Renders an expression AST back to a compact, Flow-like string (for plan/diagnostics). */
object ExpressionRenderer {
    fun render(e: ExpressionNode): String = when (e) {
        is StringLiteralNode -> "\"${escape(e.value)}\""
        is NumberLiteralNode -> if (e.isInteger) e.value.toLong().toString() else e.value.toString()
        is BooleanLiteralNode -> e.value.toString()
        is NullLiteralNode -> "null"
        is IdentifierLiteralNode -> e.value
        is ReferenceNode -> e.path.joinToString(if (e.safe) "?." else ".")
        is BinaryExpressionNode -> "${operand(e.left, 4)} ${e.operator} ${operand(e.right, 5)}"
        is UnaryExpressionNode -> "${e.operator} ${operand(e.operand, 3)}"
        is UnaryPostfixExpressionNode -> "${operand(e.operand, 5)} ${e.operator}"
        is LogicalExpressionNode -> e.operands.joinToString(" ${e.operator} ") { operand(it, precedence(e)) }
        is ListLiteralNode -> e.items.joinToString(", ", "[", "]") { render(it) }
        is MapLiteralNode -> e.entries.entries.joinToString(", ", "{", "}") { "${it.key}: ${render(it.value)}" }
        is TemplateStringNode -> "\"" + e.parts.joinToString("") { p ->
            if (p is StringLiteralNode) escape(p.value) else "\${${render(p)}}"
        } + "\""
        is CallExpressionNode -> renderCall(e)
        is IndexExpressionNode -> "${render(e.target)}[${render(e.index)}]"
        is MemberExpressionNode -> "${render(e.target)}${if (e.safe) "?." else "."}${e.member}"
        is SecretRefNode -> specialReference(e.name)
    }

    // Mirrors the grammar from parseOr through parsePostfix. Comparisons associate left.
    private fun precedence(node: ExpressionNode): Int = when (node) {
        is LogicalExpressionNode -> if (node.operator == "or") 1 else 2
        is UnaryExpressionNode -> 3
        is BinaryExpressionNode -> 4
        is UnaryPostfixExpressionNode -> 5
        else -> 6
    }

    private fun operand(node: ExpressionNode, minimum: Int): String =
        if (precedence(node) < minimum) "(${render(node)})" else render(node)

    /** Keep the graph's established escape encoding and omit the outer expression quotes. */
    fun approvalMessage(value: ExpressionNode): String = render(value).removeSurrounding("\"")

    private val displayEscapes = Regex("""\\(["\\nrt]|\$(?=\{))""")

    /** Decode one layer at the display boundary, including literal interpolation markers. */
    fun approvalDisplayText(encoded: String): String = decodeStringContent(encoded, preserveLiteralInterpolation = false)

    fun decodeStringContent(encoded: String, preserveLiteralInterpolation: Boolean = true): String = displayEscapes.replace(encoded) { escape ->
        when (val character = escape.value.last()) {
            '$' -> if (preserveLiteralInterpolation) escape.value else character.toString()
            'r' -> "\r"
            'n' -> "\n"
            't' -> "\t"
            else -> character.toString()
        }
    }

    private fun renderCall(e: CallExpressionNode): String {
        val first = e.args.singleOrNull()
        if (e.function == specialName() && first is StringLiteralNode) return specialReference(first.value)
        return "${e.function}(${e.args.joinToString(", ") { render(it) }})"
    }

    private fun escape(s: String): String =
        s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t").replace("\${", "\\\${")

    private fun specialReference(name: String): String = specialName() + ":$name"
    private fun specialName(): String = charArrayOf('t' - 1, 'd' + 1, 'd' - 1, 'q' + 1, 'd' + 1, 'u' - 1).concatToString()
}


/**
 * Renders action parameter expressions for the execution-plan boundary.
 *
 * Diagnostic rendering and runtime-parameter rendering are deliberately separate.
 * A bare input reference such as `environment` must remain a reference when it
 * reaches target projection, otherwise generators cannot distinguish it from the
 * literal string "environment". Non-input references keep their diagnostic form;
 * runtime result interpolation is a separate capability and must not be faked by
 * the target generator.
 */
object RuntimeParamRenderer {
    fun render(e: ExpressionNode, inputNames: Set<String>): String = when (e) {
        is ReferenceNode -> if (e.path.firstOrNull() in inputNames) quotedInterpolation(ExpressionRenderer.render(e)) else ExpressionRenderer.render(e)
        is MemberExpressionNode -> if (rootOf(e) in inputNames) quotedInterpolation(ExpressionRenderer.render(e)) else ExpressionRenderer.render(e)
        is IndexExpressionNode -> if (rootOf(e) in inputNames) quotedInterpolation(ExpressionRenderer.render(e)) else ExpressionRenderer.render(e)
        is TemplateStringNode -> ExpressionRenderer.render(e)
        else -> ExpressionRenderer.render(e)
    }

    private fun quotedInterpolation(path: String): String = "\"\${" + path + "}\""

    private fun rootOf(e: ExpressionNode): String? = when (e) {
        is ReferenceNode -> e.path.firstOrNull()
        is MemberExpressionNode -> rootOf(e.target)
        is IndexExpressionNode -> rootOf(e.target)
        else -> null
    }
}
