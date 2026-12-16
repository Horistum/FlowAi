// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

import org.flowlang.adapters.continuity.*
import org.flowlang.capabilities.SupportLevel
import org.flowlang.capabilities.TargetCapability
import org.flowlang.compiler.CompilationAuthorization
import org.flowlang.generators.manifest.TargetNativeProjectionCatalog
import org.flowlang.generators.manifest.TargetProjectionCapabilityResolver
import org.flowlang.topology.ExecutionTopologyKind
import org.flowlang.topology.ExecutionTopologySupportStatus

/** Promotes the exact native field-to-input contract for one plan; no general value transfer claim. */
class JenkinsDataProjectionScope(private val catalog: TargetNativeProjectionCatalog?) : TargetProjectionCapabilityResolver {
    override fun resolve(authorization: CompilationAuthorization, target: String, declared: TargetCapability): TargetCapability {
        authorization.requireIntegrity()
        if (target != "jenkins" || declared.target != target || catalog?.target != target) return declared
        val required = JenkinsNativeProjectionCatalog.catalog.definitions.filter { it.reference in setOf("helm-template", "test-job") }
        if (!catalog.definitions.containsAll(required)) return declared
        val plan = authorization.executionPlan
        val values = AdapterContinuityRequirementAuthority.derive(plan).filter { it.semantic == AdapterContinuitySemanticContract.DATA_VALUE }
        if (values.isEmpty() || values.any { AdapterContinuityScopedSupportAuthority.matchingSupport(plan, target, it, listOf(support)) == null })
            return declared
        val topology = declared.topologyProfile ?: return declared
        return declared.copy(features = declared.features + ("continuity.value" to SupportLevel.SUPPORTED),
            topologyProfile = topology.copy(declarations = topology.declarations.map {
                if (it.kind != ExecutionTopologyKind.VALUE_PROPAGATION) it else it.copy(
                    status = ExecutionTopologySupportStatus.SUPPORTED, evidenceReference = support.evidenceReferences.first(),
                    detail = "Native rendered text feeds the configured test job input after successful completion in the same lexical block.")
            }))
    }

    companion object {
        val support = AdapterContinuityScopedSupport(
            target = "jenkins", family = AdapterContinuityFamily.DATA,
            semantic = AdapterContinuitySemanticContract.DATA_VALUE, sourceAction = "helm.template",
            targetAction = "jenkins.test", channel = "text", targetInput = "target",
            endpointScope = AdapterContinuityEndpointScope.SEQUENTIAL_SINGLE_SOURCE_VALUE,
            evidenceReferences = listOf(
                "src/main/kotlin/org/flowlang/targets/builtin/JenkinsDataValueScope.kt",
                "src/main/kotlin/org/flowlang/targets/builtin/JenkinsManifestRenderer.kt",
                "src/test/kotlin/JenkinsNativeDataProjectionTests.kt",
                "tools/probe_jenkins_output.py"),
            limitations = listOf("Only the text output is transferred to the test input after normal completion in the same lexical block.",
                "No branch escape, generic object transfer, persistence or cross-job state is inferred."))
    }
}
