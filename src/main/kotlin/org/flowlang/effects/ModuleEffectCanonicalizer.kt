// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.effects

import org.flowlang.modules.Effects
import org.flowlang.modules.ModuleEffectBucket

/** Preserve the declared operation and identity without inferring a domain from the resource label. */
object ModuleEffectCanonicalizer {
    fun canonicalize(effects: Effects): List<SemanticEffect> {
        val entries = effects.resourceBindings
        if (entries.isNotEmpty()) {
            effects.resourceBindingError()?.let { throw IllegalArgumentException("Invalid module effect. It $it.") }
            return entries.map { effect(it.bucket, it.resource, it.binding) }
        }
        return ModuleEffectBucket.entries.flatMap { bucket ->
            bucket.labels(effects).map { resource -> effect(bucket, resource) }
        }.distinct()
    }

    /** Reuse the projection itself when checking claims arriving from an execution plan. */
    fun isDeclaredProjection(candidate: SemanticEffect): Boolean =
        ModuleEffectBucket.entries.any { bucket ->
            bucket.operation == candidate.operation && bucket.external == candidate.external &&
                effect(bucket, candidate.resource, candidate.resourceBinding) == candidate
        }

    private fun effect(
        bucket: ModuleEffectBucket,
        resource: String,
        binding: ResourceOperandBinding? = null
    ) = SemanticEffect(
        domain = EffectDomain.UNKNOWN,
        operation = bucket.operation,
        resource = resource,
        external = bucket.external,
        resourceBinding = binding
    )
}
