// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.intent

import org.flowlang.controls.AuthoredControlEvidenceTextAuthority
import org.flowlang.controls.AuthoredControlEvidenceTextStatus

/**
 * Detects contradictions between retained source language and normalized intent.
 *
 * Scenario normalizers are heuristic by definition. Their output must therefore
 * never override an explicit negative statement merely because the same noun is
 * present in the request. This authority is intentionally independent from any
 * scenario pack so every normalization entrypoint receives the same fail-closed
 * protection before AST lowering.
 */
object IntentSourceContradictionAuthority {
    fun validationIssues(intent: IntentDocument): List<IntentValidationIssue> =
        validationIssues(intent.workflows.flatMap(IntentWorkflow::operations), intent.sourceDirectives(), null, intent.failure)

    /** The submitted description cannot erase a denial in the independently captured request. */
    internal fun validationIssues(
        steps: List<IntentStep>,
        description: IntentSourceDirectiveAuthority.Snapshot,
        request: IntentSourceDirectiveAuthority.Snapshot?,
        failure: IntentFailurePolicy,
        bindings: List<IntentBindingEvidence> = emptyList()
    ): List<IntentValidationIssue> {
        // A provider can omit a denial from its description. Both independent
        // snapshots retain authority, and neither can authorize an extra step.
        val denied = description.deniedCapabilities + request?.deniedCapabilities.orEmpty()
        val concept = IntentSourceDirectiveConcept.BACKUP
        val backupDenied = description[concept].hasNegatedMention || request?.get(concept)?.hasNegatedMention == true
        val backupConflict = backupDenied && declaresPositiveBackupEvidence(steps)
        return buildList {
            if (backupConflict) add(
                IntentValidationIssue(
                    level = "error",
                    code = "CONTRADICTORY_BACKUP_EVIDENCE",
                    message = "The source denies a backup but the intent declares positive backup evidence. Clarify the contradiction before lowering."
                )
            )
            val implemented = bindings.flatMapTo(mutableSetOf()) { it.implementedCapabilities }
            failure.capabilities().mapTo(implemented) { it.name }
            for (capability in denied) {
                if (capability.name !in implemented && steps.none { it.capability == capability }) continue
                if (backupConflict && capability == StandardCapability.BACKUP) continue
                add(IntentValidationIssue(
                    level = "error",
                    code = "CONTRADICTORY_SOURCE_OPERATION",
                    message = "The source explicitly forbids $capability. Clarify the contradiction before lowering."
                ))
            }
        }
    }

    private fun declaresPositiveBackupEvidence(steps: List<IntentStep>): Boolean {
        if (steps.any { it.capability == StandardCapability.BACKUP }) return true

        return steps.any { step ->
            // A module field with the same spelling carries only its declared data.
            if (step.capability is ModuleCapability) return@any false
            val value = step.params["backup"] ?: return@any false
            val backup = AuthoredControlEvidenceTextAuthority.assess("backup", value)
            backup.status == AuthoredControlEvidenceTextStatus.CONFIRMED ||
                backup.normalizedValue in UNVERIFIED_BACKUP_ASSERTIONS
        }
    }

    // Historical status labels still contradict a denial, but cannot prove a backup.
    private val UNVERIFIED_BACKUP_ASSERTIONS = setOf("required", "available", "created")
}
