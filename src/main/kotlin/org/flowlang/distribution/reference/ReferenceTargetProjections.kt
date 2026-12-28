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
import org.flowlang.adapters.control.AdapterControlClaim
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
import org.flowlang.generators.manifest.TargetNativeProjectionCatalog
import org.flowlang.targets.builtin.GitHubConditionProjectionScope
import org.flowlang.targets.builtin.JenkinsDataProjectionScope
import org.flowlang.targets.builtin.JenkinsRetryProjectionScope
import org.flowlang.targets.builtin.JenkinsMatchProjectionScope
import org.flowlang.targets.builtin.JenkinsParallelProjectionScope
import org.flowlang.targets.builtin.JenkinsLoopProjectionScope
import org.flowlang.safety.StandardEnvironmentSafetyPolicyNotes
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
    private val composition = ProjectionComposition(listOf(
        ProjectionRegistration(
            JenkinsManifestGenerator(), { JenkinsManifestRenderer() },
            ::JenkinsDataProjectionScope, ::JenkinsRetryProjectionScope, ::JenkinsLoopProjectionScope,
            ::JenkinsMatchProjectionScope, ::JenkinsParallelProjectionScope,
            continuity = listOf(JenkinsDataProjectionScope.support),
            controlRule = ::jenkinsRetryClaim
        ),
        ProjectionRegistration(
            GitHubActionsManifestGenerator(),
            { policy -> GitHubActionsManifestRenderer(TargetEnvironmentSafetyEvidenceResolver(policy)) },
            { AdapterContinuityScopedCapabilityResolver() }, ::GitHubConditionProjectionScope,
            continuity = BuiltInAdapterContinuityScopedSupport.declarations
        ),
        ProjectionRegistration(TektonManifestGenerator(), { TektonManifestRenderer() })
    ))

    internal fun allContinuity() = composition.allContinuity()

    internal fun scopedContinuity(
        targets: Set<String>,
        projections: AdapterCatalog<TargetProjectionProvider>
    ) = composition.continuity(projections, targets)

    val registry: TargetProjectionRegistry by lazy { composition.providers(StandardEnvironmentSafetyPolicyNotes.policy()) }

    fun fromContracts(rootDir: File): TargetProjectionRegistry =
        composition.providers(StandardEnvironmentSafetyPolicyNotes.policy(rootDir))

    val nativeCatalogs: Map<String, org.flowlang.generators.manifest.TargetNativeProjectionCatalog>
        get() = registry.targetIds.associateWith { registry.requireProvider(it).nativeProjectionCatalog }

    internal fun capabilityResolver(
        projections: AdapterCatalog<TargetProjectionProvider>
    ): TargetProjectionCapabilityResolver = composition.capabilityResolver(projections)

    internal fun control(
        rootDir: File = FlowRepository.root(),
        targets: Map<String, TargetCapability>,
        projections: AdapterCatalog<TargetProjectionProvider> = fromContracts(rootDir),
        documentOverride: AdapterControlMaterializationDocument? = null
    ): AdapterControlMaterializationAuthority = controlAuthority(rootDir, targets, projections, documentOverride)

    private fun controlAuthority(
        rootDir: File,
        targets: Map<String, TargetCapability>,
        projections: AdapterCatalog<TargetProjectionProvider>,
        documentOverride: AdapterControlMaterializationDocument?,
        selected: String? = null,
        authorization: CompilationAuthorization? = null
    ): AdapterControlMaterializationAuthority {
        val declared = AdapterControlMaterializationAuthority(rootDir, targets, projections, documentOverride)
        // Explicit documents retain their own authority. Never repair invalid evidence by composition.
        if (documentOverride != null) return declared
        require(selected == null || selected in targets) { "Unknown target '$selected'." }
        require(authorization == null || selected != null) { "A control authorization requires a selected target." }
        val candidates = if (selected == null) targets.keys else setOf(selected)
        val rules = candidates.mapNotNull { target ->
            composition.controlRule(projections, target, targets.getValue(target), authorization)?.let { target to it }
        }.toMap()
        if (rules.isEmpty()) return declared
        val source = AdapterControlMaterializationLoader.load(rootDir)
        val active = source.copy(targets = source.targets.filter { it.target in targets })
        if (declared.analyze(active).status != "PASS") return declared
        val composed = source.copy(targets = source.targets.map { record ->
            val rule = rules[record.target] ?: return@map record
            record.copy(claims = record.claims.map(rule))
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
        controlAuthority(rootDir, targets, projections, null, target, authorization).assess(authorization, target)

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

/** The historical document stays byte-pinned. Fixed delay requires proof for this plan alone. */
private fun jenkinsRetryClaim(
    catalog: TargetNativeProjectionCatalog,
    declared: TargetCapability,
    authorization: CompilationAuthorization?,
    claim: AdapterControlClaim
): AdapterControlClaim {
    if (claim.family != AdapterControlFamily.RETRY) return claim
    val retry = catalog.structuralDefinitions.singleOrNull {
        it.structure == TargetStructuralProjectionKind.RETRY && it.kind == "JENKINS_STRUCTURE" &&
            it.reference == "retry" && it.supportScope == TargetStructuralProjectionSupportScope.PLAN_SCOPED
    } ?: return claim
    val verifiedFixedDelay = authorization?.let {
        JenkinsRetryProjectionScope(catalog).resolve(it, declared.target, declared) !== declared
    } == true
    val admittedRetrySemantics = setOf("retry.attempt-limit") +
        if (verifiedFixedDelay) setOf("retry.delay.fixed") else emptySet()
    return claim.copy(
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
}
