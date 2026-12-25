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
from source_control_review import FAILURE, OUTCOME, explicit_outcome
from source_http import relative_request
from source_retry import BOUND, INTERVAL, policy_text, retry_policies
from staged_profile import SourceLiteral


# A source input must be named explicitly. Returned values and arbitrary predicates use the general reader.
GUARD = re.compile(
    r"(?:if|pokud|jestliže|wenn|falls)\s+(?:input\s+|vstup\s+|eingabe\s+)?"
    r"(?P<name>[A-Za-z_][A-Za-z_0-9]{0,63})\s+"
    r"(?:(?:is|je|=)\s+)?(?P<value>true|false|pravda|nepravda|wahr|falsch)(?:\s+ist)?\s*[,：:]\s*", re.I)
OTHER = re.compile(r"(?:otherwise|else|jinak|sonst|andernfalls)\b[,:]?\s*", re.I)
SEPARATOR = re.compile(r"(?:[.;]\s+|\s+(?:and then|then|potom|pak|dann)\s+|,\s+(?=otherwise\b|else\b|jinak\b|sonst\b))", re.I)
ASSIGNMENT = re.compile(r"([A-Za-z_]\w*)=([\w./:@~-]+)")
SINGLE = re.compile(r"[\w./:@~-]+")


@dataclass(frozen=True)
class Instruction:
    text: str
    retry: tuple | None


def _instruction(text):
    """Remove only complete local policies. Never attach a bound from an adjacent operation."""
    policy = None
    unquoted = policy_text(text)
    if BOUND.search(unquoted) or INTERVAL.search(unquoted):
        source = retry_policies({"local": text}).get("retry_local")
        if not source:
            record_decision(Decision.RETRY_AMBIGUOUS)
            raise ValueError("A local retry needs one unambiguous total and interval.")
        policy = source.bounds
        text = source.instruction()
    text = re.sub(r"\s+(?:once|jednou|einmal)$", "", text, flags=re.I)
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
    guard = GUARD.match(text)
    if not guard:
        return None
    name = guard["name"]
    if name in ("true", "false", "null", "not"):
        raise ValueError("The condition must identify an input.")
    arms = {"then": []}
    arm = "then"
    disposition = None
    parts = SEPARATOR.split(text[guard.end():])
    for index, clause in enumerate(parts):
        if match := OTHER.match(clause):
            if arm != "then" or not arms[arm]:
                raise ValueError("A Boolean alternative must follow its true arm.")
            arm = "otherwise"
            arms[arm] = []
            clause = clause[match.end():]
        elif match := FAILURE.match(clause):
            if arm == "handler" or not arms[arm]:
                raise ValueError("Ambiguous failure ownership.")
            arm = "handler"
            arms[arm] = []
            clause = clause[match.end():]
        if arm == "handler" and index == len(parts) - 1:
            outcome = OUTCOME.search(clause)
            if outcome:
                disposition = explicit_outcome(clause)
                clause = clause[:outcome.start()].strip()
                if not clause and arms[arm]:
                    continue
        arms[arm].append(_instruction(clause.strip()))
    if "handler" in arms and not disposition:
        raise ValueError("Specify whether to continue or propagate the failure after handling it.")
    if guard["value"].casefold() in ("false", "nepravda", "falsch"):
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
