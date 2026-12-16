// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.compiler.testing

import org.flowlang.ai.normalization.IntentProposalReviewEvidence
import org.flowlang.compiler.CanonicalExecutionGraphBuild
import org.flowlang.compiler.CanonicalExecutionGraphGate
import org.flowlang.compiler.CompilationSource
import org.flowlang.intent.IntentValidationReport
import org.flowlang.validator.ValidationReport
import org.flowlang.compiler.CanonicalExecutionGraphBuilder
import org.flowlang.core.FlowMergeContract
import org.flowlang.core.FlowProducerIdentity
import org.flowlang.planner.ExecutionPlan
import org.flowlang.planner.PlannedWorkflowFailurePolicy

/** White-box fixtures for integration regressions. Never a production dependency. */
object CompilerTestFixtures {
    val safetyStatementNestingDepth: Int get() =
        org.flowlang.validator.SafetyBoundaryValidator.MAX_STATEMENT_NESTING_DEPTH

    fun authorizeCompilation(source: CompilationSource, intentValidation: IntentValidationReport?,
        proposalReview: IntentProposalReviewEvidence?, flowValidation: ValidationReport, plannerPlan: ExecutionPlan) =
        CanonicalExecutionGraphGate.authorizeCompilation(source, intentValidation, proposalReview, flowValidation, plannerPlan)

    fun buildGraph(
        plan: ExecutionPlan,
        mergeContracts: List<FlowMergeContract>,
        producerNodeIds: Map<FlowProducerIdentity, String>,
        failurePolicy: PlannedWorkflowFailurePolicy
    ): CanonicalExecutionGraphBuild = CanonicalExecutionGraphBuilder.build(
        plan, mergeContracts, producerNodeIds, failurePolicy
    )
}
