// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.ai

import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import kotlin.test.*

class InfrastructureGoalTests {
    private fun scope(text: String): InfrastructureGoal {
        val coverage = SourceGoalContract.inspect(AiIntentRequest(text), exampleTargets)
        assertTrue(coverage.partial)
        assertNull(coverage.contract)
        assertEquals(listOf(text), coverage.unconsumedClauses)
        return assertNotNull(coverage.infrastructure)
    }

    @Test fun aPipelineForAClusterDoesNotImplyProvisioningOrAnOrchestrator() {
        val goal = scope("create pipeline for aks with terraform")
        assertNull(goal.clusterRole)
        assertNull(goal.managedResource)
        assertNull(goal.orchestrationTarget)
        assertEquals("terraform", goal.implementation)
        assertEquals("existing", scope("Build a Helm workflow for our existing AKS cluster named West-02").clusterState)
        val new = scope("Create a Jenkins pipeline for a new EKS cluster named Research using OpenTofu")
        assertEquals("provision", new.operation)
        assertEquals("EKS cluster named Research", new.managedResource)
        assertEquals("jenkins", new.orchestrationTarget)
    }

    @Test fun theToolRunnerAndWorkloadDestinationAreDifferentRoles() {
        val runner = scope("Create a GitHub Actions workflow to run OpenTofu on the existing EKS cluster named West-3 to provision database Finance.")
        assertEquals("runner", runner.clusterRole)
        assertEquals("EKS cluster named West-3", runner.cluster)
        assertEquals("database Finance", runner.managedResource)
        val workload = scope("Create a Jenkins pipeline to deploy release Finance.v2 to the existing AKS cluster named West-3 using Helm.")
        assertEquals("reuse", workload.clusterRole)
        assertEquals("release Finance.v2", workload.managedResource)
        val verify = scope("Prepare a Tekton pipeline to verify the existing GKE cluster named North using Pulumi.")
        assertEquals("manage-existing", verify.clusterRole)
        assertEquals("verify", verify.operation)
        assertEquals("tekton", verify.orchestrationTarget)
    }

    @Test fun independentRolePhrasesAcceptDifferentToolsOperationsAndLocations() {
        val expected = scope("Using REST, call api path /health on the existing gateway named Frontier")
        assertEquals("call_api", expected.operation)
        assertEquals("path /health", expected.managedResource)
        assertEquals(expected, scope("On the existing gateway named Frontier, call api path /health using REST"))
        val literal = scope("Using REST, call api path /if on the existing gateway named Stage-If")
        assertEquals("path /if", literal.managedResource)
        assertEquals("gateway named Stage-If", literal.cluster)
        val ordinary = SourceGoalContract.inspect(AiIntentRequest("Check out the repository on main and build the image using the required version input. Do not push it."), exampleTargets)
        assertNull(ordinary.infrastructure)
        assertFalse(ordinary.partial)
        val novel = scope("Run Lantern on the existing warehouse named Bay-4 to validate ledger FY26")
        assertEquals("Lantern", novel.implementation)
        assertEquals("runner", novel.clusterRole)
        assertEquals("validate", novel.operation)
        assertEquals("ledger FY26", novel.managedResource)
        assertEquals("warehouse named Bay-4", novel.cluster)
    }

    @Test fun completeScopedClausesComposeAndQualifiersRemainUnresolved() {
        val first = "Using Git, checkout url https://example.org/chart.git on the existing build host"
        val second = "using Helm, deploy release Ledger on the existing production cluster"
        val scoped = scope("$first, then $second.")
        assertEquals("Git", scoped.implementation)
        assertEquals("url https://example.org/chart.git", scoped.managedResource)
        assertEquals("Helm", scoped.following.single().implementation)
        assertEquals("release Ledger", scoped.following.single().managedResource)
        val partial = SourceGoalContract.inspect(AiIntentRequest("$first, then $second if an operator approves"), exampleTargets)
        assertTrue(partial.partial)
        assertNull(partial.infrastructure)
    }

    @Test fun manyCompleteClausesRetainEveryResourceInOrder() {
        val resources = (1..24).map { "path /health/$it" }
        val text = resources.joinToString(" then ") { "Using REST, call api $it on the existing gateway" }
        val first = scope(text)
        assertEquals(resources, (listOf(first) + first.following).map { it.managedResource })
    }

    @Test fun explicitHintsWorkWithUnparsedProseAndRetainNativeExportObligations() {
        val hint = org.flowlang.ai.normalization.OperationScopeHint("Frontier", "relay")
        val request = AiIntentRequest("Noční směna potřebuje výsledek po uzávěrce.", AiIntentContext(operationScope = hint))
        val coverage = SourceGoalContract.inspect(request, exampleTargets)
        assertTrue(coverage.partial)
        assertEquals(listOf(request.userText), coverage.unconsumedClauses)
        assertEquals("relay", coverage.infrastructure?.implementation)
        assertNull(coverage.infrastructure?.clusterRole)
        fun subject(value: String) = SourceGoalContract.inspect(request.copy(context = AiIntentContext(operationScope = hint.copy(subject = value))), exampleTargets)
        assertNotNull(subject("🌊".repeat(160)).infrastructure)
        for (invalid in listOf(" ", "site\u0000name", "🌊".repeat(161))) assertNull(subject(invalid).infrastructure)
        for (text in listOf("Create a pipeline for AKS with Terraform", "Create a pipeline for AKS with Terraform, but only after approval.")) {
            val conflict = SourceGoalContract.inspect(request.copy(userText = text), exampleTargets)
            assertTrue(conflict.partial)
            assertNull(conflict.infrastructure)
        }
    }

    @Test fun qualifiersCannotBeDiscardedToAdmitAnInfrastructureScope() {
        val goal = "Create a pipeline for AKS using Terraform"
        for (request in listOf(AiIntentRequest("$goal, but only after approval."),
            AiIntentRequest("Deploy release R7 on the existing lunar lab named Pole using Fabricator if an operator approves."),
            AiIntentRequest(goal, AiIntentContext(repositoryUrl = "other")))) {
            val coverage = SourceGoalContract.inspect(request, exampleTargets)
            assertNull(coverage.infrastructure)
            assertTrue(coverage.partial)
            assertEquals(listOf(request.userText), coverage.unconsumedClauses)
        }
    }
}
