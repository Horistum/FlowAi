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
        validationIssues(intent.workflows.flatMap(IntentWorkflow::operations), intent.sourceDirectives(), null)

    /** The submitted description cannot erase a denial in the independently captured request. */
    internal fun validationIssues(
        steps: List<IntentStep>,
        description: IntentSourceDirectiveAuthority.Snapshot,
        request: IntentSourceDirectiveAuthority.Snapshot?
    ): List<IntentValidationIssue> {
        if (!declaresPositiveBackupEvidence(steps)) return emptyList()
        val concept = IntentSourceDirectiveConcept.BACKUP
        if (!description[concept].hasNegatedMention && request?.get(concept)?.hasNegatedMention != true) {
            return emptyList()
        }
        return listOf(
            IntentValidationIssue(
                level = "error",
                code = "CONTRADICTORY_BACKUP_EVIDENCE",
                message = "The retained source explicitly denies an available backup, but the normalized intent declares positive backup evidence. The contradiction must be clarified; a BACKUP step or backup=required value cannot be synthesized from the word 'backup' alone."
            )
        )
    }

    private fun declaresPositiveBackupEvidence(steps: List<IntentStep>): Boolean {
        if (steps.any { it.capability == StandardCapability.BACKUP }) return true

        return steps.any { step ->
            val value = step.params["backup"] ?: return@any false
            val backup = AuthoredControlEvidenceTextAuthority.assess("backup", value)
            backup.status == AuthoredControlEvidenceTextStatus.CONFIRMED ||
                backup.normalizedValue in UNVERIFIED_BACKUP_ASSERTIONS
        }
    }

    // Historical status labels still contradict a denial, but cannot prove a backup.
    private val UNVERIFIED_BACKUP_ASSERTIONS = setOf("required", "available", "created")
}
