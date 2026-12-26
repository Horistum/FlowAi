# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Read named Boolean decisions into the shared operation tree, before assigning step IDs."""
from dataclasses import dataclass
import json
import re

from catalog_diagnostics import Decision, record_decision
from operation_graph import Branch, Call, Region
from operations_profile import record
from control_evidence import Extent, failure_marker, outcome_span
from source_http import relative_request
from source_quantities import quantities
from source_retry import retry_policies
from source_words import tokens
from staged_profile import SourceLiteral


_CONDITION = {"if", "pokud", "jestliže", "wenn", "falls"}
_ALTERNATIVE = {"otherwise", "else", "jinak", "sonst", "andernfalls"}
_ORDER = {"then", "potom", "pak", "dann"}
_TRUE = {"true", "pravda", "wahr"}
_FALSE = {"false", "nepravda", "falsch"}
_COPULA = {"is", "je", "=", "ist"}
_INPUT = {"input", "vstup", "eingabe"}


def _decision(words):
    """Recognize only a complete Boolean header. Other predicates need a fuller reading."""
    if not words or words[0].key not in _CONDITION:
        return None
    stop = next((i for i, word in enumerate(words[:7]) if word.key in {",", ":", "："}), None)
    if stop is None:
        return None
    parts = list(words[1:stop])
    if len(parts) >= 3 and parts[0].key in _INPUT and parts[1].key not in _COPULA:
        parts.pop(0)
    if len(parts) == 3:
        if parts[1].key in _COPULA:
            parts.pop(1)
        elif parts[-1].key in _COPULA:
            parts.pop()
    if (len(parts) != 2 or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", parts[0].text)
            or parts[1].key not in _TRUE | _FALSE):
        return None
    if parts[0].key in {"true", "false", "null", "not"}:
        raise ValueError("The condition must identify an input.")
    return parts[0].text, parts[1].key in _TRUE, stop + 1


def _instructions(text, words, start):
    """Split only at unquoted boundaries. Keep the original argument text and case."""
    for i in range(start, len(words)):
        key = words[i].key
        other = i + 1 < len(words) and words[i + 1].key in _ALTERNATIVE
        if key in {".", ";"} or key in _ORDER or key == "," and other:
            end = i - 1 if key in _ORDER and i > start and words[i - 1].key in {"and", "a", "und"} else i
            if end == start:
                raise ValueError("Missing action at a control boundary.")
            yield text[words[start].start:words[end - 1].end]
            start = i + 1
    if start == len(words):
        raise ValueError("Missing action in a control arm.")
    yield text[words[start].start:words[-1].end]


ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=([\w./:@~-]+)")
SINGLE = re.compile(r"[\w./:@~-]+")


@dataclass(frozen=True)
class Instruction:
    text: str
    retry: tuple | None


def _instruction(text):
    """Remove only complete local policies. Never attach a bound from an adjacent operation."""
    policy = None
    amounts = quantities(text)
    if amounts.counts or amounts.delays:
        source = retry_policies({"local": text}).get("retry_local")
        if not source:
            record_decision(Decision.RETRY_CONFLICT)
            raise ValueError("A local retry needs one unambiguous total and interval.")
        policy = source.bounds
        text = source.instruction()
    words = tokens(text)
    if len(words) > 2 and words[-1].key in {"once", "jednou", "einmal"}:
        if policy:
            record_decision(Decision.RETRY_CONFLICT)
            raise ValueError("An explicit single attempt cannot also have a retry policy.")
        text = text[:words[-1].start].rstrip()
    if not text:
        raise ValueError("Missing action in a control arm.")
    return Instruction(text, policy)


def _options(dialogue, text):
    """Candidate labels come only from the active inventory. Values stay with the original occurrence."""
    verb, *tokens = text.split()
    if not tokens or not re.fullmatch(r"[\w.-]+", verb):
        return {}
    named = {}
    for token in tokens:
        match = ASSIGNMENT.fullmatch(token)
        if not match:
            break
        key, value = match.groups()
        if key in named:
            raise ValueError("Repeated input in one instruction.")
        named[key] = value
    unary = len(tokens) == 1 and SINGLE.fullmatch(tokens[0])
    options = {}
    for label, choice in dialogue.choices.items():
        uses = choice.selector.get("uses")
        if not uses or ("." in verb and uses != verb):
            continue
        # A value fitting a parameter's type says nothing about the requested action.
        # Only a named action or a complete protocol signature may supply the verb.
        named_action = verb.casefold() in (uses.casefold(), uses.rpartition(".")[2].casefold())
        if named_action and len(named) == len(tokens):
            values = named
        elif unary:
            values = relative_request(verb, tokens[0], choice.fields)
            if values is None and named_action and len(choice.required) == 1:
                values = {choice.required[0]: tokens[0]}
        else:
            continue
        if not values or not set(choice.required) <= values.keys() <= choice.fields.keys():
            continue
        args = {k: SourceLiteral(v) for k, v in values.items()}
        try:
            for field, argument in args.items():
                dialogue.argument_value(choice, field, argument)
        except ValueError:
            continue
        options[label] = args
    return options


def guarded_program(dialogue, ask):
    """Consume whole source clauses in order, or leave other kinds of request to the existing reader."""
    request = dialogue.inputs["request"]
    if request.get("context") or dialogue.inputs["userAnswers"]:
        return None
    text = request["userText"].strip().removesuffix(".")
    words = tokens(text)
    header = _decision(words)
    if not header:
        return None
    name, positive, start = header
    arms = {"then": []}
    arm = "then"
    disposition = None
    parts = list(_instructions(text, words, start))
    for index, clause in enumerate(parts):
        first = tokens(clause)[0]
        if first.key in _ALTERNATIVE:
            if arm != "then" or not arms[arm]:
                raise ValueError("A Boolean alternative must follow its true arm.")
            arm = "otherwise"
            arms[arm] = []
            clause = clause[first.end:].lstrip(" ,:")
        elif match := failure_marker(clause):
            if arm == "handler" or not arms[arm]:
                raise ValueError("Ambiguous failure ownership.")
            # The emitted region protects the whole branch. A named event needs
            # a narrower owner, and exhaustion must hold on every failure edge.
            if match.subject and match.extent != Extent.GLOBAL:
                raise ValueError("This failure names a subject outside the branch-wide handler.")
            if match.extent == Extent.EXHAUSTION and any(
                    not item.retry for path in arms.values() for item in path):
                raise ValueError("Not every protected operation exhausts an explicit retry policy.")
            arm = "handler"
            arms[arm] = []
            clause = clause[match.end():]
        if arm == "handler" and index == len(parts) - 1:
            if outcome := outcome_span(clause):
                cut, disposition = outcome
                clause = clause[:cut].strip()
                if not clause and arms[arm]:
                    continue
        arms[arm].append(_instruction(clause.strip()))
    if "handler" in arms and not disposition:
        raise ValueError("Specify whether to continue or propagate the failure after handling it.")
    if not positive:
        if not arms.get("otherwise"):
            raise ValueError("A negative predicate requires both alternatives.")
        arms["then"], arms["otherwise"] = arms["otherwise"], arms["then"]

    # A single constrained inference selects operations. It cannot change controls, arguments or counts.
    choices, evidence = {}, {}
    for role, instructions in arms.items():
        for i, item in enumerate(instructions):
            key = f"{role}{i + 1}"
            candidates = _options(dialogue, item.text)
            if not candidates:
                raise ValueError("No complete installed signature for a guarded operation.")
            choices[key] = candidates
            evidence[key] = {"instruction": item.text, "alternatives": {
                label: {k: v.value for k, v in args.items()} for label, args in candidates.items()}}
    schema = record({k: {"enum": [*options, "unsupported"]} for k, options in choices.items()})
    guide = {label: dialogue.choices[label].row() for options in choices.values() for label in options}
    prompt = ("Select the installed action matching each instruction and its supplied parameters. "
              "Use unsupported if the requested operation or a required detail is missing. "
              "No new arguments, schedules or controls are allowed.\n" +
              json.dumps({"catalog": guide, "operations": evidence}, ensure_ascii=False))
    selection = ask(dialogue.conversation(prompt), schema, 32 + 36 * len(choices), "guarded operation selection")
    if not isinstance(selection, dict) or selection.keys() != choices.keys():
        raise ValueError("Missing or additional guarded operation.")

    def materialize(role):
        group = []
        for i, item in enumerate(arms.get(role, ())):
            key = f"{role}{i + 1}"
            label = selection[key]
            if not isinstance(label, str) or label not in choices[key]:
                raise ValueError("The installed inventory cannot satisfy a guarded operation.")
            call = Call(label, arguments=choices[key][label])
            group.append(Region((call,), retry=item.retry) if item.retry else call)
        return tuple(group)

    branch = Branch(name, materialize("then"), materialize("otherwise"))
    program = (Region((branch,), materialize("handler"), disposition),) if disposition else (branch,)
    return program, [dict(name=name, type="boolean", required=True)]
