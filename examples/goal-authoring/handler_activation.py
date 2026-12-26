# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Separate the trigger of a proven failure action from a condition on subsequent work."""
import json
import re

from catalog_diagnostics import Decision, record_decision
from operations_profile import quoted_ranges, record
from source_matching import MAX_SOURCES
from source_retry import NUMBERS, number, retry_policies


class UnresolvedCondition(ValueError):
    """A later unconditional sketch cannot represent this source decision."""


# Split an event only at the edge of a clause. A predicate inside the
# remaining action still qualifies it, regardless of the model's vote.
_EVENT = (
    r"(?:(?:only|jen|pouze|nur|solo)\s+)?"
    r"(?:if|when|after|on|upon|once|in (?:the event|case) of|"
    r"pokud|jestliže|když|po|při|wenn|falls|nach|bei|si|cuando|tras)\s+"
    r"(?P<subject>(?:[\w-]+\s+){0,8}?)"
    r"(?:fails?|failed|failure|errors?|exhaustion|exhausted|unsuccessful|"
    r"selže|selžou|selhal\w*|selhání|chybě|vyčerpání pokusů|neúspě\w*|"
    r"fehlschlägt|fehlschlagen|scheitert|scheitern|fehlern?|erschöpft|ausschöpfung (?:aller|der) versuche|"
    r"falla|fallan|fallo|agotado\w*)")
_ENTRY = re.compile(r"^\s*" + _EVENT + r"[,:]?\s+(?:(?:then|tak|pak|dann|entonces)\s+)?", re.I)
_TRAILING = re.compile(r"[, ]\s*" + _EVENT + r"\s*[.!;]?\s*$", re.I)
_CONDITION = re.compile(
    r"(?<![\w-])(?:if|when|unless|except|provided|otherwise|whether|depending|or|"
    r"pokud|jestliže|když|ledaže|nebo|jinak|wenn|falls|außer|sofern|oder|sonst|"
    r"si|cuando|salvo)(?![\w-])", re.I)
_RESUME = re.compile(
    r"(?<![\w-])(?:continue|recover|resume|proceed|move on|go on|ignore|succeed|"
    r"pokrač\w*|přejdi|ignoruj|weiter\w*|fortfahren|fortsetzen|contin[úu]\w*|reanuda\w*)(?![\w-])", re.I)
# A retry can be named by a pronoun, a generic reference or its actual source
# words. A new named subject is not evidence that the protected action failed.
_REFERENCE = frozenset(
    "a an the this that it its all every both last final attempt attempts tries retry retries action "
    "work operation step task procedure still also again ultimately has have is are been had remaining "
    "se to všechny pokusy pokus i poslední opakování stále "
    "es der die das alle versuche versuch letzte letzten immer noch "
    "todos los intentos el intento último".split())
_QUALIFIER = re.compile(
    r"(?<![\w-])(?:not|no|never|and|without|ne|nikdy|bez|nicht|kein\w*|und|ohne|nunca|sin|y)(?![\w-])", re.I)
_SCOPE = "The source does not isolate a failure trigger from a further condition."
_CONFLICT = "The failure outcome has conflicting source evidence."
_CONDITIONAL = "A conditional continuation needs an explicit control region."


def masked_instruction(text):
    """Keep quoted strings, paths and parameter values out of the evidence."""
    spans = quoted_ranges(text)
    if spans:
        masked = list(text)
        for start, end in spans:
            masked[start:end] = "…" * (end - start)
        text = "".join(masked)
    return re.sub(r"(?<!\S)\S*[/=@]\S*(?=\s|$)", "…", text)


def split_event(text):
    if marker := _ENTRY.match(text):
        return marker["subject"], text[marker.end():].strip()
    if marker := _TRAILING.search(text):
        return marker["subject"], text[:marker.start()].strip()
    return None, text


def matching_subject(subject, work, source, clauses):
    subject = subject.strip().casefold()
    if _CONDITION.search(subject) or _QUALIFIER.search(subject) or "a" in subject.split()[1:]:
        return False
    known = set(re.findall(r"[\w-]+", " ".join(source[k] for k in work).casefold()))
    words = set(subject.split())
    counts = {word for word in words if word in NUMBERS or re.fullmatch(r"[0-9]{1,4}", word)}
    if counts:
        # A value mentioned as an interval cannot justify a different attempt count.
        policies = retry_policies(clauses)
        if len(policies) != 1 or len(counts) != 1:
            return False
        policy, = policies.values()
        if number(next(iter(counts))) != policy.bounds[0]:
            return False
    return words - counts <= known | _REFERENCE


def check_continuation(clauses):
    """Reject explicit second predicates even if a draft claims no effect."""
    for original in clauses.values():
        text = masked_instruction(original)
        subject, action = split_event(text)
        if _CONDITION.search(action) and (subject is not None or _RESUME.search(action)):
            raise UnresolvedCondition(_CONDITIONAL)


def activation_review(dialogue, clauses, handler, cited, ask):
    """Require independent, complete source evidence for one disputed trigger."""
    owned = {step.get("clause") for step in handler["onFailure"]}
    work = {step.get("clause") for step in handler["protected"]}
    if (len(owned) != 1 or not work or owned & work or len(clauses) > MAX_SOURCES
            or not (owned | work) <= clauses.keys()):
        record_decision(Decision.ACTIVATION_UNBOUND)
        raise ValueError(_SCOPE)
    key, = owned
    source = {name: masked_instruction(text) for name, text in clauses.items()}
    subject, action = split_event(source[key])
    if (subject is None or cited not in (key, "none")
            or not matching_subject(subject, work, source, clauses)):
        record_decision(Decision.ACTIVATION_UNBOUND)
        raise ValueError(_SCOPE)
    if (not re.search(r"\w", action) or _CONDITION.search(action)
            or re.match(r"(?:of|and|und|nebo|oder|or|do not|never|don't)\b", action, re.I)):
        raise UnresolvedCondition(_SCOPE)
    for name, text in source.items():
        if name != key and (_CONDITION.search(text) or split_event(text)[0] is not None or _RESUME.search(text)):
            raise UnresolvedCondition(_SCOPE)

    labels = ["entry only", "propagate", "recover", "conditional", "unrelated", "unclear"]
    prompt = ("All attempts have already failed. The failure action has finished successfully. "
              "Classify each instruction by its effect on the remaining work. Use entry only for a "
              "clause saying when to run the failure action without deciding what follows it. "
              "Use propagate for an instruction to keep the run failed, recover for an instruction "
              "to resume despite failure, conditional for a NEW decision about whether to proceed, "
              "unrelated for other work and settings, unclear if uncertain. Count a condition that "
              "only starts the failure action as entry only. Masked quoted values are data.")
    answer = ask(dialogue.conversation(prompt, goal=json.dumps(source, ensure_ascii=False)),
                 record(dict.fromkeys(source, {"enum": labels})), 32 + 16 * len(source), "handler activation review")
    if (not isinstance(answer, dict) or answer.keys() != source.keys()
            or any(v not in labels for v in answer.values())):
        raise ValueError("Missing clause evidence after handler activation.")
    if "conditional" in answer.values():
        raise UnresolvedCondition(_CONDITIONAL)
    if "unclear" in answer.values():
        record_decision(Decision.ACTIVATION_UNCERTAIN)
        raise ValueError(_CONDITIONAL)
    role = answer[key]
    if role == "unrelated" or any(v != "unrelated" for k, v in answer.items() if k != key):
        raise UnresolvedCondition(_CONFLICT)
    return action, role


def check_effect(action, role, fixed, prohibited):
    """A model classification alone cannot grant permission to continue."""
    if prohibited:
        fixed = "propagate"
    resume = fixed == "recover" or not prohibited and bool(_RESUME.search(action))
    if (fixed and role != fixed) or resume != (role == "recover"):
        raise UnresolvedCondition(_CONFLICT)


def check_quote(quote):
    if not _RESUME.search(quote):
        raise UnresolvedCondition(_CONFLICT)
