# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Local control evidence over lexical roles and source offsets.

Only an unambiguous event at a clause boundary and a complete outcome
can bind a decision. A lexical cue inside an argument is never evidence.
"""
from dataclasses import dataclass
from enum import Enum

from source_words import tokens


# Each entry is one lexical item. A word can have different roles at the edge
# of a predicate, in its subject, or in the action that follows it.
_LIMIT = {"only", "jen", "pouze", "nur", "solo"}
_EVENT = {"after", "on", "upon", "once", "po", "při", "nach", "bei", "tras"}
_IF = {"if", "when", "pokud", "jestliže", "když", "wenn", "falls", "si", "cuando"}
_DISJUNCTION = {"or", "nebo", "oder"}
_ALTERNATIVE = _DISJUNCTION | {"otherwise", "jinak", "sonst", "salvo"}
_CONDITION = _IF | _ALTERNATIVE | {"unless", "except", "provided", "whether", "depending", "ledaže", "außer", "sofern"}
_NEGATIVE = {"not", "no", "never", "without", "avoid", "instead", "don't", "don’t", "mustn't", "mustn’t",
             "ne", "nikdy", "bez", "nechci", "místo", "nicht", "niemals", "ohne", "statt", "sin", "nunca"}
_NEGATIVE_STEMS = ("disable", "nepouží", "nepovol", "zakáz", "zakaž", "nepokrač", "nepřejdi", "nepřecházej", "kein")
_CONJUNCTION = {"and", "a", "und", "y"}
_SEQUENCE = {"then", "pak", "potom", "tak", "dann", "entonces"}
_ERROR = {"failure", "error", "errors", "chybě", "selhání", "fehler", "fehlern", "fallo"}
_FAILURE = {"fail", "fails", "failed", "unsuccessful", "selže", "selžou", "fehlschlägt", "fehlschlagen",
            "scheitert", "scheitern", "falla", "fallan"}
_EXHAUSTION = {"exhaustion", "exhausted", "vyčerpání", "ausschöpfung", "erschöpft", "agotado", "agotados"}
_ATTEMPTS = {"attempts", "tries", "retries", "pokusů", "pokusy", "versuche", "intentos"}
_PLURAL = {"they", "oni", "ony", "sie", "ellos", "ellas"}
_TOTAL = {"all", "všechny", "všichni", "alle", "todos", "todas"}
_DUAL = {"both", "oba", "obě", "beide", "ambos", "ambas"}
_ANY = {"any", "jakékoli", "jedem", "cualquier"}
_INDEFINITE = {"některý", "některá", "kterýkoli", "kterákoli", "irgendein", "algún"}
_STEP = {"step", "operation", "krok", "operace", "schritt"}
_RUN = {"workflow", "pipeline", "job", "run", "task", "execution", "tarea", "běh", "běhu", "úloha", "úlohu", "úlohy"}
_RESTORE = {"recover"}
_BARE_RESUME = _RESTORE | {"continue", "resume"}
_INSTRUMENTAL_RESUME = {"pokračuj"}
_RESUME = _BARE_RESUME | _INSTRUMENTAL_RESUME | {"fortfahren", "fortsetzen", "weitermachen", "reanuda"}
_PROCEED = _RESUME | {"proceed", "přejdi"}
_INDEPENDENT = {"independently", "nezávisle", "samostatně", "unabhängig", "independientemente"}
_PERSIST = {"still", "nevertheless", "nonetheless", "přesto", "dále", "trotzdem", "dennoch"}
_PROCESS = {"process", "handle", "inspect", "visit", "zpracuj", "zkontroluj", "verarbeite"}
_HALT = {"stop", "halt", "abort", "terminate", "zastav", "zruš", "beende"}
_ADVANCE = {"proceed", "move", "go", "přejdi", "fahre"}
_INSTRUMENTAL_NEXT = {"další", "dalším", "dalšími"}
_NEXT = _INSTRUMENTAL_NEXT | {"next", "dalšímu", "nächsten", "siguiente"}
_RELATIVE = {"other", "remaining", "another"}
_CONNECTOR = {"to", "with", "s", "k", "na", "mit"}
_ARTICLE = {"the", "this", "der", "dem", "den"}
_TRANSFER = {"propagate", "rethrow", "předej", "gib", "wirf"}
_STOP = {"fail", "ukonči", "skonči", "brich"}
_STATUS = {"keep", "leave", "mark"}
_BLOCKED_ACTION = {"of", "in", "during", "while", "to", "after", "before"} | _CONJUNCTION | _CONDITION
_BOUNDARY = _CONJUNCTION | {".", ",", ";"}
_ROOT = _BOUNDARY | _SEQUENCE | _PERSIST | {"but", "ale", "aber", "must", "should", ":"}
_DISTRIBUTIVE = {"each", "every", "každý"}
_MULTIPLE = (_CONJUNCTION - {"a"}) | _DISTRIBUTIVE | {"both", "items", "records", "alle"}
_EVENT_END = _FAILURE | _ERROR | _EXHAUSTION
_MANNER = {"manually", "ručně", "manuálně", "manuell", "manualmente"}
_MANUAL = _MANNER | {"manual", "on-demand", "ruční", "manuální"}
_START = {"launch", "launched", "start", "started", "starting", "trigger", "triggered", "triggering",
          "spusť", "spusťte", "zahaj", "starte", "ejecución", "inicio", "lanzamiento"}
_DETERMINER = _ARTICLE | {"a", "tuto", "tento", "tu", "ten", "diesen", "diese", "das", "die", "el", "la"}
_HANDLER = {"handling", "recovery", "handler", "zpracování", "ošetření", "behandlung"}
_AFTER = {"after", "po", "nach", "tras"}
_MEMBER_BOUNDARY = (_BOUNDARY - _DETERMINER) | _CONNECTOR
_NON_MEMBER = (_DETERMINER | _ROOT | _DISTRIBUTIVE | _RELATIVE | _BLOCKED_ACTION |
               _EVENT | _LIMIT | _PROCEED | _HALT | _TRANSFER | _STOP)


def _negative(key):
    return key in _NEGATIVE or key.startswith(_NEGATIVE_STEMS)


def qualified(text):
    return any(_negative(word.key) or word.key in _CONDITION for word in tokens(text))


def conditional(text):
    return any(word.key in _CONDITION for word in tokens(text))


def negated(text):
    return any(_negative(word.key) for word in tokens(text))


def success_only(text):
    return any(word.key.startswith(("success", "úspě", "erfolg")) for word in tokens(text))


def cited_spans(text, words, quote):
    """Yield matching token ranges, never a partial word or any masked data."""
    if not isinstance(quote, str) or not quote or "…" in quote:
        return
    ends = {word.end: i + 1 for i, word in enumerate(words)}
    for i, word in enumerate(words):
        j = ends.get(word.start + len(quote))
        if j and text.startswith(quote, word.start) and not any(w.opaque for w in words[i:j]):
            yield i, j


def explicit_launch(sentence, quote=None):
    """Corroborate a selection and any cited launch mechanism in a single clause."""
    if qualified(sentence):
        return False
    words = tokens(sentence)
    citations = tuple(cited_spans(sentence, words, quote))
    start = 0
    for end in range(len(words) + 1):
        separator = words[end].key if end < len(words) else None
        if separator is not None and separator not in _BOUNDARY | {":", "!", "?"}:
            continue
        # A determiner introducing a launch object does not coordinate two actions.
        if separator == "a" and end > start and words[end - 1].key in _START:
            continue
        limit = end + int(separator in {".", "!", "?"})
        for cue in _manual_run([w.key for w in words[start:end]]):
            if quote is None or any(start <= i <= start + cue < j <= limit for i, j in citations):
                return True
        start = end + 1
    return False


def _manual_run(parts):
    if not _RUN.intersection(parts):
        return
    for i, key in enumerate(parts):
        if key not in _MANUAL:
            continue
        # A postposed adverb must modify the launch of the run itself.
        if key in _MANNER and i >= 2 and parts[i - 1] in _RUN:
            verb = i - 2
            if parts[verb] in _DETERMINER:
                verb -= 1
            if verb >= 0 and parts[verb] in _START:
                yield i
                continue
        if i + 1 < len(parts) and parts[i + 1] in {"workflow", "pipeline", "run", "execution"}:
            yield i
            continue
        for j in (i - 1, i + 1):
            if 0 <= j < len(parts) and (parts[j] in _START or parts[j].startswith(
                    ("spoušt", "spušt", "startov", "gestartet", "ausgelöst"))):
                yield i
                break


class Extent(Enum):
    FAILURE = "failure"
    EXHAUSTION = "exhaustion"
    GLOBAL = "all"


@dataclass(frozen=True)
class FailureEvent:
    subject: str
    start: int
    stop: int
    extent: Extent

    def end(self):
        return self.stop


def _event(text, words, start, *, strict):
    """Consume one leading event, leaving the action and all further conditions intact."""
    pos = start

    def take(roles):
        nonlocal pos
        if pos < len(words) and words[pos].key in roles:
            pos += 1
            return True
        return False

    take(_LIMIT)
    concessive = take({"even", "i", "auch"})
    predicate = take(_IF)
    if concessive and not predicate:
        return None
    if not predicate and not take(_EVENT):
        if not take({"in"}):
            return None
        take(_ARTICLE)
        if not take({"event", "case"}) or not take({"of"}):
            return None
    begin = pos
    if predicate or not strict:
        # Keep a disputed or nested predicate for a separate, constrained review.
        while pos < len(words) and words[pos].key not in _EVENT_END:
            key = words[pos].key
            if (not key or not key[0].isalnum() or pos - begin >= 8 or _negative(key)
                    or key in _CONDITION or key in _CONJUNCTION and pos > begin):
                return None
            pos += 1
    else:
        take(_ANY)
    subject = [word.key for word in words[begin:pos]]
    if take(_EXHAUSTION):
        article = take({"aller", "der"})
        if not take(_ATTEMPTS) and article:
            return None
        extent = Extent.EXHAUSTION
    else:
        # A standalone marker requires the right grammatical form. A second
        # reading can accept a wider candidate only after checking its subject.
        endings = _FAILURE if predicate else _ERROR
        if not take(endings if strict else _ERROR | _FAILURE) or strict and predicate and not subject:
            return None
        # An indefinite determiner needs an explicit generic head. A named
        # object or a modifier still requires a matching protected operation.
        universal = (len(subject) == 1 and subject[0] in _ANY or
                     len(subject) == 2 and subject[0] in _ANY | _INDEFINITE and subject[1] in _STEP)
        extent = Extent.GLOBAL if universal else Extent.FAILURE
    separated = take({",", ":"})
    if strict and predicate and not separated:
        return None
    if strict and not separated and pos < len(words) and words[pos].key in _BLOCKED_ACTION:
        return None
    take(_SEQUENCE)
    stop = words[pos].start if pos < len(words) else len(text)
    return FailureEvent(" ".join(subject), words[start].start, stop, extent)


def failure_marker(text):
    words = tokens(text)
    return _event(text, words, 0, strict=True)


def collective_reference(subject, attempts):
    """Return None for ordinary subjects. A plural needs a complete, identified group."""
    parts = subject.split()
    if not (_PLURAL | _DUAL).intersection(parts):
        return None
    if attempts is None or attempts < 2:
        return False
    # A plural pronoun can stand for a group only with an exhaustive
    # quantifier. A dual can also qualify an explicit plural noun.
    pronoun = parts[0] in _PLURAL
    if pronoun:
        parts = parts[1:]
    if not parts:
        return False
    quantifier, *tail = parts
    if quantifier in _DUAL:
        return attempts == 2 and (not tail or not pronoun and len(tail) == 1 and tail[0] in _ATTEMPTS)
    return pronoun and quantifier in _TOTAL and not tail


def coordinated_failure_end(text, sources):
    """Locate a possible action after a list of events, without granting a disposition.

    Only complete nominal alternatives can delimit the list. Adjacent names
    can share the last failure noun. Every name needs a separate occurrence
    in the supplied scope. Never skip over a predicate to reach a later noun.
    """
    words = tokens(text)
    if not words or words[0].key not in _EVENT:
        return None
    known = {w.key for source in sources if not negated(source) for w in tokens(source) if not w.opaque}
    reserved = (_CONDITION | _CONJUNCTION | _EVENT | _EVENT_END | _LIMIT | _ROOT | _PROCEED |
                _ADVANCE | _INDEPENDENT | _HALT | _STOP | _TRANSFER | _STATUS)
    pos = 1

    def take(roles):
        nonlocal pos
        if pos < len(words) and words[pos].key in roles:
            pos += 1
            return True
        return False

    def term():
        nonlocal pos
        if take(_ERROR):
            return True
        if pos == len(words):
            return None
        name = words[pos].key
        if (not name or not name[0].isalpha() or name not in known or name in reserved
                or _negative(name) or success_only(name) or resume_cue(name)):
            return None
        pos += 1
        return take(_ERROR)

    while True:
        complete = term()
        if complete is None:
            return None
        comma = take({","})
        if take(_DISJUNCTION):
            break
        if not comma or not complete:
            return None
    if not term():
        return None
    take({",", ":"})
    if pos == len(words) or not action_prefix(text[words[pos].start:]):
        return None
    return words[pos].start


def independent_scope(text, quote=None):
    """Require the same plural scope for corroboration and direct citations."""
    words = tokens(text)
    if qualified(text) or success_only(text) or not any(w.key in _MULTIPLE for w in words):
        return False
    spans = cited_spans(text, words, quote) if quote is not None else [(0, len(words))]
    return any(w.key in _INDEPENDENT for i, j in spans for w in words[i:j])


def independent_members(sources):
    """Find source-owned member roles outside the handler being reviewed.

    An independent list establishes scope. A distributive modifier must also
    identify the member in that scope. A name in a payload or path, or a
    mere mention elsewhere in the paragraph, cannot ground a reference.
    """
    clauses = tuple(sources)
    if not any(map(independent_scope, clauses)):
        return frozenset()
    members = set()
    for text in clauses:
        if qualified(text) or success_only(text) or failure_marker(text):
            continue
        words = tokens(text)
        # Preserve the full noun group, including modifiers. A prefix cannot
        # stand for a different group that happens to share its first word.
        for i, marker in enumerate(words):
            if marker.key not in _DISTRIBUTIVE:
                continue
            group = []
            for pos in range(i + 1, len(words)):
                word = words[pos]
                if word.key in _MEMBER_BOUNDARY:
                    break
                if not word.key.isalpha() or word.key in _NON_MEMBER:
                    group.clear()
                    break
                group.append(word.key)
            if group:
                members.add(tuple(group))
    return frozenset(members)


def shared_recovery_conflict(text):
    """Unassigned parts of a shared procedure can veto, never grant, recovery."""
    keys = {w.key for w in tokens(text)}
    if "recover" in excluded_outcomes(text) or keys & _TRANSFER or explicit_outcome(text) == "propagate":
        return True
    return resume_cue(text) and (bool(keys & _LIMIT) or success_only(text))


def split_event(text):
    """A second reading may inspect a trailing event or one without a comma."""
    words = tokens(text)
    if event := _event(text, words, 0, strict=False):
        return event.subject, text[event.end():].strip()
    for pos in range(max(1, len(words) - 16), len(words)):
        event = _event(text, words, pos, strict=False)
        if event and not text[event.end():].strip(" .!;"):
            return event.subject, text[:event.start].rstrip(" ,")
    return None, text


def action_prefix(text):
    """A qualified name can introduce an installed action. A preposition cannot."""
    words = tokens(text)
    if not words:
        return False
    head = words[0]
    if head.opaque:
        elements = head.text.split(".")
        return len(elements) == 2 and all(part.isidentifier() for part in elements)
    if head.key in _BLOCKED_ACTION or _negative(head.key) or not head.key[0].isalpha():
        return False
    return len(words) < 2 or not _negative(words[1].key)


def postfix_kind(text):
    """A local follow-up cannot carry a second condition or attach to a different subject."""
    event = failure_marker(text)
    if not event or event.subject or event.extent == Extent.GLOBAL:
        return None
    action = text[event.end():]
    return event.extent.value if action_prefix(action) and not qualified(action) else None


def _predicate(words, pos):
    """A determiner followed by a bare form may introduce data, not an imperative."""
    return not (pos and words[pos - 1].key in _DETERMINER and words[pos].key in _BARE_RESUME)


def resume_cue(text):
    words = tokens(text)
    for i, word in enumerate(words):
        if not _predicate(words, i):
            continue
        key = word.key
        if (key in _PROCEED | _INDEPENDENT or key in {"ignore", "succeed", "ignoruj"}
                or key.startswith(("pokrač", "continú", "reanuda", "weiter"))):
            return True
        if i + 1 < len(words) and key in _ADVANCE and words[i + 1].key in {"on", "fort"}:
            return True
    return False


def excluded_outcomes(text):
    """A denial or a second predicate can veto a decision but cannot grant its opposite."""
    keys = {word.key for word in tokens(text)}
    excluded = set()
    if keys & _HALT:
        excluded.add("recover")
    if qualified(text):
        if (resume_cue(text) or keys & _ADVANCE
                or any(k.startswith(("nepokrač", "nepřejdi", "nepřecházej")) for k in keys)):
            excluded.add("recover")
        if keys & (_TRANSFER | _STOP | _HALT):
            excluded.update(("recover", "propagate"))
    return excluded


def recovery_citation(text, quote, effect, *, members=frozenset()):
    """Validate a positive policy role at the position of the independent citation."""
    if effect == "independent items":
        return quote is not None and independent_scope(text, quote)
    words = tokens(text)
    for i, j in cited_spans(text, words, quote):
        for pos in range(i, j):
            if not _predicate(words, pos) or pos and words[pos - 1].key not in _ROOT:
                continue
            verb = words[pos].key
            if verb not in _PROCEED | _ADVANCE | _PROCESS:
                continue
            # A citation may stop at the verb. Verify every dependent in
            # the original instruction, including any uncited qualification.
            end = pos + 1
            while end < len(words) and words[end].key not in _BOUNDARY - _DETERMINER:
                end += 1
            frame = [w.key for w in words[pos:end]]
            if (verb in _PROCEED or end <= j) and _recovery(frame, reviewed=True, members=members):
                return True
            if end > j:
                continue
            if verb in _PROCESS and pos > i and words[pos - 1].key in _PERSIST and _item_reference(frame[1:]):
                return True
            # A postposed event must be cited in full. An arbitrary delay
            # or prerequisite cannot occupy the failure-event role.
            if verb in _RESUME and len(frame) > 1 and frame[1] in _AFTER and frame[-1] in _EVENT_END:
                event = _event(text, words[:end], pos + 1, strict=False)
                if event and event.end() >= words[end - 1].end:
                    return True
    return False


def _item_reference(args, members=frozenset()):
    """Relative references require a source antecedent. The table owns the record identities and count."""
    if args and args[0] in _ARTICLE:
        args = args[1:]
    if args and args[0] in _RELATIVE:
        return tuple(args[1:]) in members
    return len(args) == 2 and args[0] in _NEXT and args[1].isalpha()


def _recovery(keys, *, reviewed=False, members=frozenset()):
    """Require a complete continuation or movement to the next item."""
    verb, *args = keys
    if verb not in _RESUME and verb not in _ADVANCE:
        return False
    if verb == "fahre":
        if not args or args.pop() != "fort":
            return False
    if not args:
        return verb in (_PROCEED if reviewed else _RESUME) or verb == "fahre"
    if args[0] in _AFTER:
        return len(args) == 2 and args[1] in _HANDLER and verb in _RESUME
    if args[0] == "on" and verb in _ADVANCE:
        args.pop(0)
        if not args:
            return reviewed
    if args[0] in _CONNECTOR:
        # A restore operation can take a recovery resource in this position.
        peers = members if reviewed and verb in _PROCEED - _RESTORE else frozenset()
        return _item_reference(args[1:], peers)
    # A direct object can be additional work. An instrumental complement
    # can instead name the next item without a preposition.
    return verb in _INSTRUMENTAL_RESUME and args[0] in _INSTRUMENTAL_NEXT and _item_reference(args)


def _propagation(keys):
    """Identify what is propagated, or which execution remains failed."""
    error = _ERROR | {"chybu", "chybou"}
    content = [k for k in keys if k not in _ARTICLE | {"overall", "original", "as"}]
    if not content:
        return False
    verb, *args = content
    if verb in error and args and args[0] in _TRANSFER:
        verb, args[0] = args[0], verb
    if verb in _TRANSFER:
        if verb in {"předej", "gib", "wirf"} and (not args or args.pop() not in {"dál", "weiter", "erneut"}):
            return False
        return len(args) == 1 and args[0] in error
    if verb in _STATUS:
        return len(args) == 2 and args[0] in _RUN | {"result"} and args[1] == "failed"
    if verb in _STOP:
        if verb == "brich" and (not args or args.pop() != "ab"):
            return False
        if args and args[0] in _RUN | {"mit"}:
            args.pop(0)
            if verb == "fail":
                return not args
        return len(args) == 1 and args[0] in error
    return False


def _disposition(words):
    if words and words[0].key in _SEQUENCE:
        words = words[1:]
    if not 1 <= len(words) <= 8 or any(word.opaque for word in words):
        return None
    keys = [w.key for w in words]
    if _recovery(keys):
        return "recover"
    if _propagation(keys):
        return "propagate"
    return None


def outcome_span(text):
    """Return the boundary to remove and the disposition of a complete terminal instruction."""
    words = tokens(text)
    if words and words[-1].key == ".":
        words = words[:-1]
    if not words or success_only(text) or any(_negative(w.key) or w.key in _CONDITION for w in words):
        return None
    # Reading just the last imperative could erase an earlier opposing policy.
    # Require the final action to own the effect and reject conflicting ones.
    boundary = start = 0
    effects = set()
    for i, word in enumerate(words):
        if word.key in _BOUNDARY and i + 1 < len(words) and _predicate(words, i + 1):
            if value := _disposition(words[start:i]):
                effects.add(value)
            boundary, start = word.start, i + 1
    terminal = _disposition(words[start:])
    if terminal:
        effects.add(terminal)
    if len(effects) > 1:
        raise ValueError("A single handler cannot both continue and rethrow its failure.")
    return (boundary, terminal) if terminal else None


def explicit_outcome(text):
    span = outcome_span(text)
    return span[1] if span else None
