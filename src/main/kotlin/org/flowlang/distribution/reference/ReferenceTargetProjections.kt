// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.distribution.reference

import java.io.File
import org.flowlang.io.FlowRepository
import org.flowlang.modules.ModuleCatalog
import org.flowlang.modules.ModuleRegistry
import org.flowlang.adapters.continuity.BuiltInAdapterContinuityScopedSupport
import org.flowlang.adapters.continuity.AdapterContinuityScopedCapabilityResolver
import org.flowlang.adapters.control.AdapterControlAssessment
import org.flowlang.adapters.control.AdapterControlMaterializationAuthority
import org.flowlang.adapters.control.AdapterControlMaterializationDocument
import org.flowlang.adapters.control.AdapterControlMaterializationLoader
import org.flowlang.adapters.control.AdapterControlClaimStatus
import org.flowlang.adapters.control.AdapterControlFamily
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.CompilationAuthorization
import org.flowlang.adapters.contract.AdapterCatalog
import org.flowlang.generators.manifest.TargetProjectionCapabilityResolver
import org.flowlang.generators.manifest.TargetStructuralProjectionKind
import org.flowlang.generators.manifest.TargetStructuralProjectionSupportScope
import org.flowlang.generators.manifest.providerFor
import org.flowlang.targets.builtin.GitHubConditionProjectionScope
import org.flowlang.targets.builtin.JenkinsDataProjectionScope
import org.flowlang.targets.builtin.JenkinsRetryProjectionScope
import org.flowlang.targets.builtin.JenkinsMatchProjectionScope
import org.flowlang.targets.builtin.JenkinsParallelProjectionScope
import org.flowlang.targets.builtin.JenkinsLoopProjectionScope
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.generators.manifest.TargetEnvironmentSafetyEvidenceResolver
import org.flowlang.generators.manifest.TargetProjectionProvider
import org.flowlang.generators.manifest.TargetProjectionRegistry
import org.flowlang.targets.builtin.GitHubActionsManifestGenerator
import org.flowlang.targets.builtin.GitHubActionsManifestRenderer
import org.flowlang.targets.builtin.JenkinsManifestGenerator
import org.flowlang.targets.builtin.JenkinsManifestRenderer
import org.flowlang.targets.builtin.TektonManifestGenerator
import org.flowlang.targets.builtin.TektonManifestRenderer

/** Concrete adapter composition owned by the reference distribution, never by generic authorities. */
object ReferenceTargetProjections {
    internal val scopedContinuity = BuiltInAdapterContinuityScopedSupport.declarations + JenkinsDataProjectionScope.support

    val registry: TargetProjectionRegistry by lazy { create(StandardEnvironmentSafetyPolicyNotes.policy()) }

    fun fromContracts(rootDir: File): TargetProjectionRegistry = create(StandardEnvironmentSafetyPolicyNotes.policy(rootDir))

    private fun create(policy: EnvironmentSafetyPolicy): TargetProjectionRegistry = TargetProjectionRegistry.of(
        TargetProjectionProvider(JenkinsManifestGenerator(), JenkinsManifestRenderer()),
        TargetProjectionProvider(GitHubActionsManifestGenerator(), GitHubActionsManifestRenderer(TargetEnvironmentSafetyEvidenceResolver(policy))),
        TargetProjectionProvider(TektonManifestGenerator(), TektonManifestRenderer())
    )

    val nativeCatalogs: Map<String, org.flowlang.generators.manifest.TargetNativeProjectionCatalog>
        get() = registry.targetIds.associateWith { registry.requireProvider(it).nativeProjectionCatalog }

    internal fun capabilityResolver(
        projections: AdapterCatalog<TargetProjectionProvider>
    ): TargetProjectionCapabilityResolver = TargetProjectionCapabilityResolver { authorization, target, declared ->
        val base = AdapterContinuityScopedCapabilityResolver().resolve(authorization, target, declared)
        val continuity = JenkinsDataProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, base)
        val retry = JenkinsRetryProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, continuity)
        val loop = JenkinsLoopProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, retry)
        val match = JenkinsMatchProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, loop)
        val parallel = JenkinsParallelProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, match)
        GitHubConditionProjectionScope(projections.providerFor(target)?.nativeProjectionCatalog)
            .resolve(authorization, target, parallel)
    }

    internal fun control(
        rootDir: File = FlowRepository.root(),
        targets: Map<String, TargetCapability>,
        projections: AdapterCatalog<TargetProjectionProvider> = fromContracts(rootDir),
        documentOverride: AdapterControlMaterializationDocument? = null,
        scopedJenkinsAuthorization: CompilationAuthorization? = null
    ): AdapterControlMaterializationAuthority {
        val declared = AdapterControlMaterializationAuthority(rootDir, targets, projections, documentOverride)
        // Historical profile sources remain byte-pinned. Explicit caller documents retain
        // their own authority; invalid source evidence must never be repaired by composition.
        if (documentOverride != null || "jenkins" !in targets) return declared
        val retry = projections.providerFor("jenkins")?.nativeProjectionCatalog?.structuralDefinitions?.singleOrNull {
            it.structure == TargetStructuralProjectionKind.RETRY && it.kind == "JENKINS_STRUCTURE" &&
                it.reference == "retry" && it.supportScope == TargetStructuralProjectionSupportScope.PLAN_SCOPED
        } ?: return declared
        val declaredJenkins = targets.getValue("jenkins")
        val verifiedFixedDelay = scopedJenkinsAuthorization?.let {
            JenkinsRetryProjectionScope(projections.providerFor("jenkins")?.nativeProjectionCatalog)
                .resolve(it, "jenkins", declaredJenkins) !== declaredJenkins
        } == true
        val admittedRetrySemantics = setOf("retry.attempt-limit") +
            if (verifiedFixedDelay) setOf("retry.delay.fixed") else emptySet()
        val source = AdapterControlMaterializationLoader.load(rootDir)
        val active = source.copy(targets = source.targets.filter { it.target in targets })
        if (declared.analyze(active).status != "PASS") return declared
        val composed = source.copy(targets = source.targets.map { record ->
            if (record.target != "jenkins") record else record.copy(claims = record.claims.map { claim ->
                if (claim.family != AdapterControlFamily.RETRY) claim else claim.copy(
                    status = AdapterControlClaimStatus.PARTIAL,
                    mechanism = "Native Jenkins retry(count) re-enters the complete sequential body and preserves the attempt limit and early success; leaf materialization and lexical bindings remain independently required.",
                    semantics = claim.semantics.copy(supported = claim.semantics.supported + admittedRetrySemantics,
                        unsupported = claim.semantics.unsupported - admittedRetrySemantics),
                    evidenceReferences = (claim.evidenceReferences + listOf(retry.implementationEvidenceReference,
                        retry.behavioralEvidenceReference,
                        "src/main/kotlin/org/flowlang/targets/builtin/JenkinsRetryProjectionScope.kt")).distinct(),
                    prerequisites = claim.prerequisites + "The composed provider and authorized plan must satisfy JenkinsRetryProjectionScope.",
                    limitations = if (verifiedFixedDelay) listOf(
                        "Plan-scoped fixed zero or whole-second delay for the supported sequential controls; each leaf still needs its own mapping.",
                        "No target-wide delay, variable backoff, failure-filter or cancellation certification."
                    ) else listOf(
                        "Only fixed zero-delay sequential tasks, conditions and nested retries are executable; each leaf still requires its own native mapping.",
                        "No delay, variable backoff, failure-filter, transient-recovery or cancellation certification."
                    )
                )
            })
        })
        return AdapterControlMaterializationAuthority(rootDir, targets, projections, composed)
    }

    internal fun assessControl(
        rootDir: File,
        targets: Map<String, TargetCapability>,
        projections: AdapterCatalog<TargetProjectionProvider>,
        authorization: CompilationAuthorization,
        target: String
    ): AdapterControlAssessment =
        control(rootDir, targets, projections,
            scopedJenkinsAuthorization = authorization.takeIf { target == "jenkins" })
            .assess(authorization, target)

    fun pipeline(
        targets: Map<String, org.flowlang.capabilities.TargetCapability>,
        rootDir: java.io.File = FlowRepository.root(),
        projections: TargetProjectionRegistry = fromContracts(rootDir),
        modules: ModuleCatalog = ModuleRegistry.fromDirectory(File(rootDir, "modules"))
    ): org.flowlang.generators.manifest.TargetManifestGenerationPipeline =
        org.flowlang.generators.manifest.TargetManifestGenerationPipeline(
            targets = targets,
            projections = projections,
            executionGates = listOf(ReferenceAdapterEvidence.executionGate(rootDir, targets, projections)),
            modules = modules
        )
}
