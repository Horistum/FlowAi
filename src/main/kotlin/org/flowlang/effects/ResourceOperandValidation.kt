// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.effects

import org.flowlang.ast.ActionNode
import org.flowlang.ast.ExpressionNode
import org.flowlang.ast.InputNode
import org.flowlang.ast.MapLiteralNode
import org.flowlang.ast.ReferenceNode
import org.flowlang.ast.SetNode
import org.flowlang.ast.StringLiteralNode
import org.flowlang.core.FlowAvailabilityAnalysis
import org.flowlang.core.FlowProducerIdentity
import org.flowlang.core.FlowStatementPath
import org.flowlang.intent.IntentExpression
import org.flowlang.intent.IntentObject
import org.flowlang.intent.IntentRef
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentValue
import org.flowlang.modules.Effects
import org.flowlang.modules.ModuleCatalog
import org.flowlang.modules.SchemaType

/** A public, typed source can defer an address. It never proves a particular instance. */
internal object ResourceOperandValidation {
    private val addressFields = setOf("scope", "type", "key")
    private val requestFields = setOf("scope", "type")

    private fun validPath(path: List<String>) = path.isNotEmpty() && ResourceOperandBinding.validRoot(path.first()) && path.drop(1).all { part ->
        part.isNotEmpty() && (part.first().isLetter() || part.first() == '_') &&
            part.all { it.isLetterOrDigit() || it == '_' }
    }

    fun invalidIntent(effects: Effects, values: Map<String, IntentValue>) = invalid(effects, values) { value, type, allocating ->
        valid(value, type, allocating, fields = { (it as? IntentObject)?.fields }, text = { (it as? IntentString)?.value }) { item, _ ->
            // Expression syntax and producer identities are checked on the actual lowered AST.
            item is IntentRef && validPath(item.path) || item is IntentExpression
        }
    }

    /** A null resource type denotes one text component of the address. */
    private fun <T : Any> valid(
        value: T, type: String?, allocating: Boolean = false, fields: (T) -> Map<String, T>?, text: (T) -> String?,
        deferred: (T, String?) -> Boolean
    ): Boolean {
        fun literal(item: T) = text(item)?.let { it.isNotBlank() && it.length <= 1000 } == true
        fun component(item: T) = literal(item) || deferred(item, null)
        if (type == null) return component(value)
        val address = fields(value) ?: return !allocating && deferred(value, type)
        // The key does not exist until the producer returns the allocated address.
        if (allocating) return address.keys == requestFields && text(address.getValue("type")) == type &&
            literal(address.getValue("scope"))
        return address.keys == addressFields && text(address.getValue("type")) == type &&
            component(address.getValue("key")) && component(address.getValue("scope"))
    }

    private fun <T : Any> invalid(effects: Effects, values: Map<String, T>, accepts: (T, String?, Boolean) -> Boolean): Set<String> {
        if (effects.resourceBindings.isEmpty()) return emptySet()
        val invalid = mutableSetOf<String>()
        fun check(name: String, type: String?, allocating: Boolean = false) {
            val value = values[name]
            if (value == null || !accepts(value, type, allocating)) invalid += name
        }
        for ((_, type, binding) in effects.resourceBindings) {
            val (key, scope) = binding
            check(key, type.takeIf { scope == null }, binding.output != null)
            if (scope != null) check(scope, null)
        }
        return invalid
    }

    /** Check origins once per occurrence and role. A lexical name alone cannot identify a producer. */
    class Provenance(
        inputs: List<InputNode>,
        private val registry: ModuleCatalog,
        private val availability: FlowAvailabilityAnalysis
    ) {
        private val inputsByName = inputs.groupBy { it.name }
        private data class Origin(val producer: FlowProducerIdentity, val field: String?, val type: String?)
        private val checked = mutableSetOf<Origin>()

        fun invalidAction(path: FlowStatementPath, effects: Effects, values: Map<String, ExpressionNode>) =
            invalid(effects, values) { value, type, allocating -> publicValue(path, value, type, allocating) }

        private fun publicValue(consumer: FlowStatementPath, value: ExpressionNode, type: String?, allocating: Boolean): Boolean {
            val pending = ArrayDeque<Origin>()
            val visited = mutableSetOf<Origin>()
            fun inspect(at: FlowStatementPath, expression: ExpressionNode, expected: String?): Boolean =
                valid(expression, expected, allocating, fields = { (it as? MapLiteralNode)?.entries },
                    text = { (it as? StringLiteralNode)?.value }) { ref, resource ->
                    if (ref !is ReferenceNode || ref.safe || ref.scope != "auto" ||
                        !validPath(ref.path) || ref.path.size > 2) return@valid false
                    val root = ref.path.first()
                    val state = availability.bindingBefore(at, root)
                    if (!state.safeToRead) return@valid false
                    if (state.external) {
                        val input = inputsByName[root]?.singleOrNull() ?: return@valid false
                        val kind = state.valueType?.value
                        if (ref.path.size != 1 || (if (resource == null) kind != "text" && kind != "option" else kind != "map"))
                            return@valid false
                        val default = input.default ?: return@valid true
                        // A default can contain a nested secret even when its outer type is map.
                        return@valid valid(default, resource, fields = { (it as? MapLiteralNode)?.entries },
                            text = { (it as? StringLiteralNode)?.value }) { _, _ -> false }
                    }
                    // Input names use a distinct template encoding on the plan wire.
                    if (root in inputsByName) return@valid false
                    val producer = state.uniqueProducer ?: return@valid false
                    pending.add(Origin(producer, ref.path.getOrNull(1), resource))
                    true
                }

            if (!inspect(consumer, value, type)) return false
            // Follow local aliases and every merge arm without recursion or enumerating execution paths.
            while (pending.isNotEmpty()) {
                val origin = pending.removeLast()
                if (origin in checked || !visited.add(origin)) continue
                val (producer, field, resource) = origin
                val at = producer.statementPath
                when (val source = availability.valueSource(producer)) {
                    is ActionNode -> {
                        val name = if (producer.binding == source.result?.name) field ?: return false
                            else if (field == null && producer.binding in source.declaredOutputs) producer.binding else return false
                        val contract = registry.findAction(source.module, source.action) ?: return false
                        val output = contract.output[name] ?: return false
                        val identity = contract.effects.resourceBindings.firstOrNull { it.binding.outputField() == name }
                        if (identity != null && identity.resource != resource) return false
                        val expected = if (resource == null) SchemaType.TEXT else SchemaType.MAP
                        if (!output.required || output.sensitive || output.type != expected) return false
                    }
                    is SetNode -> {
                        if (field != null) return false
                        val merge = availability.mergeAt(at)
                        if (merge == null) {
                            if (!inspect(at, source.value, resource)) return false
                        } else {
                            merge.incoming.forEach { pending.add(Origin(it.producer, null, resource)) }
                        }
                    }
                    else -> return false
                }
            }
            checked.addAll(visited)
            return true
        }
    }
}
