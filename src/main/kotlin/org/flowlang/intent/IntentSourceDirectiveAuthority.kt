// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.intent

import java.util.Collections

/** Complete capability labels, shared by source declarations and independent vetoes. */
object SourceCapabilityLabels {
    private val canonical = StandardCapability.entries.associateBy { it.name.lowercase() }

    fun match(words: List<String>): StandardCapability? {
        if (words.isEmpty() || words.any { it.isEmpty() } || words.size > 1 && words.any { '_' in it }) return null
        return canonical[words.joinToString("_").lowercase()]
    }

    /** Only an entire negative clause may veto a capability without its operands. */
    fun denied(words: List<String>): OperationCapability? {
        val n = when {
            words.firstOrNull().equals("never", true) -> 1
            words.firstOrNull().equals("do", true) && words.getOrNull(1).equals("not", true) -> 2
            else -> return null
        }
        val label = words.drop(n)
        if (label.firstOrNull().equals("push", true) && (label.size == 1 ||
                label.size == 3 && label[1].equals("the", true) && label[2].equals("image", true)))
            return StandardCapability.PUSH_IMAGE
        return label.singleOrNull()?.let(ModuleCapability::parse) ?: match(label)
    }
}

/**
 * Source-text concepts whose polarity affects scenario normalization.
 *
 * This model is intentionally target-neutral. It decides only whether the author
 * requested, denied, contradicted or omitted a semantic concept.
 */
enum class IntentSourceDirectiveConcept {
    BACKUP,
    REPOSITORY,
    NOTIFICATION,
    APPROVAL,
    ROLLBACK,
    RESTORE
}

enum class IntentSourceMentionPolarity {
    AFFIRMED,
    NEGATED
}

enum class IntentSourceDirectiveStatus {
    REQUESTED,
    DENIED,
    CONFLICTING,
    ABSENT
}

enum class IntentSourceMentionRole { DIRECTIVE, RECOVERY_FROM_SOURCE }

/** Token ordinals disambiguate repeated mentions. Offsets index the exact original UTF-16 spelling. */
data class IntentSourceMention(
    val phrase: String,
    val polarity: IntentSourceMentionPolarity,
    val tokenStart: Int,
    val tokenEndExclusive: Int,
    val startOffset: Int,
    val endOffsetExclusive: Int,
    val role: IntentSourceMentionRole
)

data class IntentSourceDirectiveEvidence(
    val concept: IntentSourceDirectiveConcept,
    val status: IntentSourceDirectiveStatus,
    val mentions: List<IntentSourceMention>
) {
    val requested: Boolean get() = status == IntentSourceDirectiveStatus.REQUESTED
    val denied: Boolean get() = status == IntentSourceDirectiveStatus.DENIED
    val conflicting: Boolean get() = status == IntentSourceDirectiveStatus.CONFLICTING
    val hasNegatedMention: Boolean get() = mentions.any { it.polarity == IntentSourceMentionPolarity.NEGATED }
}

/**
 * One lexical authority for scenario trigger matching and source-directive polarity.
 *
 * Phrases are matched as complete token sequences. Substrings inside identifiers
 * such as `capacity`, `digital-api` or `checkout-api` are not semantic evidence.
 * Negation is clause-local and is retained as evidence rather than erased.
 *
 * Bounded grammatical relations supplement the declared terminology:
 *
 * - an action-domain pair may contain a determiner or one entity token, for example
 *   `migrate orders database` matching the declared `migrate database` trigger;
 * - recovery can identify a backup or snapshot as its source;
 * - a database migration operation may be written as
 *   `migration v42 on database`, matching declared database-migration triggers.
 *
 * Neither form is fuzzy ordered-word matching. Every accepted form has a fixed
 * maximum span, remains inside one clause, requires exact operation/domain tokens,
 * and derives polarity from the complete matched span.
 */
object IntentSourceDirectiveAuthority {
    private data class Token(val value: String, val index: Int, val start: Int, val endExclusive: Int)

    private val TOKEN = Regex("""[\p{L}\p{M}0-9_]+(?:[.'/’\-][\p{L}\p{M}0-9_]+)*+""")
    private val POSSESSIVE_APOSTROPHE = Regex("""'(?=\h+\p{L})""")

    private val aliases: Map<IntentSourceDirectiveConcept, List<List<String>>> = mapOf(
        IntentSourceDirectiveConcept.BACKUP to phrases(
            "backup", "back up", "snapshot"
        ),
        IntentSourceDirectiveConcept.REPOSITORY to phrases(
            "repository", "repo", "git", "checkout", "check out", "clone", "source repository"
        ),
        IntentSourceDirectiveConcept.NOTIFICATION to phrases(
            "notify", "notification", "notifications", "email", "slack", "teams message",
            "send message", "send notification", "alert"
        ),
        IntentSourceDirectiveConcept.APPROVAL to phrases(
            "approval", "approve", "approved", "manual approval", "human approval"
        ),
        IntentSourceDirectiveConcept.ROLLBACK to phrases(
            "rollback", "roll back"
        ),
        IntentSourceDirectiveConcept.RESTORE to phrases(
            "restore", "recovery"
        )
    )

    /** One affirmative mention can justify only one execution path. */
    data class Routes(val ordinary: Boolean, val onFailure: Boolean, val unresolved: Boolean)

    private enum class Timing { ORDINARY, FAILURE, UNCERTAIN }

    // Work on clause positions captured by the source reader. Quoted data
    // cannot supply either half of a condition. A sibling command cannot
    // inherit a trailing qualifier of the preceding command.
    private fun routes(clauses: List<List<Token>>, evidence: IntentSourceDirectiveEvidence): Routes {
        if (!evidence.requested) return Routes(false, false, false)
        val starts = evidence.mentions.mapTo(mutableSetOf()) { it.tokenStart }
        val paths = mutableSetOf<Timing>()
        fun markers(words: List<Token>) = words.zipWithNext().mapNotNull { (link, event) ->
            if (link.value !in setOf("on", "upon")) null else when (event.value) {
                "failure", "error" -> Timing.FAILURE
                "success" -> Timing.ORDINARY
                else -> null
            }
        }
        for ((index, clause) in clauses.withIndex()) {
            if (clause.none { it.index in starts }) continue
            val qualified = markers(clause).isNotEmpty()
            val previous = clauses.getOrNull(index - 1).orEmpty()
            val prefix = if (previous.size == 2) markers(previous) else emptyList()
            var start = 0
            for (end in 0..clause.size) {
                if (end < clause.size && clause[end].value !in setOf("and", "then", "or")) continue
                val part = clause.subList(start, end)
                if (part.any { it.index in starts }) {
                    val local = (markers(part) + prefix).distinct()
                    paths += when {
                        local.size > 1 -> Timing.UNCERTAIN
                        local.isNotEmpty() -> local.single()
                        // A shared qualifier on coordinated instructions needs confirmation.
                        qualified -> Timing.UNCERTAIN
                        else -> Timing.ORDINARY
                    }
                }
                start = end + 1
            }
        }
        return Routes(Timing.ORDINARY in paths, Timing.FAILURE in paths, Timing.UNCERTAIN in paths)
    }

    /**
     * Per-input evidence. The only constructor argument is the original source. Neither a provider
     * nor a serialized document can supply a polarity, offset, or list of approved directives.
     * Keep tokenization lazy so inputs rejected by admission need no language processing.
     */
    class Snapshot internal constructor(private val source: String) {
        val formatVersion: Int = 1
        private val tokens by lazy {
            val interruptions = mutableSetOf<Int>()
            val parsed = clauses(source) { interruptions.add(it) }
            parsed to Collections.unmodifiableSet(interruptions)
        }
        private val directives = IntentSourceDirectiveConcept.entries.associateWith { concept ->
            lazy { analyze(tokens.first, concept) }
        }
        val notifications by lazy { routes(tokens.first, this[IntentSourceDirectiveConcept.NOTIFICATION]) }
        val rollback by lazy { routes(tokens.first, this[IntentSourceDirectiveConcept.ROLLBACK]) }

        internal val deniedCapabilities: Set<OperationCapability> by lazy {
            tokens.first.mapNotNullTo(mutableSetOf()) { clause ->
                SourceCapabilityLabels.denied(clause.map { it.value })
            }
        }
        val evidence: Evidence by lazy { IntentSourceDirectiveAuthority.evidence(tokens.first, tokens.second) }

        operator fun get(concept: IntentSourceDirectiveConcept): IntentSourceDirectiveEvidence =
            directives.getValue(concept).value

        fun affirmedPhrases(candidates: Iterable<String>): List<String> =
            IntentSourceDirectiveAuthority.affirmedPhrases(tokens.first, candidates)

        internal fun matches(text: String): Boolean = text == source
    }

    /** A detached copy may reuse an immutable snapshot only for exactly the same spelling. */
    internal class Binding(private val source: String) {
        private var bound: Snapshot? = null

        @Synchronized
        fun snapshot(previous: Snapshot?): Snapshot {
            bound?.let { return it }
            val result = previous?.takeIf { it.matches(source) } ?: Snapshot(source)
            bound = result
            return result
        }
    }

    fun analyze(source: String, concept: IntentSourceDirectiveConcept): IntentSourceDirectiveEvidence =
        analyze(clauses(source), concept)

    private fun analyze(clauses: List<List<Token>>, concept: IntentSourceDirectiveConcept): IntentSourceDirectiveEvidence {
        val mentions = mentions(clauses, aliases.getValue(concept), concept)
        val hasAffirmed = mentions.any { it.polarity == IntentSourceMentionPolarity.AFFIRMED }
        val hasNegated = mentions.any { it.polarity == IntentSourceMentionPolarity.NEGATED }
        val status = when {
            hasAffirmed && hasNegated -> IntentSourceDirectiveStatus.CONFLICTING
            hasAffirmed -> IntentSourceDirectiveStatus.REQUESTED
            hasNegated -> IntentSourceDirectiveStatus.DENIED
            else -> IntentSourceDirectiveStatus.ABSENT
        }
        return IntentSourceDirectiveEvidence(concept, status, Collections.unmodifiableList(mentions))
    }

    fun affirmedPhrases(source: String, candidates: Iterable<String>): List<String> =
        affirmedPhrases(clauses(source), candidates)

    private fun affirmedPhrases(clauses: List<List<Token>>, candidates: Iterable<String>): List<String> {
        return candidates.filter { candidate ->
            val candidateTokens = phraseTokens(candidate)
            candidateTokens.isNotEmpty() &&
                mentions(clauses, listOf(candidateTokens)).any {
                    it.polarity == IntentSourceMentionPolarity.AFFIRMED
                }
        }
    }

    fun containsAffirmedPhrase(source: String, phrase: String): Boolean =
        affirmedPhrases(source, listOf(phrase)).isNotEmpty()

    /** Number of lexical tokens in one declared trigger phrase. */
    fun phraseTokenCount(phrase: String): Int = phraseTokens(phrase).size

    private fun mentions(
        clauses: List<List<Token>>,
        candidateAliases: List<List<String>>,
        concept: IntentSourceDirectiveConcept? = null
    ): List<IntentSourceMention> {
        if (clauses.isEmpty()) return emptyList()
        val result = mutableListOf<IntentSourceMention>()
        val orderedAliases = candidateAliases
            .filter { it.isNotEmpty() }
            .distinct()
            .sortedByDescending { it.size }

        val sourcePositions = mutableSetOf<Int>()
        clauses.forEach { clause ->
            if (concept == IntentSourceDirectiveConcept.BACKUP || concept == IntentSourceDirectiveConcept.RESTORE) {
                for (relation in recoverySources(clause)) {
                    if (concept == IntentSourceDirectiveConcept.RESTORE) result += relation
                    else sourcePositions += relation.tokenEndExclusive - 1
                }
            }
            orderedAliases.forEach { alias ->
                collectExactMentions(clause, alias, result)
                collectBoundedEntitySlotMentions(clause, alias, result)
                collectDatabaseMigrationOperationMentions(clause, alias, result)
            }
        }

        return result
            .filterNot { it.tokenStart in sourcePositions }
            .distinctBy { listOf(it.tokenStart, it.tokenEndExclusive, it.polarity) }
            .sortedWith(compareBy(IntentSourceMention::tokenStart, IntentSourceMention::tokenEndExclusive))
    }

    private fun collectExactMentions(
        clause: List<Token>,
        alias: List<String>,
        result: MutableList<IntentSourceMention>
    ) {
        if (clause.size < alias.size) return
        for (start in 0..clause.size - alias.size) {
            val slice = clause.subList(start, start + alias.size).map(Token::value)
            if (slice != alias) continue
            val end = start + alias.size
            result += mention(clause, alias, start, end)
        }
    }

    private fun collectBoundedEntitySlotMentions(
        clause: List<Token>,
        alias: List<String>,
        result: MutableList<IntentSourceMention>
    ) {
        if (!supportsBoundedEntitySlot(alias) || clause.size < 3) return
        for (start in 0..clause.size - 3) {
            val action = clause[start].value
            val entity = clause[start + 1].value
            val domain = clause[start + 2].value
            if (action != alias[0] || domain != alias[1]) continue
            if (entity !in ARTICLES && !isEntitySlotToken(entity)) continue
            result += mention(clause, alias, start, start + 3)
        }
    }

    /** A backup used as an operand of recovery is not a request to create another one. */
    private fun recoverySources(clause: List<Token>): List<IntentSourceMention> = buildList {
        for (start in clause.indices) {
            if (clause[start].value !in RECOVERY_ACTIONS || clause.getOrNull(start + 1)?.value !in SOURCE_LINKS) continue
            var source = start + 2
            if (clause.getOrNull(source)?.value in ARTICLES) source++
            if (clause.getOrNull(source)?.value in BACKUP_OBJECTS) {
                val relation = clause.subList(start, source + 1).map(Token::value)
                add(mention(clause, relation, start, source + 1, IntentSourceMentionRole.RECOVERY_FROM_SOURCE))
            }
        }
    }

    /**
     * Recognizes a bounded operation-first database migration form such as:
     *
     * `run migration v42 on database orders`
     *
     * The declared candidate remains `database migration` (or its `db` variant),
     * so scenario specificity reflects two independent semantic tokens rather than
     * a generic one-token `migration` match. The bridge accepts only:
     *
     * `migration [one version/entity token] (on|for|of) (database|db)`
     *
     * and never crosses a clause boundary.
     */
    private fun collectDatabaseMigrationOperationMentions(
        clause: List<Token>,
        alias: List<String>,
        result: MutableList<IntentSourceMention>
    ) {
        if (!supportsDatabaseMigrationOperation(alias)) return
        val domain = alias.first { it in DATABASE_DOMAINS }
        clause.indices.forEach { start ->
            if (clause[start].value != "migration") return@forEach

            val directDomain = clause.getOrNull(start + 1)?.value
            if (directDomain == domain) {
                result += mention(clause, alias, start, start + 2)
            }

            val prepositionAfterOperation = clause.getOrNull(start + 1)?.value
            val domainAfterPreposition = clause.getOrNull(start + 2)?.value
            if (prepositionAfterOperation in MIGRATION_DOMAIN_PREPOSITIONS && domainAfterPreposition == domain) {
                result += mention(clause, alias, start, start + 3)
            }

            val bridge = clause.getOrNull(start + 1)?.value
            val preposition = clause.getOrNull(start + 2)?.value
            val bridgedDomain = clause.getOrNull(start + 3)?.value
            if (
                bridge != null && isMigrationBridgeToken(bridge) &&
                preposition in MIGRATION_DOMAIN_PREPOSITIONS && bridgedDomain == domain
            ) {
                result += mention(clause, alias, start, start + 4)
            }
        }
    }

    private fun mention(
        clause: List<Token>,
        alias: List<String>,
        start: Int,
        endExclusive: Int,
        role: IntentSourceMentionRole = IntentSourceMentionRole.DIRECTIVE
    ): IntentSourceMention {
        val polarity = if (isNegated(clause, start, endExclusive)) {
            IntentSourceMentionPolarity.NEGATED
        } else {
            IntentSourceMentionPolarity.AFFIRMED
        }
        return IntentSourceMention(
            phrase = alias.joinToString(" "),
            polarity = polarity,
            tokenStart = clause[start].index,
            tokenEndExclusive = clause[endExclusive - 1].index + 1,
            startOffset = clause[start].start,
            endOffsetExclusive = clause[endExclusive - 1].endExclusive,
            role = role
        )
    }

    private fun supportsBoundedEntitySlot(alias: List<String>): Boolean =
        alias.size == 2 && alias[0] in ENTITY_SLOT_ACTIONS && alias[1] in DATABASE_DOMAINS

    private fun supportsDatabaseMigrationOperation(alias: List<String>): Boolean =
        alias.size == 2 && "migration" in alias && alias.any { it in DATABASE_DOMAINS }

    private fun isEntitySlotToken(token: String): Boolean =
        token.length >= 2 && token !in ENTITY_SLOT_BLOCKERS && token !in PREFIX_NEGATORS

    private fun isMigrationBridgeToken(token: String): Boolean =
        token.length >= 2 && token !in MIGRATION_BRIDGE_BLOCKERS && token !in PREFIX_NEGATORS

    private fun isNegated(tokens: List<Token>, start: Int, endExclusive: Int): Boolean {
        for (i in (start - NEGATION_LOOKBACK).coerceAtLeast(0) until start) {
            val key = tokens[i].value
            if (key == "not" && tokens.getOrNull(i + 1)?.value == "only") continue
            if (key in PREFIX_NEGATORS) return true
        }
        // A state predicate modifies the adjacent subject only. Consume grammatical
        // roles independently so agreement, tense and aspect do not select policy.
        var next = endExclusive
        if (tokens.getOrNull(next)?.value in COPULAS) next++
        if (tokens.getOrNull(next)?.value in MODIFIERS) next++
        val negative = tokens.getOrNull(next)?.value == "not"
        if (negative) {
            next++
            if (tokens.getOrNull(next)?.value in MODIFIERS) next++
        }
        val state = tokens.getOrNull(next)?.value
        return if (negative) state in POSITIVE_STATES else state in NEGATIVE_STATES
    }

    /** Positions are character offsets in the original spelling. Data can supply an operand, never a verb. */
    class Evidence internal constructor(
        val affirmedClauses: List<List<String?>>,
        val affirmedPositions: Set<Int>,
        val affirmedDataPositions: Set<Int>,
        val negatedPositions: Set<Int>,
        val interruptedClauses: Set<Int>
    )

    fun evidence(source: String): Evidence = Snapshot(source).evidence

    private fun evidence(clauses: List<List<Token>>, interrupted: Set<Int>): Evidence {
        val words = mutableSetOf<Int>()
        val data = mutableSetOf<Int>()
        val denied = mutableSetOf<Int>()
        // Retain a slot for denied words and opaque data. Their neighbours must not become adjacent.
        val visible = clauses.map { clause ->
            Collections.unmodifiableList(clause.mapIndexed { i, token ->
                when {
                    isNegated(clause, i, i + 1) -> denied.add(token.start)
                    token.value.isEmpty() -> data.add(token.start)
                    else -> words.add(token.start)
                }
                token.value.takeIf { token.start in words }
            })
        }
        return Evidence(
            Collections.unmodifiableList(visible),
            Collections.unmodifiableSet(words),
            Collections.unmodifiableSet(data),
            Collections.unmodifiableSet(denied),
            interrupted
        )
    }

    private fun clauses(source: String, onContrast: (Int) -> Unit = {}): List<List<Token>> {
        val result = mutableListOf<List<Token>>()
        var clause = mutableListOf<Token>()
        var index = 0
        fun boundary() {
            if (clause.isNotEmpty()) result.add(clause)
            clause = mutableListOf()
        }
        var offset = 0

        fun emit(word: String, position: Int) {
            clause.add(Token(word, index++, position, offset))
        }

        // Scan before splitting clauses. Punctuation inside data cannot close a
        // negation scope, open another instruction or supply a scenario trigger.
        while (offset < source.length) {
            val start = offset
            val c = source[offset]
            val closer = QUOTES[c]
            when {
                closer != null -> {
                    offset++
                    while (offset < source.length) {
                        val ch = source[offset++]
                        if (ch == closer) break
                        if (ch == '\\' && offset < source.length) offset++
                    }
                    emit("", start)
                }
                c in ".!?;,\r\n" -> {
                    boundary()
                    offset++
                }
                else -> {
                    val match = LEXEME.matchAt(source, offset)
                    if (match == null) {
                        offset++
                        continue
                    }
                    offset = match.range.last + 1
                    val word = match.value.lowercase().replace('’', '\'')
                    val contraction = CONTRACTIONS[word]
                    when {
                        match.groups[1] != null -> {
                            while (source[offset - 1] in ".!?") offset--
                            emit("", start)
                        }
                        match.groups[2] != null -> emit(match.value, start)
                        word in CLAUSE_CONNECTORS -> {
                            boundary()
                            if (result.isNotEmpty()) onContrast(result.lastIndex)
                        }
                        contraction != null -> {
                            emit(contraction, start)
                            emit("not", start)
                        }
                        else -> {
                            // A possessive ending in s' belongs to this word. Leave subsequent
                            // quotes to the data scanner, including an unterminated quote.
                            if (word.endsWith('s') && POSSESSIVE_APOSTROPHE.matchesAt(source, offset)) offset++
                            emit(word, start)
                        }
                    }
                }
            }
        }
        boundary()
        return result
    }

    private fun phraseTokens(value: String): List<String> =
        TOKEN.findAll(value.lowercase()).map { it.value }.toList()

    private fun phrases(vararg values: String): List<List<String>> =
        values.map(::phraseTokens)

    private const val NEGATION_LOOKBACK = 7
    private val COPULAS = setOf("is", "are", "was", "were", "remain", "remains", "remained")
    private val MODIFIERS = setOf("currently", "presently", "still", "explicitly", "temporarily")
    private val POSITIVE_STATES = setOf("available", "configured", "required", "enabled", "allowed", "requested", "needed", "mandatory")
    private val NEGATIVE_STATES = setOf("unavailable", "missing", "absent", "disabled", "omitted", "forbidden")
    private val CLAUSE_CONNECTORS = setOf("but", "however", "except", "instead")
    private val QUOTES = mapOf(
        '"' to '"', '\'' to '\'', '`' to '`', '«' to '»', '‹' to '›', '„' to '“', '“' to '”',
        '‚' to '‘', '‘' to '’', '「' to '」', '『' to '』'
    )
    private val LEXEME = Regex(
        """([-+−]\h*\d+(?:[.,]\d+)?|(?:[\w.-]+://|[\w.-]+[=@]|[/@]|--)[^\s,;"'`«„“]*)|([a-z][a-z0-9-]*:[A-Z][A-Z0-9_]{0,63})(?![\w:-])|${TOKEN.pattern}"""
    )

    private val ARTICLES = setOf("a", "an", "the")
    private val SOURCE_LINKS = setOf("from", "using")
    private val RECOVERY_ACTIONS = setOf("recover", "restore")
    private val BACKUP_OBJECTS = aliases.getValue(IntentSourceDirectiveConcept.BACKUP).mapNotNull { it.singleOrNull() }.toSet()
    private val ENTITY_SLOT_ACTIONS = setOf("migrate")
    private val DATABASE_DOMAINS = setOf("database", "db")
    private val MIGRATION_DOMAIN_PREPOSITIONS = setOf("on", "for", "of")
    private val ENTITY_SLOT_BLOCKERS = setOf(
        "a", "an", "the", "any", "all", "this", "that", "these", "those",
        "and", "or", "but", "from", "to", "for", "on", "in", "with", "without",
        "database", "db", "migration", "migrate", "backup", "restore", "repository",
        "approval", "notify", "notification", "rollback"
    )
    private val MIGRATION_BRIDGE_BLOCKERS = ENTITY_SLOT_BLOCKERS + setOf(
        "run", "execute", "perform", "start", "stop", "verify", "create", "take"
    )

    private val CONTRACTIONS = mapOf(
        "don't" to "do", "doesn't" to "does", "didn't" to "did", "won't" to "will",
        "wouldn't" to "would", "shouldn't" to "should", "mustn't" to "must",
        "can't" to "can", "cannot" to "can", "isn't" to "is", "aren't" to "are",
        "wasn't" to "was", "weren't" to "were"
    )

    private val PREFIX_NEGATORS = setOf(
        "no", "not", "without", "never", "skip", "skipping", "omit", "omitting",
        "exclude", "excluding", "avoid", "avoiding", "bypass", "bypassing",
        "disable", "disabling", "refuse", "refusing", "deny", "denying"
    )
}
