// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import java.io.File
import kotlin.test.*
import org.flowlang.adapters.continuity.AdapterContinuityDecision
import org.flowlang.adapters.continuity.AdapterContinuityScopedSupport
import org.flowlang.adapters.continuity.UnresolvedAdapterContinuitySatisfactionException
import org.flowlang.adapters.contract.StaticAdapterCatalog
import org.flowlang.adapters.control.AdapterControlDecision
import org.flowlang.adapters.control.AdapterControlFamily
import org.flowlang.adapters.control.AdapterControlMaterializationLoader
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.requireAccepted
import org.flowlang.frontend.FrontendCompilerComposition
import org.flowlang.frontend.intent.IntentYamlFrontend
import org.flowlang.frontend.source.FlowSourceFrontend
import org.flowlang.generators.manifest.*
import org.flowlang.modules.ModuleRegistry
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.targets.TargetRegistryYamlLoader

class ProjectionCompositionTests {
    private val authorization by lazy {
        IntentYamlFrontend(FrontendCompilerComposition.compiler(ModuleRegistry()))
            .compile(File("examples/intent/checkout-build-image.intent.yaml")).requireAccepted().authorization
    }

    private fun registration(
        id: String,
        vararg rules: (TargetNativeProjectionCatalog) -> TargetProjectionCapabilityResolver,
        continuity: List<AdapterContinuityScopedSupport> = emptyList(),
        controlRule: ControlClaimRule? = null
    ) =
        ProjectionRegistration(object : TargetManifestGenerator {
            override val target = id
            override fun generate(authorization: TargetProjectionAuthorization): TargetManifest = error("No generation")
        }, {
            object : TargetManifestRenderer {
                override val target = id
                override val artifactFileName = "$id.result"
                override fun render(manifest: TargetManifest): String = error("No rendering")
            }
        }, *rules, continuity = continuity, controlRule = controlRule)

    @Test fun evidenceFollowsTheDeclaredSubsetAndProviderIdentity() {
        val ids = listOf("estuary", "upland", "canopy")
        val template = ReferenceTargetProjections.allContinuity().first()
        val supports = ids.associateWith { template.copy(target = it) }
        val registrations = ids.map { id ->
            registration(id, continuity = listOf(supports.getValue(id)), controlRule = { catalog, declared, proof, claim ->
                assertEquals(id, catalog.target)
                assertEquals(id, declared.target)
                assertSame(authorization, proof)
                claim.copy(mechanism = id)
            })
        }
        val composition = ProjectionComposition(registrations)
        val providers = composition.providers(StandardEnvironmentSafetyPolicyNotes.policy())
        val claim = AdapterControlMaterializationLoader.load(File(".")).targets.first().claims.first()
        for (id in ids) {
            val provider = providers.requireProvider(id)
            val replacement = TargetProjectionProvider(provider.generator, provider.renderer)
            val subset = TargetProjectionRegistry.of(provider)
            val capability = TargetCapability(id, "base")
            assertEquals(listOf(supports.getValue(id)), composition.continuity(providers, setOf(id)))
            assertEquals(listOf(supports.getValue(id)), composition.continuity(subset, ids.toSet()))
            assertTrue(composition.continuity(subset, ids.toSet() - id).isEmpty())
            val rule = assertNotNull(composition.controlRule(subset, id, capability, authorization))
            assertEquals(claim.copy(mechanism = id), rule(claim))
            for (missing in listOf(TargetProjectionRegistry.of(replacement), TargetProjectionRegistry.empty())) {
                assertTrue(composition.continuity(missing, ids.toSet()).isEmpty())
                assertNull(composition.controlRule(missing, id, capability, authorization))
            }
        }
        assertEquals(supports.values.toSet(), composition.allContinuity().toSet())
        assertFailsWith<IllegalArgumentException> { registration("foreign", continuity = supports.values.toList()) }
        val alias = StaticAdapterCatalog.of(listOf(ids.first() to providers.requireProvider(ids.last())))
        assertFailsWith<IllegalArgumentException> { composition.continuity(alias, ids.toSet()) }
        val invalid = ProjectionComposition(listOf(registration("other", controlRule = { _, _, _, original ->
            original.copy(family = AdapterControlFamily.entries.first { it != original.family })
        })))
        val active = invalid.providers(StandardEnvironmentSafetyPolicyNotes.policy())
        val rename = assertNotNull(invalid.controlRule(active, "other", TargetCapability("other", "base"), null))
        assertFailsWith<IllegalArgumentException> { rename(claim) }
    }

    @Test fun aSubsetNeedsOnlyItsOwnContinuityEvidenceWhileThePortfolioStillChecksAllFiles() {
        ContractResourceResolver().open().use { snapshot ->
            val root = snapshot.root
            val id = "github-actions"
            val targets = TargetRegistryYamlLoader.loadDirectory(File(root, "targets")).filterKeys { it == id }
            val provider = ReferenceTargetProjections.fromContracts(root).requireProvider(id)
            val original = TargetProjectionRegistry.of(provider)
            val replacement = TargetProjectionRegistry.of(TargetProjectionProvider(provider.generator, provider.renderer))
            val evidence = ReferenceAdapterEvidence
            assertEquals("PASS", evidence.scopedSupportIntegrity(root).analyze().status)
            assertTrue(File(root, "tools/probe_jenkins_output.py").delete())
            assertEquals("FAIL", evidence.scopedSupportIntegrity(root).analyze().status)
            val plan = authorization.executionPlan
            assertEquals(AdapterContinuityDecision.MATCHED, evidence.continuity(root, targets, original).assess(plan, id).decision)
            evidence.executionGate(root, targets, original).requireAuthorized(authorization, id)
            assertEquals(AdapterContinuityDecision.BLOCKED, evidence.continuity(root, targets, replacement).assess(plan, id).decision)
            assertFailsWith<UnresolvedAdapterContinuitySatisfactionException> {
                evidence.executionGate(root, targets, replacement).requireAuthorized(authorization, id)
            }
            assertEquals(AdapterContinuityDecision.BLOCKED,
                evidence.continuity(root, targets, original, scopedSupports = emptyList()).assess(plan, id).decision)
        }
    }

    @Test fun retryClaimsRequireTheRegisteredPairAndRespectExplicitDocuments() {
        val root = File(".")
        val id = "jenkins"
        val targets = TargetRegistryYamlLoader.loadDirectory(File("targets")).filterKeys { it == id }
        val proof = FlowSourceFrontend(FrontendCompilerComposition.compiler(ModuleRegistry()))
            .compile(File("flow-adapter-jenkins/src/runtimeTest/retry-success.flow")).requireAccepted().authorization
        val provider = ReferenceTargetProjections.fromContracts(root).requireProvider(id)
        val original = TargetProjectionRegistry.of(provider)
        val replacement = TargetProjectionRegistry.of(TargetProjectionProvider(provider.generator, provider.renderer))
        val document = AdapterControlMaterializationLoader.load(root)
        val evidence = ReferenceAdapterEvidence
        assertEquals(AdapterControlDecision.MATCHED, evidence.assessControl(root, targets, original, proof, id).decision)
        assertEquals(AdapterControlDecision.BLOCKED, evidence.assessControl(root, targets, replacement, proof, id).decision)
        assertEquals(AdapterControlDecision.MATCHED, evidence.control(root, targets, original).assess(proof, id).decision)
        assertEquals(AdapterControlDecision.BLOCKED, evidence.control(root, targets, original, document).assess(proof, id).decision)
    }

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
