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
            require(Effects.bound(entries) == effects && entries.distinct().size == entries.size) {
                "Module resource bindings must cover every effect exactly once."
            }
            return entries.map { effect(it.bucket, it.resource, it.binding) }
        }
        return ModuleEffectBucket.entries.flatMap { bucket ->
            bucket.labels(effects).map { resource -> effect(bucket, resource) }
        }.distinct()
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
