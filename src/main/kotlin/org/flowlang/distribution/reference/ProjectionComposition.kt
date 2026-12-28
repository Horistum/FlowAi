// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import org.flowlang.adapters.contract.AdapterCatalog
import org.flowlang.adapters.contract.StaticAdapterCatalog
import org.flowlang.adapters.continuity.AdapterContinuityScopedSupport
import org.flowlang.adapters.control.AdapterControlClaim
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.CompilationAuthorization
import org.flowlang.generators.manifest.TargetManifestGenerator
import org.flowlang.generators.manifest.TargetManifestRenderer
import org.flowlang.generators.manifest.TargetNativeProjectionCatalog
import org.flowlang.generators.manifest.TargetProjectionCapabilityResolver
import org.flowlang.generators.manifest.TargetProjectionProvider
import org.flowlang.generators.manifest.TargetProjectionRegistry
import org.flowlang.generators.manifest.providerFor
import org.flowlang.safety.EnvironmentSafetyPolicy

/** A rule can refine a single validated claim, never another target's record. */
internal typealias ControlClaimRule = (
    TargetNativeProjectionCatalog, TargetCapability, CompilationAuthorization?, AdapterControlClaim
) -> AdapterControlClaim

/** Only the distribution can associate a chain of trusted rules with a provider. */
internal class ProjectionRegistration(
    generator: TargetManifestGenerator,
    private val renderer: (EnvironmentSafetyPolicy) -> TargetManifestRenderer,
    vararg rules: (TargetNativeProjectionCatalog) -> TargetProjectionCapabilityResolver,
    continuity: List<AdapterContinuityScopedSupport> = emptyList(),
    val controlRule: ControlClaimRule? = null
) {
    val target = generator.target
    private val registration = TargetProjectionProvider.Registration(generator)
    private val scopes = rules.toList()
    val continuity = continuity.toList().also { supports ->
        require(supports.all { it.target == target }) { "Continuity evidence belongs to a different target." }
    }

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

    private fun owned(active: AdapterCatalog<TargetProjectionProvider>, target: String):
        Pair<ProjectionRegistration, TargetNativeProjectionCatalog>? {
        val provider = active.providerFor(target) ?: return null
        val registration = entries.adapterFor(target)?.takeIf { it.owns(provider) } ?: return null
        return registration to provider.nativeProjectionCatalog
    }

    /** Build-time integrity checks cover the whole portfolio, including inactive registrations. */
    fun allContinuity() = entries.targetIds.flatMap { entries.requireAdapter(it).continuity }

    fun continuity(active: AdapterCatalog<TargetProjectionProvider>, targets: Set<String>) =
        targets.flatMap { owned(active, it)?.first?.continuity.orEmpty() }

    fun controlRule(
        active: AdapterCatalog<TargetProjectionProvider>,
        target: String,
        declared: TargetCapability,
        authorization: CompilationAuthorization?
    ): ((AdapterControlClaim) -> AdapterControlClaim)? {
        require(declared.target == target) { "The capability belongs to a different target." }
        val (registration, catalog) = owned(active, target) ?: return null
        val rule = registration.controlRule ?: return null
        authorization?.requireIntegrity()
        return { claim ->
            rule(catalog, declared, authorization, claim).also {
                require(it.family == claim.family) { "A control rule cannot change the claim family." }
            }
        }
    }

    fun capabilityResolver(active: AdapterCatalog<TargetProjectionProvider>) =
        TargetProjectionCapabilityResolver { authorization, target, declared ->
            authorization.requireIntegrity()
            require(declared.target == target) { "The capability belongs to a different target." }
            val (registration, catalog) = owned(active, target) ?: return@TargetProjectionCapabilityResolver declared
            registration.resolvers(catalog).fold(declared) { current, resolver ->
                resolver.resolve(authorization, target, current).also {
                    require(it.target == target) { "A projection scope cannot change the selected target." }
                }
            }
        }
}
