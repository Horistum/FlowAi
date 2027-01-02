// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.frontend.outcomes

import com.fasterxml.jackson.annotation.JsonInclude
import org.flowlang.frontend.ai.RequirementSelector
import org.flowlang.frontend.ai.RequiredFailureDisposition

enum class ExpectedOperationStatus { SUCCEEDED, FAILED, COMPLETED }
enum class OperationPresence { REQUIRED, WHEN_REACHED }
data class AttemptOutcomePolicy(val status: ExpectedOperationStatus, val presence: OperationPresence = OperationPresence.REQUIRED)
enum class RecoveryPath { NOT_NEEDED, RECOVERED, PROPAGATED, FAILED }
enum class ExpectedRecoveryPath { NOT_NEEDED, RECOVERED, PROPAGATED, RECOVER_IF_NEEDED, PROPAGATE_IF_NEEDED }
data class RecoveryEvidenceRequirement(
    val id: String,
    val protected: List<RequirementSelector>,
    val handler: List<RequirementSelector>,
    val disposition: RequiredFailureDisposition,
    val expected: ExpectedRecoveryPath,
    val verificationOperations: List<String> = emptyList()
)
enum class CompensationKind { RESTORE, REMOVE_CREATED }

/** References are independent operation requirement IDs, never operation labels. */
data class CompensationRequirement(
    val id: String,
    val kind: CompensationKind,
    val change: String,
    val undo: String,
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val baseline: String? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val verification: String? = null,
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val facts: List<String> = emptyList(),
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val recovery: String? = null
)

data class CompensationResult(
    val id: String,
    val state: OperationOutcomeState,
    val code: String,
    val invocationIds: List<String> = emptyList(),
    val observationIds: List<String> = emptyList()
)

data class RunEvidenceRequirement(
    val workflow: String,
    val status: ExpectedOperationStatus,
    val recoveries: List<RecoveryEvidenceRequirement> = emptyList(),
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val compensations: List<CompensationRequirement> = emptyList()
)

/** Observer-attested invocation history. It records events; it is never an executable plan. */
data class ObservedInvocation(
    val id: String,
    val nodeId: String,
    val attempt: Int,
    val startedAt: String,
    val completedAt: String,
    val status: ObservationStatus,
    val errorId: String? = null,
    val causedBy: String? = null,
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val branchIndex: Int? = null,
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val cancelledNodeIds: List<String> = emptyList()
)
data class OperationRunObservation(
    val formatVersion: Int,
    val id: String,
    val contractSha256: String,
    val graphDigest: String,
    val runId: String,
    val challenge: String,
    val workflow: String,
    val startedAt: String,
    val completedAt: String,
    val complete: Boolean,
    val status: ObservationStatus,
    val errorId: String? = null,
    val sourceSha256: String,
    val sourceSizeBytes: Int,
    val invocations: List<ObservedInvocation>
)
data class ObservedRecovery(
    val regionId: String,
    val path: RecoveryPath,
    val triggeringInvocationId: String?,
    val errorId: String?,
    val handlerInvocationIds: List<String>
)
data class RecoveryEvidenceResult(
    val id: String,
    val state: OperationOutcomeState,
    val code: String,
    val observation: ObservedRecovery? = null,
    val verificationOperationIds: List<String> = emptyList()
)
/** Digest-bound correlation targets, not an executable graph or permission to run. */
data class InvocationTarget(val nodeId: String, val capability: String,
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY)
    val outputs: List<String> = emptyList(),
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY)
    val componentInputs: List<String> = emptyList(),
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY)
    val parallelPath: Map<String, Int> = emptyMap(),
    @get:JsonInclude(JsonInclude.Include.NON_NULL) val branchCount: Int? = null,
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val failFastForks: List<String> = emptyList()
)
data class RunEvidenceReview(
    val state: OperationOutcomeState,
    val code: String,
    val observationId: String? = null,
    val status: ObservationStatus? = null,
    val invocations: List<ObservedInvocation> = emptyList(),
    val recoveries: List<RecoveryEvidenceResult> = emptyList(),
    val invocationTargets: List<InvocationTarget> = emptyList(),
    @get:JsonInclude(JsonInclude.Include.NON_EMPTY) val compensations: List<CompensationResult> = emptyList(),
    val scope: String = "bounded-sequential-trace-and-declared-recovery-postconditions"
) {
    val traceTruth: String get() = "trusted-observer-assertion"
}
