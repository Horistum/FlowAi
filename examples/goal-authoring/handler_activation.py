# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Separate the trigger of a proven failure action from a condition on subsequent work."""
import json
import re

from catalog_diagnostics import Decision, record_decision
from control_evidence import action_prefix, collective_reference, conditional, negated, resume_cue, split_event
from operations_profile import record
from source_matching import MAX_SOURCES
from source_retry import NUMBERS, number, retry_policies
from source_words import tokens


class UnresolvedCondition(ValueError):
    """A later unconditional sketch cannot represent this source decision."""


# A retry can be named by a pronoun, a generic reference or its actual source
# words. A new named subject is not evidence that the protected action failed.
_REFERENCE = {
    "a", "an", "the", "this", "that", "it", "its", "all", "every", "last", "final", "attempt", "attempts",
    "tries", "retry", "retries", "action", "work", "operation", "step", "task", "procedure", "still", "also", "again",
    "ultimately", "has", "have", "is", "are", "been", "had", "remaining", "se", "to", "všechny", "pokusy", "pokus",
    "i", "poslední", "opakování", "stále", "es", "der", "die", "das", "alle", "versuche", "versuch", "letzte",
    "letzten", "immer", "noch", "todos", "los", "intentos", "el", "intento", "último",
}
_SCOPE = "The source does not isolate a failure trigger from a further condition."
_CONFLICT = "The failure outcome has conflicting source evidence."
_CONDITIONAL = "A conditional continuation needs an explicit control region."


def masked_instruction(text):
    """Keep quoted strings, paths and parameter values out of the evidence."""
    masked = list(text)
    for word in tokens(text):
        if word.opaque:
            masked[word.start:word.end] = "…" * (word.end - word.start)
    return "".join(masked)


def matching_subject(subject, work, source, clauses, *, attempts=None):
    subject = subject.strip().casefold()
    if conditional(subject) or negated(subject):
        return False
    collective = collective_reference(subject, attempts)
    if collective is not None:
        return collective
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
        if conditional(action) and (subject is not None or resume_cue(action)):
            raise UnresolvedCondition(_CONDITIONAL)


def activation_review(dialogue, clauses, handler, cited, ask, *, attempts=None):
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
            or not matching_subject(subject, work, source, clauses, attempts=attempts)):
        record_decision(Decision.ACTIVATION_UNBOUND)
        raise ValueError(_SCOPE)
    if conditional(action) or not action_prefix(action):
        raise UnresolvedCondition(_SCOPE)
    for name, text in source.items():
        if name != key and (conditional(text) or split_event(text)[0] is not None or resume_cue(text)):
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
    resume = fixed == "recover" or not prohibited and bool(resume_cue(action))
    if (fixed and role != fixed) or resume != (role == "recover"):
        raise UnresolvedCondition(_CONFLICT)
