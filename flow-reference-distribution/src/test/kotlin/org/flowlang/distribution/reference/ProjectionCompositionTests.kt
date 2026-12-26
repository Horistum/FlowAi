// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import java.io.File
import kotlin.test.*
import org.flowlang.adapters.contract.StaticAdapterCatalog
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.generators.manifest.*
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes

class ProjectionCompositionTests {
    private val authorization by lazy {
        IntentYamlFrontend(FrontendCompilerComposition.compiler(ModuleRegistry()))
            .compile(File("examples/intent/checkout-build-image.intent.yaml")).requireAccepted().authorization
    }

    private fun registration(id: String, vararg rules: (TargetNativeProjectionCatalog) -> TargetProjectionCapabilityResolver) =
        ProjectionRegistration(object : TargetManifestGenerator {
            override val target = id
            override fun generate(authorization: TargetProjectionAuthorization): TargetManifest = error("No generation")
        }, {
            object : TargetManifestRenderer {
                override val target = id
                override val artifactFileName = "$id.result"
                override fun render(manifest: TargetManifest): String = error("No rendering")
            }
        }, *rules)

    @Test fun onlyTheSelectedRegistrationMayRefineCapabilitiesInDeclaredOrder() {
        val ids = (1..11).map { "custom-$it" }
        val trace = mutableListOf<String>()
        fun rule(id: String, stage: Int): (TargetNativeProjectionCatalog) -> TargetProjectionCapabilityResolver = { catalog ->
            assertEquals(id, catalog.target)
            trace += "$id:$stage"
            TargetProjectionCapabilityResolver { proof, target, current ->
                assertSame(authorization, proof)
                assertEquals(id, target)
                current.copy(description = current.description + stage)
            }
        }
        val registrations = ids.map { registration(it, rule(it, 1), rule(it, 2)) }
        val composition = ProjectionComposition(registrations.reversed())
        val active = composition.providers(StandardEnvironmentSafetyPolicyNotes.policy())
        val resolver = composition.capabilityResolver(active)
        for (id in ids) {
            trace.clear()
            val declared = TargetCapability(id, "base")
            assertEquals(declared.copy(description = "base12"), resolver.resolve(authorization, id, declared))
            assertEquals(listOf("$id:1", "$id:2"), trace)
            val absent = composition.capabilityResolver(TargetProjectionRegistry.empty())
            assertSame(declared, absent.resolve(authorization, id, declared))
            val untrusted = ProjectionComposition(emptyList()).capabilityResolver(active)
            assertSame(declared, untrusted.resolve(authorization, id, declared))
            assertEquals(2, trace.size)
        }
    }

    @Test fun theSameIdOrReassembledComponentsCannotInheritAnotherRegistrationsEvidence() {
        val id = "shared"
        val trusted = ProjectionComposition(listOf(registration(id, {
            TargetProjectionCapabilityResolver { _, _, state -> state.copy(description = "checked") }
        })))
        val policy = StandardEnvironmentSafetyPolicyNotes.policy()
        val original = trusted.providers(policy).requireProvider(id)
        val foreign = ProjectionComposition(listOf(registration(id))).providers(policy).requireProvider(id)
        val declared = TargetCapability(id, "base")
        for (replacement in listOf(foreign, TargetProjectionProvider(original.generator, original.renderer),
            TargetProjectionProvider(original.generator, foreign.renderer),
            TargetProjectionProvider.Registration(original.generator).bind(original.renderer))) {
            val resolver = trusted.capabilityResolver(TargetProjectionRegistry.of(replacement))
            assertSame(declared, resolver.resolve(authorization, id, declared))
        }
        for (provider in listOf(original, trusted.providers(policy).requireProvider(id))) {
            val resolver = trusted.capabilityResolver(TargetProjectionRegistry.of(provider))
            assertEquals("checked", resolver.resolve(authorization, id, declared).description)
        }
    }

    @Test fun duplicateClaimsAndCrossTargetChangesAreRejected() {
        val first = registration("one", { TargetProjectionCapabilityResolver { _, _, state -> state.copy(target = "other") } })
        assertFailsWith<IllegalArgumentException> { ProjectionComposition(listOf(first, first)) }
        val composition = ProjectionComposition(listOf(first, registration("other")))
        val active = composition.providers(StandardEnvironmentSafetyPolicyNotes.policy())
        val declared = TargetCapability("one", "declared")
        val resolver = composition.capabilityResolver(active)
        assertFailsWith<IllegalArgumentException> { resolver.resolve(authorization, "one", declared) }
        assertFailsWith<IllegalArgumentException> { resolver.resolve(authorization, "other", declared) }
        val alias = StaticAdapterCatalog.of(listOf("one" to active.requireProvider("other")))
        assertFailsWith<IllegalArgumentException> {
            composition.capabilityResolver(alias).resolve(authorization, "one", declared)
        }
    }
}
