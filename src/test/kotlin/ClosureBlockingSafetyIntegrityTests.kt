// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import org.flowlang.controls.AuthoredControlEvidenceTextAuthority
import org.flowlang.controls.AuthoredControlEvidenceTextStatus
import org.flowlang.controls.CanonicalControlRequirementAuthority
import org.flowlang.controls.ControlDecisionStatus
import org.flowlang.controls.ControlEvidenceStatus
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.IntentBoolean
import org.flowlang.intent.IntentPolicy
import org.flowlang.intent.IntentPolicyType
import org.flowlang.intent.IntentStep
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentWorkflow
import org.flowlang.intent.IntentWorkflowKind
import org.flowlang.intent.PolicyCondition
import org.flowlang.intent.RetentionConstraintKind
import org.flowlang.intent.StandardCapability

class ClosureBlockingSafetyIntegrityTests {
    @Test
    fun contradictoryDryRunSettingsCannotBeResolvedByOrderOrAModeAlias() {
        fun decision(vararg steps: IntentStep): ControlDecisionStatus {
            val workflow = IntentWorkflow(name = "work", kind = IntentWorkflowKind.CUSTOM, steps = steps.toList())
            val policy = IntentPolicy("preview", IntentPolicyType.SAFETY, "requiresDryRun")
            return CanonicalControlRequirementAuthority.assess(
                IntentDocument(name = "case", workflows = listOf(workflow), policies = listOf(policy))
            ).decision.status
        }
        val preview = IntentStep("preview", StandardCapability.CUSTOM, params = mapOf("mode" to IntentString("dry-run")))
        val execute = IntentStep("execute", StandardCapability.CUSTOM, params = mapOf("dryRun" to IntentBoolean(false)))
        assertEquals(ControlDecisionStatus.ALLOWED, decision(preview))
        assertEquals(ControlDecisionStatus.BLOCKED, decision(preview.copy(params = preview.params + execute.params)))
        assertEquals(ControlDecisionStatus.BLOCKED, decision(preview, execute))
        assertEquals(ControlDecisionStatus.BLOCKED, decision(execute, preview))
    }

    @Test
    fun policyRetentionRequiresTheSamePositiveDurationAndADeclaredSafetyPurpose() {
        val step = IntentStep("remove", StandardCapability.CLEANUP)
        val workflow = IntentWorkflow(name = "work", kind = IntentWorkflowKind.CLEANUP, steps = listOf(step))
        fun decision(condition: String, purpose: IntentPolicyType = IntentPolicyType.SAFETY): ControlDecisionStatus {
            val policy = IntentPolicy("limit", purpose, condition)
            val intent = IntentDocument(name = "case", workflows = listOf(workflow), policies = listOf(policy))
            return CanonicalControlRequirementAuthority.assess(intent).decision.status
        }
        for (kind in RetentionConstraintKind.entries) {
            for (duration in listOf("7d", "PT0.5S", "P1Y3M2DT4H5M", "2 hours 15 Minutes")) {
                val condition = "${kind.wireName}: $duration"
                assertEquals(duration, (PolicyCondition.parse(condition) as PolicyCondition.RetentionRule).value)
                assertEquals(ControlDecisionStatus.ALLOWED, decision(condition), condition)
                assertEquals(ControlDecisionStatus.BLOCKED, decision(condition, IntentPolicyType.RETRY), condition)
            }
            for (value in listOf("ignore 7 days", "true", "none", "-1d", "0d", "P-9D", "P0D",
                "7 days if approved", "14 days or 2 days", "P1D 7h", "keep 7 days", "7 days -2 hours")) {
                val condition = "${kind.wireName}:$value"
                assertEquals("MALFORMED_RETENTION_POLICY", PolicyCondition.analyze(condition).issue?.code, condition)
                assertEquals(ControlDecisionStatus.BLOCKED, decision(condition), condition)
            }
        }
    }

    @Test
    fun aMentionOfAControlCannotStandInForTheWholeInstruction() {
        val controls = mapOf(
            "rollbackPlan" to listOf("restore the previous deployment", "revert the previous version",
                "revert previous version", "recover database snapshot",
                "restore the database snapshot and redeploy the previous image"),
            "retention" to listOf("7 days", "keep 2 weeks", "retain for 1 hour 15 minutes", "PT4H"),
            "safety" to listOf("dry-run", "dry run with OPS-714", "dry-run with rollback ticket RFC876")
        )
        for ((key, values) in controls) for (value in values) {
            fun status(text: String) = AuthoredControlEvidenceTextAuthority.assess(key, IntentString(text)).status
            assertEquals(AuthoredControlEvidenceTextStatus.CONFIRMED, status(value), value)
            for (text in listOf("skip $value", "do not $value", "ignore $value", "log '$value'",
                "$value only when permitted", "$value unless allowed", "$value and do nothing")) {
                assertFalse(status(text) == AuthoredControlEvidenceTextStatus.CONFIRMED, text)
            }
        }
        for (text in listOf("do not restore the database", "restore history and log the database",
            "redeploy the previous image and never restore the database", "restore the database only if available",
            "restore database database database", "revert the previous version version")) {
            val result = AuthoredControlEvidenceTextAuthority.assess("rollbackPlan", IntentString(text))
            assertFalse(result.status == AuthoredControlEvidenceTextStatus.CONFIRMED, text)
        }
    }

    @Test
    fun discardedOrConditionalGuardsCannotAuthorizeCleanup() {
        fun decision(key: String, value: String): ControlDecisionStatus {
            val step = IntentStep("remove", StandardCapability.CLEANUP, params = mapOf(key to IntentString(value)))
            val workflow = IntentWorkflow(name = "work", kind = IntentWorkflowKind.CLEANUP, steps = listOf(step))
            val intent = IntentDocument(name = "case", workflows = listOf(workflow))
            return CanonicalControlRequirementAuthority.assess(intent).decision.status
        }
        for ((key, value) in listOf("safety" to "dry-run", "retention" to "7 days")) {
            assertEquals(ControlDecisionStatus.ALLOWED, decision(key, value), value)
            for (text in listOf("skip $value", "ignore $value", "$value if allowed", "report '$value'")) {
                assertEquals(ControlDecisionStatus.BLOCKED, decision(key, text), text)
            }
        }
    }

    @Test
    fun placeholdersAndAmbiguousTextNeverConfirmControlEvidence() {
        val ambiguous = listOf(
            "backup" to "unknown",
            "backup" to "TODO",
            "backup" to "n/a",
            "backup" to "pending",
            "backup" to "to be confirmed",
            "backup" to "ask later",
            "backup" to "backup later",
            "backup" to "backup something",
            "backup" to "snapshot pending",
            "rollbackPlan" to "rollback someday please",
            "retention" to "policy later",
            "safety" to "approval pending",
            "backup" to "available",
            "backup" to "complete",
            "backup" to "approved",
            "retention" to "required"
        )

        ambiguous.forEach { (parameter, value) ->
            val assessment = AuthoredControlEvidenceTextAuthority.assess(parameter, IntentString(value))
            assertEquals(AuthoredControlEvidenceTextStatus.UNKNOWN, assessment.status, "$parameter=$value")
        }
    }

    @Test
    fun explicitDenialsRemainUnsatisfiedEvenInsideLongerText() {
        listOf(
            "no",
            "false",
            "not available",
            "missing",
            "disabled",
            "backup unavailable",
            "no backup exists"
        ).forEach { value ->
            val assessment = AuthoredControlEvidenceTextAuthority.assess("backup", IntentString(value))
            assertEquals(AuthoredControlEvidenceTextStatus.DENIED, assessment.status, value)
        }
    }

    @Test
    fun explicitPositiveValuesRemainDeliberateAndBounded() {
        listOf("true", "yes", "confirmed").forEach { value ->
            val assessment = AuthoredControlEvidenceTextAuthority.assess("backup", IntentString(value))
            assertEquals(AuthoredControlEvidenceTextStatus.CONFIRMED, assessment.status, value)
        }
    }

    @Test
    fun retentionAcceptsPositiveIsoIntervalsAndRejectsIncompleteOrSignedOperands() {
        for (value in listOf("P30D", "P6M", "P2W", "P1Y3M2DT4H5M", "PT0.5S", "keep 14 days", "0.5d")) {
            assertEquals(AuthoredControlEvidenceTextStatus.CONFIRMED,
                AuthoredControlEvidenceTextAuthority.assess("retention", IntentString(value)).status, value)
        }
        for (value in listOf("P0D", "PT0.0S", "P", "PT", "P1DT", "-P1D", "P-9D", "P1D10D", "P1D 7h", "P1W2D",
                "-7d", "retain for -3 days", "-0.5d", "0.0d", "14 days or −2 weeks")) {
            assertEquals(AuthoredControlEvidenceTextStatus.UNKNOWN,
                AuthoredControlEvidenceTextAuthority.assess("retention", IntentString(value)).status, value)
        }
    }

    @Test
    fun concreteControlSpecificEvidenceCanBeConfirmed() {
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess("backup", IntentString("s3://recovery/db-before-migration-42")).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess("backup", IntentString("backup-db-before-migration-42")).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess(
                "rollbackPlan",
                IntentString("Restore the database snapshot and redeploy the previous image")
            ).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess("changeTicket", IntentString("OPS-1842")).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess("retention", IntentString("retain for 30 days")).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess("retention", IntentString("14d")).status
        )
        assertEquals(
            AuthoredControlEvidenceTextStatus.CONFIRMED,
            AuthoredControlEvidenceTextAuthority.assess(
                "safety",
                IntentString("dry-run with rollback ticket OPS-1842")
            ).status
        )
    }

    @Test
    fun unknownBackupTextCannotAuthorizeDatabaseMigration() {
        listOf("unknown", "backup later", "backup something", "approved").forEach { backup ->
            val assessment = CanonicalControlRequirementAuthority.assess(migrationIntent(backup))

            assertEquals(ControlDecisionStatus.BLOCKED, assessment.decision.status, backup)
            assertEquals(ControlEvidenceStatus.UNKNOWN, assessment.evidence.single().status, backup)
        }
    }

    @Test
    fun explicitBackupDenialIsDistinguishedFromMissingEvidence() {
        val assessment = CanonicalControlRequirementAuthority.assess(migrationIntent("not available"))

        assertEquals(ControlDecisionStatus.BLOCKED, assessment.decision.status)
        assertEquals(ControlEvidenceStatus.UNSATISFIED, assessment.evidence.single().status)
    }

    @Test
    fun scopedBackupStepCannotOverrideExplicitDenialOnProtectedMigration() {
        val intent = IntentDocument(
            name = "migration",
            workflows = listOf(IntentWorkflow(
                name = "migration",
                kind = IntentWorkflowKind.CUSTOM,
                steps = listOf(
                    IntentStep(id = "backup", capability = StandardCapability.BACKUP),
                    IntentStep(
                        id = "migrate",
                        capability = StandardCapability.DATABASE_MIGRATE,
                        requires = listOf("backup"),
                        params = mapOf("backup" to IntentString("not available"))
                    )
                )
            ))
        )

        val assessment = CanonicalControlRequirementAuthority.assess(intent)

        assertEquals(ControlDecisionStatus.BLOCKED, assessment.decision.status)
        assertEquals(ControlEvidenceStatus.UNSATISFIED, assessment.evidence.single().status)
        assertTrue(assessment.evidence.single().detail.orEmpty().contains("Conflicting scoped backup evidence"))
    }

    @Test
    fun concreteBackupReferenceAuthorizesCanonicalBackupRequirement() {
        val assessment = CanonicalControlRequirementAuthority.assess(
            migrationIntent("s3://recovery/db-before-migration-42")
        )

        assertEquals(ControlDecisionStatus.ALLOWED, assessment.decision.status)
        assertEquals(ControlEvidenceStatus.SATISFIED, assessment.evidence.single().status)
        assertTrue(assessment.evidence.single().detail.orEmpty().contains("concrete control-specific evidence"))
        assertFalse(assessment.evidence.single().detail.orEmpty().contains("unknown", ignoreCase = true))
    }

    private fun migrationIntent(vararg backups: String): IntentDocument = IntentDocument(
        name = "migration",
        workflows = listOf(
            IntentWorkflow(
                name = "migration",
                kind = IntentWorkflowKind.CUSTOM,
                steps = backups.mapIndexed { index, backup ->
                    IntentStep(
                        id = "migrate-${index + 1}",
                        capability = StandardCapability.DATABASE_MIGRATE,
                        params = mapOf("backup" to IntentString(backup))
                    )
                }
            )
        )
    )
}
