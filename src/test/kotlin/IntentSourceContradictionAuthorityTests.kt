// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotSame
import kotlin.test.assertSame
import kotlin.test.assertTrue
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.ai.normalization.ClarificationSeverity
import org.flowlang.intent.IntentCapabilityValidator
import org.flowlang.intent.IntentDocument
import org.flowlang.intent.IntentFailurePolicy
import org.flowlang.intent.IntentSourceContradictionAuthority
import org.flowlang.intent.IntentSourceDirectiveConcept
import org.flowlang.intent.IntentStep
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentWorkflow
import org.flowlang.intent.IntentWorkflowKind
import org.flowlang.intent.StandardCapability
import org.flowlang.modules.ModuleRegistry
import org.flowlang.scenarios.ScenarioPackRegistry

class IntentSourceContradictionAuthorityTests {
    private val modules = ModuleRegistry.fromDirectory(File("modules"))

    @Test
    fun generatedFailureActionsAlsoRespectExplicitDenials() {
        val source = IntentDocument(name = "work", description = "Never notify. Do not rollback.")
        assertTrue(IntentSourceContradictionAuthority.validationIssues(source).isEmpty())
        val changed = source.copy(failure = IntentFailurePolicy(notify = true, rollback = true))
        assertEquals(2, IntentSourceContradictionAuthority.validationIssues(changed).size)
    }

    @Test
    fun completeNegativeClausesVetoEveryCanonicalCapabilityAndIgnoreOperandData() {
        for (capability in StandardCapability.entries) {
            val step = IntentStep("op", capability)
            val workflow = IntentWorkflow(name = "work", kind = IntentWorkflowKind.CUSTOM, steps = listOf(step))
            fun issues(source: String) = IntentSourceContradictionAuthority.validationIssues(
                IntentDocument(name = "case", description = source, workflows = listOf(workflow)))
            val label = capability.name.lowercase().replace('_', ' ')
            assertEquals(1, issues("Never $label.").size, label)
            assertEquals(1, issues("First prepare. Do not ${capability.name}.").size, label)
            assertTrue(issues("Keep 'Never $label.' as the title.").isEmpty(), label)
            assertTrue(issues("Verify resource=${capability.name}.").isEmpty(), label)
        }
    }

    @Test
    fun normalizedEvidenceIsSharedButChangedSourcesNeverInheritIt() {
        val request = AiIntentRequest("Migrate database orders to version 2 and create a backup first.")
        val original = ScenarioPackRegistry.normalize(request).normalizedIntent
        val directives = request.sourceDirectives()
        assertSame(directives, original.sourceDirectives())
        assertTrue(directives[IntentSourceDirectiveConcept.BACKUP].requested)

        val edited = request.copy(userText = "Migrate database orders to version 2 without a backup.")
        val different = edited.sourceDirectives(directives)
        assertNotSame(directives, different)
        assertTrue(different[IntentSourceDirectiveConcept.BACKUP].denied)
        val stale = original.copy(description = edited.userText)
        assertNotSame(directives, stale.sourceDirectives(directives))
        repeat(2) {
            assertEquals(listOf("CONTRADICTORY_BACKUP_EVIDENCE"),
                IntentSourceContradictionAuthority.validationIssues(stale).map { it.code })
            assertTrue(IntentSourceContradictionAuthority.validationIssues(original).isEmpty())
        }
        val replay = stale.copy(description = request.userText)
        assertNotSame(different, replay.sourceDirectives(different))
        assertTrue(IntentSourceContradictionAuthority.validationIssues(replay).isEmpty())
    }

    @Test
    fun anUnresolvedRecoveryDirectiveRequiresClarification() {
        val response = ScenarioPackRegistry.normalize(AiIntentRequest(
            "Backup records. Never restore records. Restore records."
        ))
        assertTrue(response.report.openQuestions.any { it.field == "source.restore" && it.severity == ClarificationSeverity.REQUIRED })
        assertTrue(response.normalizedIntent.workflows.flatMap { it.steps }.none { it.capability == StandardCapability.RESTORE })
    }

    @Test
    fun sourceDenialsCoverConcreteEvidenceAsWellAsStatusLabels() {
        fun contradicts(description: String, evidence: String): Boolean {
            val step = IntentStep("migrate", StandardCapability.DATABASE_MIGRATE,
                params = mapOf("backup" to IntentString(evidence)))
            val workflow = IntentWorkflow(name = "work", kind = IntentWorkflowKind.CUSTOM, steps = listOf(step))
            val intent = IntentDocument(name = "case", description = description, workflows = listOf(workflow))
            return IntentSourceContradictionAuthority.validationIssues(intent)
                .any { it.code == "CONTRADICTORY_BACKUP_EVIDENCE" }
        }
        for (reference in listOf("snapshot-908", "store://sample/71", "/snapshots/run", "confirmed", "required", "created")) {
            assertTrue(contradicts("Migrate without backup.", reference), reference)
            assertFalse(contradicts("Migrate with backup.", reference), reference)
        }
        for (negative in listOf("false", "unavailable", "not created", "unknown")) {
            assertFalse(contradicts("Migrate without backup.", negative), negative)
        }
    }

    @Test
    fun noBackupLanguageIsPreservedWithoutSynthesizingPositiveEvidence() {
        val normalized = ScenarioPackRegistry.normalize(
            AiIntentRequest("Migrate database orders to version 2, we have no backup.")
        ).normalizedIntent
        val steps = normalized.workflows.flatMap { it.steps }

        assertTrue(steps.none { it.capability == StandardCapability.BACKUP })
        assertTrue(steps.filter { it.capability == StandardCapability.DATABASE_MIGRATE }
            .all { "backup" !in it.params })

        val validation = IntentCapabilityValidator(modules).validate(normalized)
        assertFalse(validation.valid)
        assertFalse(validation.issues.any { it.code == "CONTRADICTORY_BACKUP_EVIDENCE" })
    }

    @Test
    fun unavailableBackupLanguageIsAlsoRetainedAsNegativeEvidence() {
        val normalized = ScenarioPackRegistry.normalize(
            AiIntentRequest("Migrate database orders to version 2; backup is unavailable.")
        ).normalizedIntent
        val steps = normalized.workflows.flatMap { it.steps }

        assertTrue(steps.none { it.capability == StandardCapability.BACKUP })
        val validation = IntentCapabilityValidator(modules).validate(normalized)
        assertFalse(validation.valid)
        assertFalse(validation.issues.any { it.code == "CONTRADICTORY_BACKUP_EVIDENCE" })
    }

    @Test
    fun explicitBackupRequestRemainsValidEvidence() {
        val normalized = ScenarioPackRegistry.normalize(
            AiIntentRequest("Migrate database orders to version 2 and create a backup first.")
        ).normalizedIntent

        assertTrue(normalized.workflows.flatMap { it.steps }
            .any { it.capability == StandardCapability.BACKUP })
        val validation = IntentCapabilityValidator(modules).validate(normalized)
        assertFalse(validation.issues.any { it.code == "CONTRADICTORY_BACKUP_EVIDENCE" })
    }
}
