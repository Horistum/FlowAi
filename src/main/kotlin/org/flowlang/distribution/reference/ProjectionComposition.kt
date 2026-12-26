// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import org.flowlang.adapters.contract.AdapterCatalog
import org.flowlang.adapters.contract.StaticAdapterCatalog
import org.flowlang.generators.manifest.TargetManifestGenerator
import org.flowlang.generators.manifest.TargetManifestRenderer
import org.flowlang.generators.manifest.TargetNativeProjectionCatalog
import org.flowlang.generators.manifest.TargetProjectionCapabilityResolver
import org.flowlang.generators.manifest.TargetProjectionProvider
import org.flowlang.generators.manifest.TargetProjectionRegistry
import org.flowlang.generators.manifest.providerFor
import org.flowlang.safety.EnvironmentSafetyPolicy

/** Only the distribution can associate a chain of trusted rules with a provider. */
internal class ProjectionRegistration(
    generator: TargetManifestGenerator,
    private val renderer: (EnvironmentSafetyPolicy) -> TargetManifestRenderer,
    vararg rules: (TargetNativeProjectionCatalog) -> TargetProjectionCapabilityResolver
) {
    val target = generator.target
    private val registration = TargetProjectionProvider.Registration(generator)
    private val scopes = rules.toList()

    fun provider(policy: EnvironmentSafetyPolicy) = registration.bind(renderer(policy))

    fun owns(provider: TargetProjectionProvider) = registration.owns(provider)

    fun resolvers(catalog: TargetNativeProjectionCatalog): List<TargetProjectionCapabilityResolver> {
        require(catalog.target == target) { "A projection scope cannot consume another provider's catalog." }
        return scopes.map { it(catalog) }
    }
}

/** A missing registration or provider cannot add support to the declared capability. */
internal class ProjectionComposition(registrations: List<ProjectionRegistration>) {
    private val entries = StaticAdapterCatalog.of(registrations.map { it.target to it })

    fun providers(policy: EnvironmentSafetyPolicy): TargetProjectionRegistry =
        TargetProjectionRegistry.of(entries.targetIds.map { entries.requireAdapter(it).provider(policy) })

    fun capabilityResolver(active: AdapterCatalog<TargetProjectionProvider>) =
        TargetProjectionCapabilityResolver { authorization, target, declared ->
            authorization.requireIntegrity()
            require(declared.target == target) { "The capability belongs to a different target." }
            val provider = active.providerFor(target) ?: return@TargetProjectionCapabilityResolver declared
            val registration = entries.adapterFor(target) ?: return@TargetProjectionCapabilityResolver declared
            if (!registration.owns(provider)) return@TargetProjectionCapabilityResolver declared
            registration.resolvers(provider.nativeProjectionCatalog).fold(declared) { current, resolver ->
                resolver.resolve(authorization, target, current).also {
                    require(it.target == target) { "A projection scope cannot change the selected target." }
                }
            }
        }
}
