// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.effects

/**
 * Target-neutral semantic effects carried from canonical intent into planning.
 *
 * Effects describe what happens to a resource, not which implementation performs
 * the work. Ordering, continuity and target projection evidence remain separate
 * contracts and must never be inferred from this model.
 */
enum class EffectDomain {
    SOFTWARE_DELIVERY,
    DATA_TRANSFORMATION,
    INFRASTRUCTURE_STATE,
    STATE_RECOVERY,
    COMMUNICATION,
    UNKNOWN
}

enum class EffectOperation {
    READ,
    CREATE,
    UPDATE,
    DELETE,
    UPSERT,
    EXECUTE,
    EMIT,
    UNKNOWN;

    val changesState: Boolean
        get() = this == CREATE || this == UPDATE || this == DELETE || this == UPSERT
}

enum class ResourceState {
    UNKNOWN,
    ABSENT,
    PRESENT
}

data class ResourceStateTransition(
    val from: ResourceState,
    val to: ResourceState
)

/**
 * Recovery is a relationship between canonical state identities, not a target
 * implementation operation. The effect operation still owns the generic state
 * transition while this facet preserves the additional recovery meaning that a
 * plain CREATE/UPSERT transition cannot express.
 */
enum class RecoveryEffectKind {
    RECOVERY_POINT_CAPTURE,
    STATE_RESTORE
}

enum class RecoveryEndpointKind {
    PROTECTED_STATE,
    BACKUP_DESTINATION,
    RECOVERY_POINT
}

data class RecoveryEndpoint(
    val kind: RecoveryEndpointKind,
    val identity: String
) {
    init {
        require(identity.isNotBlank()) { "Recovery endpoint identity must not be blank." }
    }
}

data class RecoverySemantics(
    val kind: RecoveryEffectKind,
    val source: RecoveryEndpoint? = null,
    val target: RecoveryEndpoint? = null,
    val retention: String? = null
) {
    init {
        require(retention == null || retention.isNotBlank()) {
            "Recovery retention must be absent or non-blank."
        }
        when (kind) {
            RecoveryEffectKind.RECOVERY_POINT_CAPTURE -> {
                require(source?.kind == RecoveryEndpointKind.PROTECTED_STATE) {
                    "Recovery-point capture must name the protected source state."
                }
                require(target == null || target.kind == RecoveryEndpointKind.BACKUP_DESTINATION) {
                    "Recovery-point capture target, when authored, must be a backup destination."
                }
            }
            RecoveryEffectKind.STATE_RESTORE -> {
                require(source == null || source.kind == RecoveryEndpointKind.RECOVERY_POINT) {
                    "State restore source, when authored, must be a recovery point."
                }
                require(target?.kind == RecoveryEndpointKind.PROTECTED_STATE) {
                    "State restore must name the protected target state."
                }
                require(retention == null) {
                    "State restore cannot claim backup retention semantics."
                }
            }
        }
    }
}

/**
 * A complete address, split key and scope, or allocation request. An
 * allocation returns a new address. A preserving role returns its input
 * identity unchanged, even if the operation modified other resource data.
 * The resource type belongs to the effect. All names are roles, never values.
 */
data class ResourceOperandBinding(
    val parameter: String,
    val scopeParameter: String? = null,
    val output: String? = null,
    val preservesAs: String? = null
) {
    init {
        require(identifier.matches(parameter))
        require(scopeParameter == null || scopeParameter != parameter && identifier.matches(scopeParameter))
        require(output == null || preservesAs == null)
        outputField()?.let { require(scopeParameter == null && field.matches(it)) }
    }

    fun outputField(): String? = output ?: preservesAs

    /** Both the decoded contract and the semantic projection enforce this relation. */
    fun supports(operation: EffectOperation, external: Boolean): Boolean = when {
        output != null -> external && operation == EffectOperation.CREATE
        preservesAs != null -> external && (operation == EffectOperation.READ ||
            operation == EffectOperation.UPDATE || operation == EffectOperation.UPSERT)
        else -> operation != EffectOperation.UNKNOWN
    }

    /** The planner records the result object and any direct outputs together. */
    fun exposesOutput(resultName: String?, outputs: Collection<String>): Boolean {
        val name = outputField() ?: return false
        if (resultName != null && (resultName == name || resultName !in outputs)) return false
        // Runtime evidence uses a bounded identifier even for a Unicode Flow result.
        return resultName != null && validSlot(resultName) || name in outputs && validSlot(name)
    }

    /** The declaration fixes a single field. Arbitrary paths and sibling fields cannot identify it. */
    fun matchesOutput(resultName: String?, outputs: Collection<String>, binding: String, path: List<String>): Boolean =
        exposesOutput(resultName, outputs) && validSlot(binding) && when (binding) {
            resultName -> path.singleOrNull() == outputField()
            outputField() -> binding in outputs && path.isEmpty()
            else -> false
        }

    fun exposesAllocation(resultName: String?, outputs: Collection<String>): Boolean =
        output != null && exposesOutput(resultName, outputs)

    fun matchesAllocation(resultName: String?, outputs: Collection<String>, binding: String, path: List<String>): Boolean =
        output != null && matchesOutput(resultName, outputs, binding, path)

    companion object {
        private val identifier = Regex("[A-Za-z][A-Za-z0-9_.-]{0,127}")
        private val field = Regex("[A-Za-z][A-Za-z0-9_]{0,127}")
        private val reserved = setOf("true", "false", "null", "not")

        private fun validSlot(name: String) = field.matches(name) && name !in reserved

        fun validRoot(name: String): Boolean = name.isNotEmpty() && name !in reserved &&
            (name.first().isLetter() || name.first() == '_') && name.all { it.isLetterOrDigit() || it == '_' }

        fun isValidResourceType(value: String): Boolean =
            value.isNotBlank() && value.length <= 1000 && value == value.trim() && value.none(Char::isISOControl)

        /** Shared by catalog capture and graph validation. One input has one address interpretation. */
        fun conflict(entries: Iterable<Pair<ResourceOperandBinding, String>>): String? {
            val addresses = mutableMapOf<String, Pair<String, ResourceOperandBinding>>()
            val scopes = mutableSetOf<String>()
            val outputs = mutableMapOf<String, String>()
            for ((role, type) in entries) {
                if (!isValidResourceType(type)) return "has an invalid resource type"
                role.outputField()?.let { field ->
                    val owner = outputs.putIfAbsent(field, role.parameter)
                    if (owner != null && owner != role.parameter)
                        return "uses resource output '$field' for several operands"
                }
                val address = type to role
                val previous = addresses.putIfAbsent(role.parameter, address)
                if (previous != null && previous != address)
                    return "assigns conflicting address roles to operand '${role.parameter}'"
                role.scopeParameter?.let(scopes::add)
            }
            val collision = scopes.firstOrNull { it in addresses }
            return collision?.let { "uses address operand '$it' as a scope" }
        }
    }
}

data class SemanticEffect(
    val domain: EffectDomain,
    val operation: EffectOperation,
    val resource: String,
    val transition: ResourceStateTransition? = defaultTransition(operation),
    val external: Boolean = true,
    val sourceCapability: String? = null,
    val recovery: RecoverySemantics? = null,
    val resourceBinding: ResourceOperandBinding? = null
) {
    init {
        require(resource.isNotBlank()) { "Semantic effect resource must not be blank." }
        require(transition == defaultTransition(operation)) {
            "Semantic effect transition must match operation '$operation'."
        }
        if (resourceBinding != null) {
            require(recovery == null && resourceBinding.supports(operation, external))
            require(ResourceOperandBinding.isValidResourceType(resource))
        }
        if (recovery != null) {
            require(domain == EffectDomain.STATE_RECOVERY) {
                "Recovery semantics require the STATE_RECOVERY effect domain."
            }
            when (recovery.kind) {
                RecoveryEffectKind.RECOVERY_POINT_CAPTURE -> require(operation == EffectOperation.CREATE) {
                    "Recovery-point capture must be represented by a CREATE state transition."
                }
                RecoveryEffectKind.STATE_RESTORE -> require(operation == EffectOperation.UPSERT) {
                    "State restore must remain UPSERT until create-versus-replace intent is explicitly authored."
                }
            }
        }
    }

    companion object {
        fun defaultTransition(operation: EffectOperation): ResourceStateTransition? = when (operation) {
            EffectOperation.CREATE -> ResourceStateTransition(ResourceState.ABSENT, ResourceState.PRESENT)
            EffectOperation.UPDATE -> ResourceStateTransition(ResourceState.PRESENT, ResourceState.PRESENT)
            EffectOperation.DELETE -> ResourceStateTransition(ResourceState.PRESENT, ResourceState.ABSENT)
            EffectOperation.UPSERT -> ResourceStateTransition(ResourceState.UNKNOWN, ResourceState.PRESENT)
            EffectOperation.READ,
            EffectOperation.EXECUTE,
            EffectOperation.EMIT,
            EffectOperation.UNKNOWN -> null
        }
    }
}

/**
 * A canonical effect and its operand role, defined together by the effect owner.
 * Alternatives name equivalent parameter slots, not additional affected resources.
 * Exactly one must be present. Empty, missing or ambiguous alternatives cannot
 * establish a resource binding. This does not infer addresses from effect labels.
 * Portable alternatives stay outside SemanticEffect to preserve historical
 * identities. Explicit module bindings have no alternatives and are graph data.
 */
data class BoundSemanticEffect(val effect: SemanticEffect, val parameterAlternatives: List<String> = emptyList()) {
    fun parameterIn(parameters: Set<String>): String? = parameterAlternatives.filter { it in parameters }.singleOrNull()
}

fun defaultTransition(operation: EffectOperation): ResourceStateTransition? =
    SemanticEffect.defaultTransition(operation)

fun SemanticEffect.canonicalObservationValue(): String {
    val base = listOf(
        domain.name,
        operation.name,
        observationField(resource),
        transition?.let { "${it.from.name}->${it.to.name}" }.orEmpty(),
        external.toString(),
        sourceCapability?.let { if (it.isEmpty()) "%EMPTY" else observationField(it) }.orEmpty()
    ).joinToString(":")
    resourceBinding?.let {
        // Preserve the graph identity of already reviewed input-only roles.
        val role = canonicalRecord(it.parameter, it.scopeParameter.orEmpty())
        return "$base:operand=$role" + when {
            it.output != null -> ":output=" + canonicalRecord(it.output)
            it.preservesAs != null -> ":preservesAs=" + canonicalRecord(it.preservesAs)
            else -> ""
        }
    }
    return recovery?.let { "$base:recovery=${it.canonicalValue()}" } ?: base
}

private fun observationField(value: String): String = value.replace("%", "%25").replace(":", "%3A")

private fun RecoverySemantics.canonicalValue(): String = canonicalRecord(
    kind.name,
    source?.canonicalValue().orEmpty(),
    target?.canonicalValue().orEmpty(),
    retention.orEmpty()
)

private fun RecoveryEndpoint.canonicalValue(): String = canonicalRecord(kind.name, identity)

private fun canonicalRecord(vararg values: String): String = values.joinToString(separator = "|") { value ->
    "${value.length}:$value"
}
