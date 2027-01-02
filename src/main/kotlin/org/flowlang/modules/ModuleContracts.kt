// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.modules

import java.math.BigDecimal
import java.math.BigInteger
import org.flowlang.continuity.StateLifetime
import org.flowlang.effects.EffectOperation
import org.flowlang.effects.ResourceOperandBinding

/**
 * Module + action contracts (docs/06). Modules own meaning; the core owns syntax.
 * Used by the validator and the planner.
 *
 * Target support and projection evidence deliberately do not live in this model.
 * Those decisions belong to versioned target registries and provider catalogs.
 */
data class FlowModule(
    val name: String,
    val version: String,
    val description: String = "Built-in Flow module contract.",
    val systemTypes: Map<String, SystemTypeContract> = emptyMap(),
    val actions: Map<String, ModuleActionContract> = emptyMap()
) {
    val systemTypeNames: Set<String> get() = systemTypes.keys
}

data class SystemTypeContract(
    val name: String,
    val input: Map<String, SchemaField> = emptyMap()
)

data class ModuleActionContract(
    val name: String,
    val targetTypes: Set<String> = emptySet(),
    val input: Map<String, SchemaField> = emptyMap(),
    val output: Map<String, SchemaField> = emptyMap(),
    val effects: Effects = Effects(),
    val continuity: ContinuityContract = ContinuityContract(),
    val safety: SafetyContract = SafetyContract(),
    val idempotent: String = "unknown",
    val retrySupported: Boolean = false,
    val timeoutSupported: Boolean = false,
    val additionalParams: Boolean = false,
    val errors: Map<String, ModuleErrorRule> = emptyMap(),
    val secrets: List<String> = emptyList(),
    val requiredCapabilities: List<String> = emptyList(),
    val implementedCapabilities: Set<String> = emptySet(),
    val operation: ModuleOperation? = null
) {
    /** Distinguish an installed meaning from a portable implementation claim. */
    fun supportsOperation(identity: String): Boolean =
        if (operation != null) operation.name == identity
        else ':' !in identity && identity in implementedCapabilities
}

/** The module supplies the namespace. Only the local part is authored in its descriptor. */
data class ModuleOperation(val name: String, val description: String) {
    val requiredFeature: String get() = featureFor(name)

    companion object {
        private val member = Regex("[a-z][A-Za-z0-9-]*")
        fun validMember(value: String): Boolean = member.matches(value)

        private val qualified = Regex("[a-z][a-z0-9-]*:[A-Z][A-Z0-9_]{0,63}")
        fun validName(name: String): Boolean = qualified.matches(name)
        fun featureFor(name: String): String {
            require(validName(name))
            return "operation.$name"
        }
    }
}

/**
 * Module error rule (docs/06). The `when` condition is parsed into an Expression AST
 * (scope = implicitResult, evaluated against the action's result object).
 */
data class ModuleErrorRule(
    val name: String,
    val condition: org.flowlang.ast.ExpressionNode,
    val message: String
)

/**
 * Closed type vocabulary for module system/action schemas.
 *
 * This is intentionally separate from Flow source input types and target-manifest
 * types. A module descriptor is a semantic contract, so accepting an unknown wire
 * string here would make every downstream type check fail open.
 */
enum class SchemaType(val wireName: String) {
    ANY("any"),
    TEXT("text"),
    NUMBER("number"),
    BOOLEAN("boolean"),
    LIST("list"),
    MAP("map"),
    SECRET("secret"),
    DURATION("duration"),
    ARTIFACT("artifact"),
    JSON("json"),
    YAML("yaml");

    override fun toString(): String = wireName

    companion object {
        private val byWireName: Map<String, SchemaType> = entries.associateBy { it.wireName }
        val supportedWireNames: Set<String> = byWireName.keys.toSortedSet()

        fun fromWireName(value: String): SchemaType? = byWireName[value]
    }
}

/** Value categories shared by descriptor defaults and authored module values. */
enum class SchemaValueKind(val wireName: String) {
    NULL("null"),
    TEXT("text"),
    NUMBER("number"),
    BOOLEAN("boolean"),
    LIST("list"),
    MAP("map"),
    SECRET("secret"),
    DYNAMIC("dynamic")
}

/**
 * Single compatibility authority for module schema values.
 *
 * Frontends classify their concrete values into [SchemaValueKind]; this object is
 * the only place that decides whether the category satisfies a [SchemaType].
 */
object SchemaTypeCompatibility {
    fun accepts(type: SchemaType, kind: SchemaValueKind): Boolean = when (type) {
        SchemaType.ANY -> true
        SchemaType.TEXT -> kind == SchemaValueKind.TEXT || kind == SchemaValueKind.SECRET || kind == SchemaValueKind.DYNAMIC
        SchemaType.NUMBER -> kind == SchemaValueKind.NUMBER || kind == SchemaValueKind.DYNAMIC
        SchemaType.BOOLEAN -> kind == SchemaValueKind.BOOLEAN || kind == SchemaValueKind.DYNAMIC
        SchemaType.LIST -> kind == SchemaValueKind.LIST || kind == SchemaValueKind.DYNAMIC
        SchemaType.MAP -> kind == SchemaValueKind.MAP || kind == SchemaValueKind.DYNAMIC
        SchemaType.SECRET -> kind == SchemaValueKind.SECRET || kind == SchemaValueKind.DYNAMIC
        SchemaType.DURATION -> kind == SchemaValueKind.TEXT || kind == SchemaValueKind.DYNAMIC
        SchemaType.ARTIFACT -> kind == SchemaValueKind.TEXT || kind == SchemaValueKind.MAP || kind == SchemaValueKind.DYNAMIC
        SchemaType.JSON, SchemaType.YAML -> kind != SchemaValueKind.SECRET
    }

    fun defaultValidationError(type: SchemaType, value: Any?): String? {
        if (!isRepresentableDefault(value)) {
            val kind = value?.javaClass?.name ?: "null"
            return "contains a value that cannot be represented (default kind '$kind')"
        }
        val actual = defaultValueKind(value)
        return if (accepts(type, actual)) null
        else "expects schema type '${type.wireName}' but the default is '${actual.wireName}'"
    }

    fun defaultValueKind(value: Any?): SchemaValueKind = when (value) {
        null -> SchemaValueKind.NULL
        is String -> SchemaValueKind.TEXT
        is Number -> SchemaValueKind.NUMBER
        is Boolean -> SchemaValueKind.BOOLEAN
        is List<*> -> SchemaValueKind.LIST
        is Map<*, *> -> SchemaValueKind.MAP
        else -> throw IllegalArgumentException("Unsupported module schema default type '${value.javaClass.name}'.")
    }

    /** Intent stores a double and renders whole numbers through a signed long. */
    fun isRepresentableNumber(value: Number): Boolean {
        val converted = value.toDouble()
        if (!converted.isFinite()) return false
        val whole = converted % 1.0 == 0.0
        // Long.MAX_VALUE.toDouble() is already 2^63; toLong() would silently saturate.
        if (whole && (converted < Long.MIN_VALUE.toDouble() || converted >= -Long.MIN_VALUE.toDouble())) return false
        return when (value) {
            is Byte, is Short, is Int, is Long -> converted.toLong() == value.toLong()
            is BigInteger -> whole && value == BigInteger.valueOf(converted.toLong())
            is BigDecimal -> value.compareTo(if (whole) BigDecimal.valueOf(converted.toLong()) else BigDecimal.valueOf(converted)) == 0
            is Float, is Double -> true
            else -> false
        }
    }

    fun isRepresentableDefault(value: Any?): Boolean = when (value) {
        is Number -> isRepresentableNumber(value)
        null, is String, is Boolean -> true
        is List<*> -> value.all(::isRepresentableDefault)
        is Map<*, *> -> value.entries.all { (key, item) -> key is String && isRepresentableDefault(item) }
        else -> false
    }
}

data class SchemaField(
    val type: SchemaType,
    val required: Boolean = false,
    val sensitive: Boolean = false,
    val defaultValue: Any? = null
) {
    init {
        if (defaultValue != null) {
            val validationError = SchemaTypeCompatibility.defaultValidationError(type, defaultValue)
            require(validationError == null) { "Invalid module schema default: $validationError." }
        }
    }
}

/** Names in the descriptor, in the historical projection order. */
enum class ModuleEffectBucket(
    val labels: (Effects) -> List<String>,
    val operation: EffectOperation,
    val external: Boolean = true
) {
    READS(Effects::reads, EffectOperation.READ),
    WRITES(Effects::writes, EffectOperation.UPSERT),
    CREATES(Effects::creates, EffectOperation.CREATE),
    UPDATES(Effects::updates, EffectOperation.UPDATE),
    DELETES(Effects::deletes, EffectOperation.DELETE),
    EXECUTES(Effects::executes, EffectOperation.EXECUTE, external = false),
    NETWORK(Effects::network, EffectOperation.EMIT),
    FILESYSTEM(Effects::filesystem, EffectOperation.UPSERT, external = false);

    val wireName: String get() = name.lowercase()
}

/** One occurrence. Two reads of the same type may address different inputs. */
data class ModuleResourceEffect(
    val bucket: ModuleEffectBucket,
    val resource: String,
    val binding: ResourceOperandBinding
)

data class Effects(
    val reads: List<String> = emptyList(),
    val writes: List<String> = emptyList(),
    val creates: List<String> = emptyList(),
    val updates: List<String> = emptyList(),
    val deletes: List<String> = emptyList(),
    val executes: List<String> = emptyList(),
    val network: List<String> = emptyList(),
    val filesystem: List<String> = emptyList(),
    val resourceBindings: List<ModuleResourceEffect> = emptyList()
) {
    /** Check the typed rows and their compatibility projection in one ordered pass.
     * Each bucket may affect several addresses of the same type. The same address
     * parameter may be used by more than one bucket, but only once within it.
     */
    fun resourceBindingError(): String? {
        if (resourceBindings.isEmpty()) return null
        val rows = resourceBindings.iterator()
        val incomplete = "requires complete resource bindings matching every effect"
        for (bucket in ModuleEffectBucket.entries) {
            val seen = mutableSetOf<String>()
            for (resource in bucket.labels(this)) {
                if (!rows.hasNext()) return incomplete
                val row = rows.next()
                if (row.bucket != bucket || row.resource != resource) return incomplete
                if (!row.binding.supports(bucket.operation, bucket.external))
                    return "has an incompatible resource output for '${bucket.wireName}'"
                if (!seen.add(row.binding.parameter)) return "declares a duplicate effect and resource operand"
            }
        }
        if (rows.hasNext()) return incomplete
        return ResourceOperandBinding.conflict(resourceBindings.map { it.binding to it.resource })
    }

    companion object {
        /** Derive the legacy lists from the same declarations, including deletion evidence. */
        fun bound(declarations: List<ModuleResourceEffect>): Effects {
            val groups = declarations.groupBy { it.bucket }
            val labels = groups.mapValues { (_, rows) -> rows.map { it.resource } }
            val ordered = ModuleEffectBucket.entries.flatMap { groups[it].orEmpty() }
            return fromLabels(labels).copy(resourceBindings = ordered)
        }

        fun fromLabels(labels: Map<ModuleEffectBucket, List<String>>): Effects = Effects(
            reads = labels[ModuleEffectBucket.READS].orEmpty(),
            writes = labels[ModuleEffectBucket.WRITES].orEmpty(),
            creates = labels[ModuleEffectBucket.CREATES].orEmpty(),
            updates = labels[ModuleEffectBucket.UPDATES].orEmpty(),
            deletes = labels[ModuleEffectBucket.DELETES].orEmpty(),
            executes = labels[ModuleEffectBucket.EXECUTES].orEmpty(),
            network = labels[ModuleEffectBucket.NETWORK].orEmpty(),
            filesystem = labels[ModuleEffectBucket.FILESYSTEM].orEmpty()
        )
    }
}

enum class ContinuityKind {
    VALUE,
    WORKSPACE,
    STATE;

    val capability: String get() = "continuity.${name.lowercase()}"
}

/**
 * Named continuity channel owned by a module action contract.
 *
 * State lifetime is orthogonal to the channel kind. Omission on the module wire
 * contract deliberately preserves backward-compatible workflow-local semantics;
 * the planner materializes that default explicitly into ExecutionPlan 2.4.
 */
data class ContinuityChannel(
    val kind: ContinuityKind,
    val name: String,
    val stateLifetime: StateLifetime? = null
) {
    init {
        require(kind == ContinuityKind.STATE || stateLifetime == null) {
            "Only state continuity channels may declare a state lifetime."
        }
    }

    val effectiveStateLifetime: StateLifetime?
        get() = if (kind == ContinuityKind.STATE) stateLifetime ?: StateLifetime.WORKFLOW else null

    /** A stronger durable provider/preserver may satisfy a workflow-local requirement, never the reverse. */
    fun satisfies(required: ContinuityChannel): Boolean {
        if (kind != required.kind || name != required.name) return false
        if (kind != ContinuityKind.STATE) return true
        return when (required.effectiveStateLifetime) {
            StateLifetime.WORKFLOW -> true
            StateLifetime.DURABLE -> effectiveStateLifetime == StateLifetime.DURABLE
            null -> false
        }
    }
}

data class ContinuityContract(
    val provides: List<ContinuityChannel> = emptyList(),
    val requires: List<ContinuityChannel> = emptyList(),
    val preserves: List<ContinuityChannel> = emptyList()
) {
    val allChannels: List<ContinuityChannel> get() = provides + requires + preserves
}

data class SafetyContract(
    val destructive: Boolean = false,
    val requiresApproval: Boolean = false,
    val requiresSafety: Boolean = false
)