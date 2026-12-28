// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.scenarios

import org.flowlang.ai.normalization.*
import org.flowlang.intent.*
import org.flowlang.safety.EnvironmentParameterEvidence
import org.flowlang.safety.EnvironmentSafetyPolicy
import org.flowlang.safety.EnvironmentSensitivity
import org.flowlang.safety.EnvironmentValueKind
import org.flowlang.standard.FlowStandardVersions


abstract class BaseScenarioPack : ScenarioPack {
    override fun match(text: String, context: AiIntentContext): ScenarioPackMatch {
        val hits = IntentSourceDirectiveAuthority.affirmedPhrases(text, definition.triggers)
        val specificity = hits.sumOf { IntentSourceDirectiveAuthority.phraseTokenCount(it) }
        val score = if (hits.isEmpty()) {
            0.0
        } else {
            (0.38 + hits.size * 0.10 + specificity * 0.04).coerceAtMost(0.95)
        }
        return ScenarioPackMatch(definition.id, score, hits)
    }

    /** All role lookups keep clause boundaries and holes for negation or embedded data. */
    protected class Evidence(val text: String) {
        private val evidence = IntentSourceDirectiveAuthority.evidence(text)
        val clauses = evidence.affirmedClauses
        val positions = evidence.affirmedPositions
        val dataPositions = evidence.affirmedDataPositions
        val negated = evidence.negatedPositions
        val interruptedClauses = evidence.interruptedClauses

        fun has(vararg vocabulary: String): Boolean =
            clauses.any { clause -> clause.any { it != null && it in vocabulary } }

        fun any(predicate: (List<String?>, Int) -> Boolean): Boolean =
            clauses.any { clause -> clause.indices.any { i -> clause[i] != null && predicate(clause, i) } }

        fun <T : Any> first(resolve: (List<String?>, Int) -> T?): T? =
            clauses.firstNotNullOfOrNull { clause ->
                clause.indices.firstNotNullOfOrNull { i -> clause[i]?.let { resolve(clause, i) } }
            }
    }

    protected fun Evidence.entity(labels: Set<String>, offset: Int = 1): String? =
        first { words, i ->
            if (words[i] in labels) cleanEntityCandidate(words.getOrNull(i + offset)) else null
        }

    /** The semantic label and value must both be affirmed. Retrieve spelling only for that operand. */
    protected fun Evidence.operand(labels: Set<String>): String? {
        val pair = first { words, i ->
            val label = words[i] ?: return@first null
            val value = words.getOrNull(i + 1) ?: return@first null
            if (label in labels && value !in nonEntityTokens && value !in labels) label to value else null
        } ?: return null
        val (label, value) = pair
        val capture = Regex("""(?i)(?<![\w./-])${Regex.escape(label)}\s+(${Regex.escape(value)})(?![\w/-])""")
        return capture.findAll(text)
            .firstOrNull { it.range.first in positions && it.groups[1]?.range?.first in positions }
            ?.groupValues?.get(1)
    }

    protected val applicationLabels = setOf("application", "app", "service")
    protected val databaseLabels = setOf("database", "db")
    private val subjectLabels = databaseLabels + applicationLabels + "system"

    protected fun applicationEntity(source: Evidence, context: AiIntentContext): String? =
        context.defaultApplication ?: source.entity(applicationLabels) ?: source.entity(setOf("deploy"))

    protected fun subjectEntity(source: Evidence): String? {
        val actions = setOf("backup", "restore", "recovery", "snapshot")
        return source.first { words, i ->
            var subject = when {
                words[i] in actions -> i + 1
                words[i] == "back" && words.getOrNull(i + 1) == "up" -> i + 2
                else -> return@first null
            }
            if (words.getOrNull(subject) == "of") subject++
            if (words.getOrNull(subject) in articles) subject++
            cleanEntityCandidate(words.getOrNull(subject))
        } ?: source.entity(subjectLabels, -1) ?: source.entity(subjectLabels)
    }

    protected fun sanitize(raw: String): String = raw.lowercase().replace(Regex("[^a-z0-9._-]+"), "-").trim('-').ifBlank { "flow" }

    protected fun commonSystems(text: String, context: AiIntentContext, includeSource: Boolean = false, notify: Boolean = false): List<IntentSystem> = buildList {
        val repository = IntentSourceDirectiveAuthority.analyze(text, IntentSourceDirectiveConcept.REPOSITORY)
        val notification = IntentSourceDirectiveAuthority.analyze(text, IntentSourceDirectiveConcept.NOTIFICATION)
        val sourceAllowed = !repository.denied && !repository.conflicting
        val notificationAllowed = !notification.denied && !notification.conflicting
        if (sourceAllowed && (includeSource || context.repositoryUrl != null || repository.requested)) {
            add(IntentSystem("source", "git", "source repository", mapOfNotNullValue("url" to context.repositoryUrl?.let { IntentString(it) })))
        }
        if (notificationAllowed && (notify || notification.requested)) {
            add(IntentSystem("notifier", "notify", "notification channel", mapOf("channel" to IntentString(context.notificationChannel ?: inferredChannel(text)))))
        }
    }

    protected fun assumptionsForMissingRepo(text: String, context: AiIntentContext): List<NormalizationAssumption> {
        val repository = IntentSourceDirectiveAuthority.analyze(text, IntentSourceDirectiveConcept.REPOSITORY)
        return if (context.repositoryUrl == null && !repository.denied && !repository.conflicting) {
            listOf(NormalizationAssumption("source-url", "systems.source.config.url", "not specified", "Repository URL was not provided; target platforms may use their default checkout mechanism when available.", 0.55))
        } else {
            emptyList()
        }
    }

    /** A template's optional source acquisition must agree with the source system it declares. */
    protected fun sourceAcquisition(text: String): List<IntentStep> {
        val directive = IntentSourceDirectiveAuthority.analyze(text, IntentSourceDirectiveConcept.REPOSITORY)
        if (directive.denied || directive.conflicting) return emptyList()
        return listOf(IntentStep("checkout", StandardCapability.CHECKOUT))
    }

    protected fun environmentInputs(prodSensitive: Boolean, context: AiIntentContext): List<IntentInput> =
        if (prodSensitive) listOf(IntentInput("environment", "option[dev,test,prod]", required = true, default = context.defaultEnvironment?.let { IntentString(it) })) else emptyList()

    /**
     * Approval must be explicit. A production-like word may create a safety obligation,
     * but it must never synthesize its own APPROVE step or APPROVAL policy. Otherwise the
     * negative corpus case "production deploy without approval" becomes unreachable.
     */
    protected fun explicitApprovalRequested(source: String): Boolean =
        IntentSourceDirectiveAuthority.analyze(source, IntentSourceDirectiveConcept.APPROVAL).requested

    protected fun approvalExplicitlyDenied(source: String): Boolean =
        IntentSourceDirectiveAuthority.analyze(source, IntentSourceDirectiveConcept.APPROVAL).denied

    protected fun rollbackExplicitlyDenied(source: String): Boolean =
        IntentSourceDirectiveAuthority.analyze(source, IntentSourceDirectiveConcept.ROLLBACK).denied

    protected fun rollbackRequested(source: String): Boolean =
        IntentSourceDirectiveAuthority.analyze(source, IntentSourceDirectiveConcept.ROLLBACK).requested

    protected fun notificationRequested(source: String): Boolean =
        IntentSourceDirectiveAuthority.analyze(source, IntentSourceDirectiveConcept.NOTIFICATION).requested

    protected val articles = setOf("a", "an", "the")

    protected fun approvalOwnerEntity(source: Evidence): String? {
        val approvals = setOf("approval", "approve", "approved", "approver")
        val ownerLinks = setOf("by", "from")
        return source.first { words, i ->
            if (words[i] in ownerLinks &&
                (words.getOrNull(i - 1) in approvals || words.getOrNull(i + 2) in approvals)
            ) cleanEntityCandidate(words.getOrNull(i + 1)) else null
        }
    }

    protected data class Binding(val position: Int, val value: String?, val denied: Boolean)

    private val labelToken = Regex("""(?:--)?[\p{L}][\p{L}\p{N}_-]*""")
    private val separator = Regex("""\h*([=:]?)\h*""")
    private val scalar = Regex("""(["'`]?)([\w-]+(?:\.[\w-]+)*)\1(?=\s|[.,!;?](?:\s|$)|$)""")

    /** Only typed roles may consume a scalar from an opaque span. Never re-tokenize that value as prose. */
    protected fun Evidence.bindings(labels: Set<String>, quotedTargets: Set<String> = emptySet()): List<Binding> =
        labelToken.findAll(text).mapNotNull { token ->
            val start = token.range.first
            if (start !in positions && start !in dataPositions && start !in negated) return@mapNotNull null
            val label = token.value.removePrefix("--").lowercase()
            if (label !in labels && label !in quotedTargets) return@mapNotNull null
            val link = separator.matchAt(text, token.range.last + 1) ?: return@mapNotNull null
            val operand = link.range.last + 1
            val assigned = label in labels && link.groupValues[1].isNotEmpty()
            val quoted = quotedTargets.isNotEmpty() && text.getOrNull(operand) in setOf('"', '\'', '`', '“', '„', '«')
            if (!assigned && !quoted) return@mapNotNull null
            val literal = scalar.matchAt(text, operand)?.groupValues?.get(2)?.lowercase()
            Binding(start, literal, start in negated || operand in negated)
        }.toList()

    protected data class Environment(
        val value: String?, val sensitive: Boolean, val conflicting: Boolean, val unresolved: Boolean
    ) {
        fun inputContext(context: AiIntentContext): AiIntentContext =
            if (conflicting || unresolved && value != context.defaultEnvironment?.lowercase())
                context.copy(defaultEnvironment = null) else context
    }

    /** Source and default are independent evidence. The compiler's policy ranks all candidates. */
    protected fun environment(source: Evidence, context: AiIntentContext, policy: EnvironmentSafetyPolicy): Environment {
        val names = mapOf("prod" to "prod", "production" to "prod", "live" to "live",
            "dev" to "dev", "development" to "dev", "staging" to "staging", "stage" to "staging",
            "uat" to "staging", "qa" to "qa", "sandbox" to "sandbox")
        val values = linkedSetOf<String>()
        fun add(value: String) { values += names[value] ?: value }
        context.defaultEnvironment?.trim()?.lowercase()?.takeIf(String::isNotEmpty)?.let(::add)
        for ((key, value) in names) if (source.has(key)) values += value
        val tests = setOf("test", "testing")
        if (source.any { words, i -> words[i] == "environment" &&
                (words.getOrNull(i - 1) in tests || words.getOrNull(i + 1) in tests) }) values += "test"

        // A broad denial may govern a different action. Do not silently downgrade an ambiguous destination.
        var uncertain = source.negated.any { start ->
            val word = labelToken.matchAt(source.text, start)?.value?.lowercase() ?: return@any false
            word in names && policy.classify(mapOf("environment" to word)).sensitivity == EnvironmentSensitivity.SENSITIVE
        }
        val assignments = source.bindings(setOf("environment", "env"), setOf("to", "into", "in", "on", "for"))
        for (binding in assignments) {
            if (binding.denied || binding.value == null) uncertain = true else add(binding.value)
        }
        val decision = values.takeIf { it.isNotEmpty() }?.let {
            policy.classify(it.map { value ->
                EnvironmentParameterEvidence("environment", EnvironmentValueKind.LITERAL, literalValue = value)
            })
        }
        val sensitive = decision?.sensitivity == EnvironmentSensitivity.SENSITIVE
        val selected = decision?.parameterValue?.takeUnless { !sensitive && (uncertain || values.size > 1) }
        return Environment(selected, sensitive, values.size > 1, uncertain || decision?.sensitivity == EnvironmentSensitivity.UNKNOWN)
    }

    protected fun requiredQuestion(id: String, field: String, question: String): ClarificationQuestion =
        ClarificationQuestion(id, field, ClarificationSeverity.REQUIRED, question)

    protected fun recommendedQuestion(id: String, field: String, question: String): ClarificationQuestion =
        ClarificationQuestion(id, field, ClarificationSeverity.RECOMMENDED, question)

    private enum class TimeUnit { MINUTE, HOUR, DAY, WEEK }
    private data class Duration(val amount: Int, val unit: TimeUnit, val end: Int)

    private val amountAndSuffix = Regex("""([0-9]+)([a-z]*)""")

    /** Accept a positive whole number and one complete unit, attached or separate. */
    private fun duration(words: List<String?>, start: Int): Duration? {
        val token = words.getOrNull(start) ?: return null
        val match = amountAndSuffix.matchEntire(token) ?: return null
        val amount = match.groupValues[1].toIntOrNull()?.takeIf { it > 0 } ?: return null
        val suffix = match.groupValues[2]
        val unit = when (if (suffix.isEmpty()) words.getOrNull(start + 1) else suffix) {
            "minute", "minutes", "min" -> TimeUnit.MINUTE
            "hour", "hours", "h" -> TimeUnit.HOUR
            "day", "days", "d" -> TimeUnit.DAY
            "week", "weeks", "w" -> TimeUnit.WEEK
            else -> return null
        }
        val end = start + if (suffix.isEmpty()) 2 else 1
        if (words.getOrNull(end) in setOf("or", "to", "and") &&
            words.getOrNull(end + 1)?.firstOrNull()?.isDigit() == true) return null
        return Duration(amount, unit, end)
    }

    protected val retentionRoles = setOf("keep", "retain", "retention", "older", "older-than", "age")

    protected fun retentionAt(words: List<String?>, i: Int, backup: Boolean = false): String? {
        val role = words.getOrNull(i)
        if (role !in retentionRoles) return null
        var start = i + 1
        when (role) {
            "older" -> if (words.getOrNull(start++) != "than") return null
            "keep", "retain" -> {
                val objects = if (backup) setOf("backups", "backup", "snapshots", "copies", "them") else setOf("them")
                if (words.getOrNull(start) in objects) start++
            }
        }
        if (words.getOrNull(start) in setOf("for", "of")) start++
        val bound = duration(words, start) ?: return null
        // Unknown restrictions cannot simply be dropped from a destructive action.
        if (!backup && bound.end != words.size) return null
        return when (bound.unit) {
            TimeUnit.DAY -> if (backup) "${bound.amount} days" else "${bound.amount}d"
            TimeUnit.HOUR -> if (backup) "${bound.amount} hours" else "${bound.amount}h"
            else -> null
        }
    }

    protected fun backupRetention(source: Evidence): String? {
        val values = mutableSetOf<String>()
        for (words in source.clauses) {
            for (i in words.indices) {
                if (words[i] in retentionRoles) values += retentionAt(words, i, backup = true) ?: return null
            }
        }
        return values.singleOrNull()
    }

    /** A schedule is one complete declaration. A malformed or competing candidate blocks selection. */
    protected fun recurringSchedule(
        source: Evidence,
        questions: MutableList<ClarificationQuestion>,
        exact: List<IntentSchedule?> = emptyList()
    ): IntentSchedule? {
        val calendar = mapOf("night" to "nightly", "day" to "daily", "week" to "weekly", "month" to "monthly")
        val candidates = exact.toMutableSet()
        for ((index, words) in source.clauses.withIndex()) {
            fun addSchedule(schedule: IntentSchedule, end: Int) {
                // Consuming only a prefix silently broadens a restricted schedule.
                // A coordinated instruction can follow a complete cadence.
                val complete = end == words.size || words.getOrNull(end) == "and" && end + 1 < words.size
                candidates += schedule.takeIf { complete && index !in source.interruptedClauses }
            }
            for (i in words.indices) {
                val role = words[i] ?: continue
                if (role in calendar.values) addSchedule(IntentSchedule(IntentScheduleKind.CALENDAR, role), i + 1)
                if (role != "every" && role != "each") continue
                val cadence = calendar[words.getOrNull(i + 1)]
                val interval = duration(words, i + 1)
                when {
                    cadence != null -> addSchedule(IntentSchedule(IntentScheduleKind.CALENDAR, cadence), i + 2)
                    interval != null -> addSchedule(intervalSchedule(interval), interval.end)
                    else -> candidates.add(null)
                }
            }
        }
        val schedule = candidates.singleOrNull()
        if (schedule == null && candidates.isNotEmpty()) {
            questions += requiredQuestion("unresolved-schedule", "schedule", "Which single complete schedule should run this operation?")
        }
        return schedule
    }

    private fun intervalSchedule(interval: Duration): IntentSchedule {
        val expression = when (interval.unit) {
            TimeUnit.DAY -> "P${interval.amount}D"
            TimeUnit.HOUR -> "PT${interval.amount}H"
            TimeUnit.WEEK -> "P${interval.amount * 7L}D"
            TimeUnit.MINUTE -> "PT${interval.amount}M"
        }
        return IntentSchedule(IntentScheduleKind.INTERVAL, expression)
    }

    protected fun mediumRisk(id: String, message: String, recommendation: String? = null, mitigated: Boolean = false): IntentRisk =
        IntentRisk(id, RiskSeverity.MEDIUM, message, recommendation, mitigated)

    protected fun highRisk(id: String, message: String, recommendation: String? = null, mitigated: Boolean = false): IntentRisk =
        IntentRisk(id, RiskSeverity.HIGH, message, recommendation, mitigated)

    protected fun classification(id: String, score: Double, alternatives: List<ClassificationAlternative> = emptyList()) =
        IntentClassification(id, score.coerceIn(0.1, 0.95), alternatives)

    protected fun workflowKind(id: String): IntentWorkflowKind = when (id) {
        "deployment" -> IntentWorkflowKind.DEPLOY
        "rollback" -> IntentWorkflowKind.DEPLOY
        "build-test" -> IntentWorkflowKind.BUILD
        "backup-restore" -> IntentWorkflowKind.BACKUP
        "data-sync" -> IntentWorkflowKind.SYNC
        "secret-rotation" -> IntentWorkflowKind.SECRET_ROTATION
        "database-migration" -> IntentWorkflowKind.DATA_PIPELINE
        "certificate-renewal" -> IntentWorkflowKind.SECRET_ROTATION
        "kubernetes-maintenance" -> IntentWorkflowKind.RUNBOOK
        "provision" -> IntentWorkflowKind.PROVISION
        "cleanup" -> IntentWorkflowKind.CLEANUP
        "incident-runbook" -> IntentWorkflowKind.RUNBOOK
        else -> IntentWorkflowKind.CUSTOM
    }

    @Suppress("UNUSED_PARAMETER")
    protected fun packResult(
        request: AiIntentRequest,
        match: ScenarioPackMatch,
        name: String,
        description: String,
        inputs: List<IntentInput>,
        systems: List<IntentSystem>,
        steps: List<IntentStep>,
        policies: List<IntentPolicy> = emptyList(),
        failure: IntentFailurePolicy = IntentFailurePolicy(),
        entities: Map<String, String> = emptyMap(),
        assumptions: List<NormalizationAssumption> = emptyList(),
        questions: List<ClarificationQuestion> = emptyList(),
        risks: List<IntentRisk> = emptyList(),
        explanation: List<String> = emptyList(),
        triggers: List<IntentTrigger> = emptyList()
    ): ScenarioNormalizationResult {
        val directiveQuestions = buildList {
            fun requireResolution(
                concept: IntentSourceDirectiveConcept,
                id: String,
                field: String,
                question: String
            ) {
                if (IntentSourceDirectiveAuthority.analyze(request.userText, concept).conflicting) {
                    add(requiredQuestion(id, field, question))
                }
            }
            requireResolution(IntentSourceDirectiveConcept.BACKUP, "conflicting-backup-directive", "source.backup", "The request both requires and denies backup. Which instruction is authoritative?")
            requireResolution(IntentSourceDirectiveConcept.REPOSITORY, "conflicting-repository-directive", "source.repository", "The request both requires and denies repository access. Which instruction is authoritative?")
            requireResolution(IntentSourceDirectiveConcept.NOTIFICATION, "conflicting-notification-directive", "source.notification", "The request both requires and denies notification. Which instruction is authoritative?")
            requireResolution(IntentSourceDirectiveConcept.APPROVAL, "conflicting-approval-directive", "source.approval", "The request both requires and denies approval. Which instruction is authoritative?")
            requireResolution(IntentSourceDirectiveConcept.ROLLBACK, "conflicting-rollback-directive", "source.rollback", "The request both requires and denies rollback. Which instruction is authoritative?")
        }
        val resolvedQuestions = (questions + directiveQuestions).distinctBy { it.id }
        val blockingPolicies = buildList {
            if (resolvedQuestions.any { it.severity == ClarificationSeverity.REQUIRED }) {
                add(IntentPolicy("normalization-required-clarification", IntentPolicyType.SAFETY, "requiresClarification", "Required clarification must be resolved before lowering."))
            }
            if (risks.any { it.severity == RiskSeverity.HIGH && !it.mitigated }) {
                add(IntentPolicy("normalization-unmitigated-high-risk", IntentPolicyType.SAFETY, "unmitigatedHighRisk", "High-risk action requires explicit mitigation before lowering."))
            }
        }
        val intent = IntentDocument(
            intentVersion = FlowStandardVersions.INTENT_VERSION,
            name = sanitize(name),
            description = description,
            inputs = inputs.distinctBy { it.name },
            systems = systems.distinctBy { it.name },
            triggers = triggers.distinctBy { it.id },
            workflows = listOf(IntentWorkflow("main", workflowKind(definition.id), steps)),
            policies = policies + blockingPolicies,
            failure = failure
        )
        return ScenarioNormalizationResult(intent, classification(definition.id, match.score), entities, assumptions, resolvedQuestions, risks, explanation, match)
    }

    protected fun databaseEntity(source: Evidence): String? =
        source.entity(databaseLabels) ?: source.entity(databaseLabels, -1)

    protected fun certificateEntity(source: Evidence): String? =
        source.entity(setOf("certificate", "cert", "tls", "ssl")) ?: source.entity(setOf("certificate", "cert"), -1)

    protected fun maintenanceWindowEntity(source: Evidence): String? {
        val links = setOf("is", "on", "during")
        return source.first { words, i ->
            if (words[i] != "window") return@first null
            if (words.getOrNull(i + 1) in links) return@first cleanEntityCandidate(words.getOrNull(i + 2))
            if (words.getOrNull(i - 1) != "maintenance") return@first null
            val link = if (words.getOrNull(i - 3) in articles) i - 4 else i - 3
            if (words.getOrNull(link) != "during") return@first null
            words.getOrNull(i - 2)?.let { cleanEntityPhrase("$it maintenance") }
        }
    }

    protected fun kubernetesScopeEntity(source: Evidence, context: AiIntentContext): String? =
        context.knownSystems["kubernetes.scope"] ?: source.entity(setOf("namespace", "ns")) ?:
            source.entity(setOf("cluster")) ?:
            source.entity(setOf("maintenance", "maintain", "cordon", "drain", "restart", "rollout"))

    protected fun extractFromTo(source: Evidence): Pair<String?, String?> =
        source.first { words, i ->
            if (words[i] == "from" && words.getOrNull(i + 2) == "to") {
                cleanEntityCandidate(words.getOrNull(i + 1)) to cleanEntityCandidate(words.getOrNull(i + 3))
            } else null
        } ?: (null to null)

    protected fun mapOfNotNullValue(vararg pairs: Pair<String, IntentValue?>): Map<String, IntentValue> =
        pairs.mapNotNull { (k, v) -> v?.let { k to it } }.toMap()

    private fun inferredChannel(text: String): String {
        val source = Evidence(text)
        return when {
            source.has("slack") -> "slack"
            source.has("teams") -> "teams"
            else -> "email"
        }
    }

    protected fun cleanEntityCandidate(raw: String?): String? {
        val cleaned = raw
            ?.trim()
            ?.trim('.', ',', ';', ':', '!', '?', ')', ']', '}', '"', '\'')
            ?.trim('(', '[', '{', '"', '\'')
            ?.lowercase()
            ?: return null
        return cleaned.takeIf { it.isMeaningfulEntityCandidate() }
    }

    protected fun cleanEntityPhrase(raw: String?): String? {
        val cleaned = raw
            ?.trim()
            ?.trim('.', ',', ';', ':', '!', '?', ')', ']', '}', '"', '\'')
            ?.trim('(', '[', '{', '"', '\'')
            ?.lowercase()
            ?: return null
        if (cleaned.isBlank()) return null
        val tokens = entityTokens(cleaned)
        if (tokens.isEmpty()) return null
        if (tokens.size == 1 && !tokens.first().isMeaningfulEntityCandidate()) return null
        if (tokens.all { it in nonEntityTokens }) return null
        return cleaned
    }

    private fun entityTokens(value: String): List<String> =
        Regex("[a-z0-9._/-]+").findAll(value.lowercase()).map { it.value.trim('.', ',', ';', ':') }.filter { it.isNotBlank() }.toList()

    private fun String.isMeaningfulEntityCandidate(): Boolean =
        isNotBlank() && this !in nonEntityTokens && length >= 2

    private val nonEntityTokens = setOf(
        "and", "or", "to", "of", "by", "from", "for", "after", "before", "without", "every", "each", "the", "a", "an", "up", "back", "notify", "rotate", "verify", "service", "team",
        "on", "in", "with", "data", "database", "db", "system", "application", "app", "secret",
        "credential", "token", "password", "migration", "migrate", "schema", "renew", "renewal",
        "backup", "restore", "recovery", "snapshot", "approval", "approver", "approved", "deploy", "deployment",
        "certificate", "cert", "tls", "ssl", "namespace", "cluster", "maintenance", "maintain",
        "cordon", "drain", "restart", "rollout", "cleanup", "clean", "remove", "delete", "prune",
        "now", "today", "tonight", "tomorrow", "soon", "immediately", "later", "daily", "weekly",
        "monthly", "nightly", "morning", "evening", "everything", "anything", "something", "all",
        "any", "none", "here", "there", "it", "them", "this", "that", "these", "those", "first",
        "last", "next", "previous", "current", "default", "unknown", "unspecified",
        "run", "execute", "perform", "start", "stop", "trigger", "launch", "do", "go", "please", "kick", "setup"
    )
}

