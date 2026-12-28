// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import org.flowlang.ai.normalization.AiIntentContext
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.ClarificationSeverity
import org.flowlang.intent.IntentSchedule
import org.flowlang.intent.IntentScheduleKind
import org.flowlang.intent.IntentString
import org.flowlang.intent.StandardCapability

class ScenarioEvidenceTests {
    private fun ScenarioPack.read(text: String, environment: String? = null): ScenarioNormalizationResult {
        val request = AiIntentRequest(text, AiIntentContext(defaultEnvironment = environment))
        return normalize(request, match(text, request.context))
    }

    private fun ScenarioNormalizationResult.requires(id: String) =
        openQuestions.any { it.id == id && it.severity == ClarificationSeverity.REQUIRED }

    @Test
    fun aChannelComesFromContextAndCannotDisappearInAWorkflowFlag() {
        val channel = "Ops_Město.397"
        fun read(timing: String): ScenarioNormalizationResult {
            val request = AiIntentRequest("Deploy app web. Notify operators$timing.",
                AiIntentContext(notificationChannel = channel))
            return DeploymentScenarioPack.normalize(request, DeploymentScenarioPack.match(request))
        }
        val normal = read("")
        assertEquals(IntentString(channel), normal.intent.systems.single { it.type == "notify" }.config["channel"])
        assertFalse(normal.intent.failure.notify)
        val failed = read(" on failure")
        assertTrue(failed.requires("failure-notification-channel"))
        assertTrue(failed.intent.systems.none { it.type == "notify" })
    }

    @Test
    fun separateOccurrencesOwnSeparatePaths() {
        val base = "Deploy app web. "
        for (qualifier in listOf("on failure", "upon error")) {
            val draft = DeploymentScenarioPack.read(base + "Notify operators $qualifier.")
            assertTrue(draft.intent.failure.notify)
            assertTrue(draft.intent.workflows.single().steps.none { it.capability == StandardCapability.NOTIFY })
            val data = DeploymentScenarioPack.read(base + "Notify operators about '$qualifier'.")
            assertFalse(data.intent.failure.notify)
            assertTrue(data.intent.workflows.single().steps.any { it.capability == StandardCapability.NOTIFY })
        }
        val unclear = DeploymentScenarioPack.read(base + "Notify and rollback on failure.")
        assertTrue(unclear.requires("notification-path"))
    }

    @Test
    fun deploymentQuestionsFollowRolesInOneAffirmedClause() {
        fun deploy(detail: String) = DeploymentScenarioPack.read("Deploy app accounts $detail.")
        for (detail in listOf("with health verification", "and check health", "and verify the service health")) {
            assertTrue(deploy(detail).requires("missing-deployment-environment"), detail)
        }
        for (detail in listOf("without health verification", "with 'health verification'", "check. Health",
            "and check 'this' health", "with health-verification-results")) {
            assertFalse(deploy(detail).requires("missing-deployment-environment"), detail)
        }
        for (qualifier in listOf("after approval", "following human approval", "once approved")) {
            assertTrue(deploy(qualifier).requires("missing-approval-owner"), qualifier)
            assertFalse(deploy("$qualifier by ops").requires("missing-approval-owner"), qualifier)
            assertTrue(deploy("$qualifier 'approval by ops'").requires("missing-approval-owner"), qualifier)
        }
        assertFalse(deploy("with manual approval").requires("missing-approval-owner"))
        assertEquals("test", deploy("to the testing environment").entities["environment"])
        assertNull(deploy("and test").entities["environment"])
    }

    @Test
    fun controllerHintsAreBoundedAndNeverSupplyNotificationConfiguration() {
        fun result(detail: String) = DeploymentScenarioPack.read("Deploy app web. Notify operators. $detail")
        for (detail in listOf("argocd-stage teams-bot", "label=argocd 'slack'", "without argo cd or teams")) {
            val systems = result(detail).intent.systems
            assertFalse(systems.any { it.type == "argocd" }, detail)
            assertNull(systems.single { it.type == "notify" }.config["channel"], detail)
        }
        for (controller in listOf("argo CD", "ArgoCD")) {
            val systems = result("Use $controller and Teams").intent.systems
            assertTrue(systems.any { it.type == "argocd" })
            assertNull(systems.single { it.type == "notify" }.config["channel"])
        }
        assertEquals("build-test", ScenarioPackRegistry.bestMatch("Build without deployment", AiIntentContext()).packId)
    }

    @Test
    fun portableStepsDoNotChooseADeploymentPlatformOrTestTool() {
        fun deploy(text: String) = DeploymentScenarioPack.read("Deploy app telemetry. $text")
        for (detail in listOf("", "Note 'using helm'.", "Without Argo CD.", "Set label=kubernetes.")) {
            val draft = deploy(detail)
            assertTrue(draft.intent.systems.all { it.type in setOf("git", "standard") }, detail)
            val steps = draft.intent.workflows.single().steps
            assertEquals(mapOf("subject" to IntentString("telemetry")), steps.single { it.id == "deploy" }.params)
            assertEquals(mapOf("resource" to IntentString("telemetry")), steps.single { it.id == "verify" }.params)
            assertTrue(steps.all { it.uses == null })
            assertFalse(draft.assumptions.any { it.field.startsWith("steps.test.") })
        }
        for (controller in listOf("helm", "argocd", "kubernetes")) {
            val proposal = deploy("Use $controller.")
            assertTrue(proposal.requires("unresolved-deployment-binding"))
            assertTrue(proposal.intent.systems.single { it.type == controller }.config.isEmpty())
            val step = proposal.intent.workflows.single().steps.single { it.id == "deploy" }
            assertNull(step.uses)
            assertTrue(step.params.keys.none { it in setOf("engine", "system") })
        }
        for (choice in listOf("using a-new-engine", "via helm or Argo CD", "use Argo CD and helm")) {
            val draft = deploy(choice)
            assertTrue(draft.requires("unresolved-deployment-binding"), choice)
            assertTrue(draft.intent.systems.none { it.name == "controller" }, choice)
        }
        for (engine in listOf("lunar-v2", "windmill", "zeppelin")) {
            val draft = deploy("Use $engine.")
            assertEquals(engine, draft.entities["implementation"])
            assertTrue(draft.intent.policies.any { it.condition == "requiresClarification" })
            assertTrue(draft.intent.systems.none { it.name == "controller" })
        }
        assertNull(deploy("Notify operators using Helm.").entities["implementation"])
        assertNull(deploy("Use helm or a-new-engine.").entities["implementation"])
        val destination = DeploymentScenarioPack.read("Deploy app telemetry to Kubernetes.")
        val step = destination.intent.workflows.single().steps.single { it.id == "deploy" }
        assertEquals(IntentString("kubernetes"), step.params["target"])
        assertNull(step.uses)
        assertEquals("custom", ScenarioPackRegistry.bestMatch("Inspect argocd", AiIntentContext()).packId)
    }

    @Test
    fun rollbackTargetComposesRelationAndArtifactWithoutJoiningOpaqueSpans() {
        for (relation in listOf("last", "previous")) {
            for (artifact in listOf("release", "version")) {
                val result = RollbackScenarioPack.read("Roll back the $relation $artifact")
                assertEquals("$relation-$artifact", result.entities["target"])
            }
        }
        for (decoy in listOf("not the last release", "'last release'", "last label=x release", "last. Release")) {
            assertEquals("rc42", RollbackScenarioPack.read("Rollback version rc42. $decoy").entities["target"], decoy)
        }
    }

    @Test
    fun aSourceDenialCannotLeaveCheckoutOrDanglingEdgesInTheDraft() {
        for ((pack, action) in listOf(BuildTestScenarioPack to "Build and test", DeploymentScenarioPack to "Deploy application edge")) {
            val ordinary = pack.read(action)
            assertTrue(ordinary.intent.workflows.single().steps.any { it.capability == StandardCapability.CHECKOUT })
            for (modifier in listOf("without checkout", "without a repository", "without Git")) {
                val result = pack.read("$action $modifier.")
                val steps = result.intent.workflows.single().steps
                assertTrue(steps.isNotEmpty())
                assertFalse(steps.any { it.capability == StandardCapability.CHECKOUT }, modifier)
                assertTrue(steps.flatMap { it.requires }.all { ref -> steps.any { it.id == ref } }, modifier)
                assertFalse(result.intent.systems.any { it.name == "source" }, modifier)
            }
        }
    }

    @Test
    fun aSingleOperationTemplateCannotChooseBetweenSeveralSourceOccurrences() {
        for (tasks in listOf("Delete pods and cordon workers", "Cordon workers then delete pods",
            "Restart pods. Restart pods", "Drain a node, then restart pods")) {
            val result = KubernetesMaintenanceScenarioPack.read("Run Kubernetes maintenance in namespace jobs. $tasks.")
            assertTrue(result.requires("multiple-maintenance-operations"), tasks)
            assertNull(result.entities["operation"])
            assertTrue(result.intent.policies.any { it.condition == "requiresClarification" })
            assertTrue(result.intent.policies.any { it.condition == "requiresDryRun" })
            assertFalse(result.risks.single().mitigated)
        }
    }

    @Test
    fun restrictingARecurringScheduleCannotYieldTheUnrestrictedTrigger() {
        for (detail in listOf("Every 1 hour except Sundays", "Every day only during business hours",
            "Monthly unless suspended", "Every 2h, except on holidays", "Daily at noon")) {
            val result = BackupRestoreScenarioPack.read("Backup samples. $detail.")
            assertTrue(result.intent.triggers.isEmpty(), detail)
            assertTrue(result.requires("unresolved-schedule"), detail)
        }
        val ordinary = BackupRestoreScenarioPack.read("Backup samples. Note 'except'. Every 2h.")
        assertEquals(IntentSchedule(IntentScheduleKind.INTERVAL, "PT2H"), ordinary.intent.triggers.single().schedule)
    }

    @Test
    fun cadenceRequiresAnAffirmedUnitOrAdverbAndDoesNotGuessCron() {
        fun schedule(detail: String) = BackupRestoreScenarioPack.read("Backup orders. $detail").intent.triggers.singleOrNull()?.schedule
        for ((period, cadence) in mapOf("night" to "nightly", "day" to "daily", "week" to "weekly", "month" to "monthly")) {
            for (detail in listOf(cadence, "each $period", "every $period")) {
                assertEquals(IntentSchedule(IntentScheduleKind.CALENDAR, cadence), schedule(detail))
            }
        }
        for ((duration, interval) in mapOf("2 weeks" to "P14D", "2h" to "PT2H", "15 min" to "PT15M", "3d" to "P3D")) {
            assertEquals(IntentSchedule(IntentScheduleKind.INTERVAL, interval), schedule("every $duration"))
        }
        for (detail in listOf("not weekly", "'every week'", "every 0 days", "every -5d", "every 3 daybooks",
            "every 9999999999999d", "every 'one' week", "every 5. Days", "without cron '1 1 * * *'")) {
            assertNull(schedule(detail), detail)
        }
        assertEquals(IntentSchedule(IntentScheduleKind.CRON, "3 4 * * *"),
            schedule("'cron 1 2 * * *'. Cron \"3 4 * * *\""))
    }

    @Test
    fun retentionCannotRequestBackupOrDisplaceTheActionItConstrains() {
        val context = AiIntentContext()
        assertEquals("custom", ScenarioPackRegistry.bestMatch("Retention of 3 days", context).packId)
        assertEquals("backup-restore", ScenarioPackRegistry.bestMatch("Backup orders with retention of 3 days", context).packId)
        for (operation in listOf("Prune", "Cleanup")) {
            val result = ScenarioPackRegistry.normalize(AiIntentRequest("$operation images with retention"))
            assertEquals("cleanup", result.report.classification.type)
            assertTrue(result.report.openQuestions.any {
                it.id == "missing-cleanup-retention" && it.severity == ClarificationSeverity.REQUIRED
            })
        }
    }

    @Test
    fun cleanupRequiresAnUnambiguousPositiveBoundAndSeparateResource() {
        fun clean(detail: String) = CleanupScenarioPack.read("Prune old images $detail.")
        for (detail in listOf("with retention", "only if approved", "older than -1 day", "older than − 2h",
            "age 0 hours", "retain 2", "retention 3 daybooks", "retention 4h or 7h",
            "retention 2d. Keep 1d", "retain '3 days'", "without retention 7 days", "retention. 6 days")) {
            val result = clean(detail)
            assertTrue(result.requires("missing-cleanup-retention"), detail)
            assertNull(result.entities["retention"], detail)
            assertFalse(result.risks.single().mitigated, detail)
        }
        for (role in listOf("older than", "older-than", "age", "retain for", "with retention of", "keep")) {
            for ((duration, expected) in mapOf("6 hours" to "6h", "5d" to "5d")) {
                val result = clean("$role $duration")
                assertEquals(expected, result.entities["retention"], role)
                assertEquals("images", result.entities["resource"], role)
                assertFalse(result.requires("missing-cleanup-retention"), role)
            }
        }
        assertTrue(CleanupScenarioPack.read("Prune everything older than 14 days").requires("missing-cleanup-resource"))
        assertEquals("14 days", BackupRestoreScenarioPack.read("Back up orders, keep backups for 14 days").entities["retention"])
        assertNull(BackupRestoreScenarioPack.read("Backup orders. Keep logs. Every 3 days").entities["retention"])
    }

    @Test
    fun deniedMaintenanceOperationsAndDryRunsDoNotCountAsMitigations() {
        fun maintain(detail: String) = KubernetesMaintenanceScenarioPack.read(
            "Run Kubernetes maintenance in namespace drain-test. Skip drain. Restart pods. $detail")
        for (detail in listOf("without dry-run", "skip dry run", "dry run is disabled", "'dry run'", "dry mode=x run", "dry-run=false")) {
            val result = maintain(detail)
            val maintenance = result.intent.workflows.single().steps.single { it.capability == StandardCapability.CLUSTER_MAINTENANCE }
            assertEquals("restart", result.entities["operation"])
            assertEquals(IntentString("false"), maintenance.params["dryRun"], detail)
            assertFalse(result.risks.single().mitigated, detail)
        }
        for (detail in listOf("dry-run", "dry run")) assertTrue(maintain(detail).risks.single().mitigated)
    }

    @Test
    fun technicalOperandsPreserveTheCaseOfTheAffirmedOccurrence() {
        val result = CertificateRenewalScenarioPack.read(
            "Renew certificate vault-proxy. 'namespace edge'. Namespace EDGE. Without provider. Service ApiGateway.")
        assertTrue(result.openQuestions.any { it.id == "certificate-provider" })
        assertEquals("EDGE", result.entities["namespace"])
        assertEquals("ApiGateway", result.entities["service"])
        val migration = DatabaseMigrationScenarioPack.read("Migrate orders database. 'version rc9'. To version RC9.")
        val step = migration.intent.workflows.single().steps.single { it.capability == StandardCapability.DATABASE_MIGRATE }
        assertEquals(IntentString("RC9"), step.params["version"])
    }

    @Test
    fun productionOperandsSurviveQuotingAssignmentsAndContextDefaults() {
        for (target in listOf("production", "\"production\"", "environment=prod", "ENV='production'", "environment = prod")) {
            val request = "Deploy application API to $target without approval."
            val deployment = DeploymentScenarioPack.read(request)
            assertEquals("prod", deployment.entities["environment"], target)
            assertTrue(deployment.risks.any { it.id == "prod-deploy-without-approval" && !it.mitigated }, target)
            val conflict = DeploymentScenarioPack.read(request, "dev")
            assertEquals("prod", conflict.entities["environment"], target)
            assertTrue(conflict.requires("conflicting-deployment-environment"), target)
            assertNull(conflict.intent.inputs.single { it.name == "environment" }.default)
            val maintenance = KubernetesMaintenanceScenarioPack.read("Drain namespace jobs in $target.", "dev")
            assertTrue(maintenance.requires("missing-maintenance-window"), target)
            assertTrue(maintenance.requires("conflicting-maintenance-environment"), target)
        }
        val uncertain = DeploymentScenarioPack.read("Deploy app web without tests to production.", "dev")
        assertTrue(uncertain.requires("unclassified-deployment-environment") ||
            uncertain.requires("conflicting-deployment-environment"))
        assertNull(uncertain.intent.inputs.single { it.name == "environment" }.default)
        val data = DeploymentScenarioPack.read("Deploy app web. Note 'to production' and label=prod.")
        assertNull(data.entities["environment"])
        assertTrue(data.risks.isEmpty())
    }

    @Test
    fun cleanupCannotDiscardAConditionOrBorrowAnotherObjectsRetention() {
        for (detail in listOf("older than 7 days only if approved", "older than 7 days unless pinned",
            "older than 7 days. Only when approved", "older than 7 days except archived",
            "older than 7 days 'only if approved'", "and retain backups for 7 days", ". Retain backups for 7 days")) {
            val result = CleanupScenarioPack.read("Cleanup logs $detail.")
            assertTrue(result.requires("missing-cleanup-retention"), detail)
            assertNull(result.entities["retention"], detail)
            assertFalse(result.risks.single().mitigated, detail)
        }
    }

    @Test
    fun dryRunAssignmentsMustAgreeAndBelongToAnAffirmedControl() {
        fun maintain(control: String) = KubernetesMaintenanceScenarioPack.read("Drain nodes in namespace jobs. $control")
        for (control in listOf("dry-run=true", "dryRun='TRUE'", "dry-run = true")) {
            assertTrue(maintain(control).risks.single().mitigated, control)
        }
        for (control in listOf("dry-run=true, dry-run=false", "dry-run=unknown", "dry-run=false. Dry run",
            "without dry-run=true", "dry-run=true. Skip dry-run")) {
            val result = maintain(control)
            assertTrue(result.requires("unresolved-dry-run"), control)
            assertFalse(result.risks.single().mitigated, control)
        }
        for (data in listOf("'dry-run=true'", "dry-run-report", "dry-run=false")) {
            assertFalse(maintain(data).risks.single().mitigated, data)
        }
    }

    @Test
    fun malformedOrConflictingSchedulesCannotBeShortenedToOneTrigger() {
        for (detail in listOf("Cron \"0 0 12 * * ?\"", "Cron 0 0 12 * * *", "Cron '2 3 * * *\"",
            "Cron 2 3 * * *'", "Cron */0 3 * * *", "Cron 70 3 * * *", "Cron 2 3 * * *. Daily",
            "Cron 2 3 * * *. Cron 5 6 * * *", "Weekly. Every 2 days")) {
            val result = BackupRestoreScenarioPack.read("Backup orders. $detail")
            assertTrue(result.requires("unresolved-schedule"), detail)
            assertTrue(result.intent.triggers.isEmpty(), detail)
        }
        val cron = BackupRestoreScenarioPack.read("Backup orders. Cron '*/5 1-3 * * 1,4'.")
        assertEquals(IntentSchedule(IntentScheduleKind.CRON, "*/5 1-3 * * 1,4"), cron.intent.triggers.single().schedule)
    }

    @Test
    fun recoverySourcesDoNotRequestAnotherBackup() {
        for (source in listOf("Recover from a backup", "Restore from snapshot")) {
            val result = BackupRestoreScenarioPack.read("$source of orders.")
            val steps = result.intent.workflows.single().steps
            assertTrue(steps.any { it.capability == StandardCapability.RESTORE }, source)
            assertFalse(steps.any { it.capability == StandardCapability.BACKUP }, source)
            val denied = BackupRestoreScenarioPack.read("Do not $source of orders.")
            assertTrue(denied.requires("missing-backup-operation"))
            assertTrue(denied.intent.workflows.single().steps.isEmpty())
        }
    }
}
