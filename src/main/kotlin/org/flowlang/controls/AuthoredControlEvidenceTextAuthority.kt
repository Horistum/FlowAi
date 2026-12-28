// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.controls

import org.flowlang.intent.IntentBoolean
import org.flowlang.intent.IntentString
import org.flowlang.intent.IntentValue
import org.flowlang.intent.RetentionDuration

enum class AuthoredControlEvidenceTextStatus {
    CONFIRMED,
    DENIED,
    UNKNOWN
}

data class AuthoredControlEvidenceTextAssessment(
    val status: AuthoredControlEvidenceTextStatus,
    val normalizedValue: String?,
    val reason: String
)

/**
 * Classifies authored textual control evidence without treating arbitrary non-empty
 * text as proof. Positive confirmations and concrete, control-specific references
 * are accepted. Explicit denial remains unsatisfied. Placeholders, ambiguity and
 * unrelated prose remain unknown and therefore fail closed.
 */
object AuthoredControlEvidenceTextAuthority {
    fun assess(parameterName: String, value: IntentValue?): AuthoredControlEvidenceTextAssessment = when (value) {
        null -> unknown(null, "No authored value is present.")
        is IntentBoolean -> if (value.value) {
            confirmed("true", "The authored boolean explicitly confirms the control evidence.")
        } else {
            denied("false", "The authored boolean explicitly denies the control evidence.")
        }
        is IntentString -> assessText(parameterName, value.value)
        else -> unknown(null, "The authored value type is not valid textual control evidence.")
    }

    private fun assessText(parameterName: String, raw: String): AuthoredControlEvidenceTextAssessment {
        val normalized = normalize(raw)
        if (normalized.isBlank()) return unknown(normalized, "Blank text is not control evidence.")
        if (denialPatterns.any { it.containsMatchIn(normalized) }) {
            return denied(normalized, "The authored text explicitly denies or declares unavailable control evidence.")
        }
        if (unresolvedPatterns.any { it.containsMatchIn(normalized) }) {
            return unknown(normalized, "Placeholder or unresolved text cannot satisfy a control requirement.")
        }
        if (normalized in explicitConfirmations) {
            return confirmed(normalized, "The authored text is an explicit positive confirmation.")
        }

        val confirmed = when (parameterName.lowercase()) {
            "backup" -> concreteBackupReference(raw)
            "rollbackplan" -> concreteRollbackPlan(raw)
            in changeParameters -> concreteChangeReference(raw)
            "retention" -> concreteRetentionRule(raw)
            "safety" -> concreteSafetyControl(raw)
            else -> false
        }
        return if (confirmed) {
            confirmed(normalized, "The authored text contains concrete control-specific evidence.")
        } else {
            unknown(normalized, "Unrecognized text is not positive control evidence.")
        }
    }

    private fun concreteBackupReference(raw: String): Boolean {
        val value = raw.trim()
        return concreteLocator(value) ||
            backupIdentifier.matches(value) ||
            namedBackupReference.matches(value)
    }

    private fun concreteRollbackPlan(raw: String): Boolean {
        val value = normalize(raw).removeSuffix(".")
        // Never pool an action from one clause with an object from another.
        // Every clause must describe a complete recovery action.
        return value.split(planSeparator).all { clause ->
            val action = rollbackActions.firstOrNull { clause.startsWith("$it ") } ?: return@all false
            val target = clause.substring(action.length + 1).split(' ')
            val start = if (target.first() in articles) 1 else 0
            val versioned = target.getOrNull(start) in versions
            val subject = target.drop(if (versioned) start + 1 else start)
            // A version qualifies an object. Alternatively a recovery
            // artifact can qualify the resource it restores.
            when (subject.size) {
                1 -> versioned && subject.single() in rollbackObjects
                2 -> subject.first() in rollbackObjects && subject.first() !in recoveryArtifacts &&
                    subject.last() in recoveryArtifacts
                else -> false
            }
        }
    }

    private fun concreteChangeReference(raw: String): Boolean {
        val value = raw.trim()
        return changeReference.matches(value) || uriReference.matches(value)
    }

    private fun concreteRetentionRule(raw: String): Boolean {
        val value = raw.trim()
        if (RetentionDuration.isPositive(value)) return true
        val expression = normalize(value).removeSuffix(".")
        val offset = retentionIntro.matchAt(expression, 0)?.range?.last?.plus(1) ?: 0
        return RetentionDuration.isPositiveQuantity(expression.substring(offset))
    }

    private fun concreteSafetyControl(raw: String): Boolean {
        val value = raw.trim()
        return completeDryRun(value) ||
            concreteBackupReference(value) ||
            concreteRollbackPlan(value) ||
            concreteChangeReference(value) ||
            concreteRetentionRule(value)
    }

    private fun concreteLocator(value: String): Boolean =
        uriReference.matches(value) ||
            unixPathReference.matches(value) ||
            windowsPathReference.matches(value)

    private fun completeDryRun(raw: String): Boolean {
        val value = normalize(raw).removeSuffix(".")
        val control = dryRunControl.matchAt(value, 0) ?: return false
        val tail = value.substring(control.range.last + 1)
        if (tail.isEmpty()) return true
        if (!tail.startsWith(" with ")) return false
        val reference = tail.removePrefix(" with ")
        if (concreteChangeReference(reference)) return true
        val label = reference.substringBeforeLast(' ', "")
        val kind = label.substringAfterLast(' ')
        val action = label.substringBeforeLast(' ', "")
        return kind in changeParameters && (action.isEmpty() || action in rollbackActions) &&
            concreteChangeReference(reference.substringAfterLast(' '))
    }

    private fun normalize(value: String): String = value.trim().lowercase().replace(Regex("\\s+"), " ")

    private fun confirmed(value: String?, reason: String) = AuthoredControlEvidenceTextAssessment(
        AuthoredControlEvidenceTextStatus.CONFIRMED,
        value,
        reason
    )

    private fun denied(value: String?, reason: String) = AuthoredControlEvidenceTextAssessment(
        AuthoredControlEvidenceTextStatus.DENIED,
        value,
        reason
    )

    private fun unknown(value: String?, reason: String) = AuthoredControlEvidenceTextAssessment(
        AuthoredControlEvidenceTextStatus.UNKNOWN,
        value,
        reason
    )

    private val explicitConfirmations = setOf("true", "yes", "confirmed")

    private val denialPatterns = listOf(
        Regex("(^|[^a-z0-9])(false|no|none|denied|disabled|unavailable|missing|absent)([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])not[ _-]+(available|confirmed|provided|present|created|complete|completed|approved)([^a-z0-9]|$)")
    )

    private val unresolvedPatterns = listOf(
        Regex("(^|[^a-z0-9])(unknown|unspecified|todo|tbd|pending|later|planned|unset|someday|eventually|maybe|placeholder)([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])n[ /_-]*a([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])not[ _-]+applicable([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])ask[ _-]+later([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])to[ _-]+be[ _-]+(defined|confirmed|provided|decided)([^a-z0-9]|$)"),
        Regex("(^|[^a-z0-9])(will|shall)[ _-]+be[ _-]+(defined|confirmed|provided|decided)([^a-z0-9]|$)")
    )

    private val uriReference = Regex("(?i)[A-Za-z][A-Za-z0-9+.-]*://\\S+")
    private val unixPathReference = Regex("(?:/|\\./|\\.\\./)[A-Za-z0-9._/-]+")
    private val windowsPathReference = Regex("(?i)[A-Z]:\\\\[A-Za-z0-9._\\\\ -]+")
    private val backupIdentifier = Regex("(?i)(backup|snapshot|archive)[-_:/][A-Za-z0-9][A-Za-z0-9._:/-]*")
    private val namedBackupReference = Regex(
        "(?i)(backup|snapshot|archive)\\s+[A-Za-z0-9._/-]*[0-9:/][A-Za-z0-9._:/-]*"
    )
    private val changeReference = Regex("(?i)([A-Z][A-Z0-9]{1,9}-[0-9]+|CHG[0-9]+|RFC[0-9]+)")
    private val retentionIntro = Regex("""(?:keep|retain) (?:for )?""")
    private val planSeparator = Regex(""" *(?:[,;]|\band\b) *""")
    private val articles = setOf("the", "a", "an")
    private val versions = setOf("previous", "prior", "original")
    private val changeParameters = setOf("changeticket", "changerequest", "ticket", "changeid")
    private val dryRunControl = Regex("(?i)\\bdry[ -]?run\\b")
    private val rollbackActions = setOf("restore", "rollback", "roll back", "revert", "redeploy", "fail over", "failover", "recover")
    private val recoveryArtifacts = setOf("snapshot", "backup")
    private val rollbackObjects = recoveryArtifacts + setOf(
        "image", "version", "deployment", "database", "release",
        "configuration", "manifest", "commit", "artifact", "service"
    )
}
