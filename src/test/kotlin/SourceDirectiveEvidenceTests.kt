// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertSame
import kotlin.test.assertTrue
import org.flowlang.ai.normalization.AiIntentRequest
import org.flowlang.intent.IntentSourceMentionRole
import org.flowlang.intent.IntentSourceDirectiveAuthority as Authority
import org.flowlang.intent.IntentSourceDirectiveConcept as Concept
import org.flowlang.intent.IntentSourceDirectiveStatus as Status

class SourceDirectiveEvidenceTests {
    @Test
    fun repeatedDirectivesKeepTheirRawOffsetsAndRecoveryOperandsStaySeparate() {
        // A surrogate pair and a character that expands on lowercasing precede the first directive.
        val text = "  📦 İD 'backup'. Back  UP records; don't create a Snapshot. Recover from the backup."
        val request = AiIntentRequest(text)
        val snapshot = request.sourceDirectives()
        assertSame(snapshot, request.sourceDirectives())
        assertEquals(1, snapshot.formatVersion)
        val backup = snapshot[Concept.BACKUP]
        assertSame(backup, snapshot[Concept.BACKUP])
        assertEquals(Status.CONFLICTING, backup.status)
        assertEquals(listOf("Back  UP", "Snapshot"), backup.mentions.map {
            text.substring(it.startOffset, it.endOffsetExclusive)
        })
        assertTrue(backup.mentions.all { it.role == IntentSourceMentionRole.DIRECTIVE })
        val relation = snapshot[Concept.RESTORE].mentions.single { it.role == IntentSourceMentionRole.RECOVERY_FROM_SOURCE }
        assertEquals("Recover from the backup", text.substring(relation.startOffset, relation.endOffsetExclusive))
        assertEquals(Authority.evidence(text).affirmedClauses, snapshot.evidence.affirmedClauses)
        for (concept in Concept.entries) assertEquals(Authority.analyze(text, concept), snapshot[concept])

        // Java callers can try to mutate Kotlin read-only views. The retained veto must survive.
        assertFailsWith<UnsupportedOperationException> { (backup.mentions as MutableList<*>).clear() }
        assertFailsWith<UnsupportedOperationException> { (snapshot.evidence.affirmedClauses.first() as MutableList<*>).clear() }
        assertFailsWith<UnsupportedOperationException> { (snapshot.evidence.negatedPositions as MutableSet<*>).clear() }
        assertTrue(snapshot[Concept.BACKUP].hasNegatedMention)
    }

    @Test
    fun sourceAndDomainRelationsDoNotNeedSentenceAliases() {
        for (article in listOf("", "the ", "a ")) {
            for (origin in listOf("backup", "snapshot")) {
                val request = "Recover using $article$origin"
                assertEquals(Status.REQUESTED, Authority.analyze(request, Concept.RESTORE).status)
                assertEquals(Status.ABSENT, Authority.analyze(request, Concept.BACKUP).status)
                assertEquals(Status.REQUESTED, Authority.analyze("Backup west. $request", Concept.BACKUP).status)
                assertEquals(Status.DENIED, Authority.analyze("Never $request", Concept.RESTORE).status)
            }
            val candidates = listOf("migrate database", "migrate db")
            assertEquals(listOf(candidates[0]), Authority.affirmedPhrases("Migrate ${article}database", candidates))
        }
        assertEquals(Status.ABSENT, Authority.analyze("Recover from timeout. Backup", Concept.RESTORE).status)
        assertEquals(Status.ABSENT, Authority.analyze("Recover using 'snapshot'", Concept.RESTORE).status)
        val text = "Don't act; 'Version x' Version Q5"
        val evidence = Authority.evidence(text)
        assertEquals(setOf(0, text.lastIndexOf("Version"), text.indexOf("Q5")), evidence.affirmedPositions)
        assertEquals(setOf(text.indexOf("'Version")), evidence.affirmedDataPositions)
        assertEquals(setOf(text.indexOf("act")), evidence.negatedPositions)
    }

    @Test
    fun dataCannotRequestOrDenyAnActionOrJoinItsParts() {
        val samples = listOf(
            "“but backup is missing.”", "«backup»", "„backup“", "'backup'", "`backup`",
            "label=backup", "label=\"ask; backup\"", "/var/backup", "backup.internal",
            "https://backup.example.net/?action=backup", "x@backup", "žbackup", "backup-name",
            "\"note \\\"backup\\\" quoted\"", "‘backup’", "\"backup"
        )
        for (sample in samples) {
            assertEquals(Status.ABSENT, Authority.analyze("Log $sample.", Concept.BACKUP).status, sample)
            assertFalse(Authority.containsAffirmedPhrase("Roll $sample back", "roll back"), sample)
        }
        assertEquals(Status.DENIED, Authority.analyze("Skip \"ok. but\" backup", Concept.BACKUP).status)
        assertEquals(Status.REQUESTED, Authority.analyze("Log 'skip'. Backup", Concept.BACKUP).status)
    }

    @Test
    fun possessiveApostrophesPreserveDirectivesAndSubsequentQuotedData() {
        for (owner in listOf("customers'", "USERS'", "customers’")) {
            val prefix = "Migrate the $owner records. "
            val denied = prefix + "Do not create a backup."
            assertEquals(Status.DENIED, Authority.analyze(denied, Concept.BACKUP).status, denied)
            assertTrue(denied.indexOf("backup") in Authority.evidence(denied).negatedPositions)
            assertEquals(Status.REQUESTED, Authority.analyze(prefix + "Backup orders.", Concept.BACKUP).status)
            for (note in listOf("'Backup orders.'", "'Backup orders.", "'Do not create a backup.'")) {
                val text = prefix + "Log " + note
                assertEquals(Status.ABSENT, Authority.analyze(text, Concept.BACKUP).status, text)
            }
        }
    }

    @Test
    fun polarityIsComposedFromAnAdjacentPredicateAcrossConcepts() {
        for ((subject, concept) in mapOf(
            "approval" to Concept.APPROVAL, "backup" to Concept.BACKUP, "repository" to Concept.REPOSITORY
        )) {
            for (copula in listOf("was", "remains", "is", "remained")) {
                for (state in listOf("missing", "omitted", "not available", "not required")) {
                    val text = "The $subject $copula currently $state."
                    assertEquals(Status.DENIED, Authority.analyze(text, concept).status, text)
                }
            }
            assertEquals(Status.DENIED, Authority.analyze("$subject isn't required", concept).status)
            assertEquals(Status.DENIED, Authority.analyze("$subject is not currently required", concept).status)
            assertEquals(Status.DENIED, Authority.analyze("$subject is not presently available", concept).status)
            assertEquals(Status.REQUESTED, Authority.analyze("Not only $subject", concept).status)
            assertEquals(Status.CONFLICTING, Authority.analyze("Don’t use $subject. Require $subject", concept).status)
        }
    }

    @Test
    fun deniedAndQuotedTokensKeepTheirSlots() {
        assertEquals(
            listOf(listOf("skip", null), listOf("every", null, "day"), listOf("ship", "image-034")),
            Authority.evidence("skip deploy, every 'test' day. Ship image-034").affirmedClauses
        )
    }
}
