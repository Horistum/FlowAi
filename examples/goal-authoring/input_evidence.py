# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Resolve missing inputs from the local source and its visible, typed results."""
from dataclasses import dataclass
import json
import re

from catalog_diagnostics import Decision, record_decision
from operations_profile import GroundedArguments, record
from source_identity import field_ids, identifiers
from source_matching import MAX_SOURCES, covers_required


@dataclass(frozen=True)
class Candidate:
    kind: str
    source: str
    eligible: tuple[str, ...]

    @property
    def argument(self):
        return {self.kind: self.source}


def unassigned_terms(local, args, *, scalars=()):
    """Keep quoted compounds intact and distinct identifiers independent."""
    occupied = {value.get("quote", value.get("sourceTerm")) for value in args.values()} - {None}
    for phrase in occupied - local.quoted:
        if len(phrase.split()) > 1:
            parts = GroundedArguments({"request": {"userText": phrase, "context": {}}, "userAnswers": []})
            occupied.update(parts.atoms - {phrase})
    return sorted(word for word in (identifiers(local) | set(scalars)) - occupied
                  if len(word) <= 2048 and local.independent_literal(word))


def scalar_inputs(slot, required, local):
    """Offer bare booleans and numbers only beside a declared, typed input label.

    Unlabelled quantities can be retry or scheduling limits. A separator must
    leave the scalar a complete source token. Splitting a token such as
    "version:42" can convert an identifier into a number. The ordinary literal
    validator still checks representation, precision and installed types.
    """
    fields = [name for name in slot.choice.fields if name in required
              and slot.choice.fields[name] in ("boolean", "number")]
    values = {}
    for name in fields:
        label = r"(?<![\w.-])" + re.escape(name) + r"(?:\s*[:=])?\s+(\S+)"
        for match in re.finditer(label, slot.evidence):
            if any(start <= match.start() < end for start, end in local.quoted_ranges[0]):
                continue
            term = match[1].rstrip(".,;:!?)]}")
            if term in local.atoms:
                values.setdefault(term, set()).add(name)
    return values


def candidates(plan, slot, args, local, outputs, required, fields):
    """Only unoccupied, compatible sources enter the inverse question."""
    choice = slot.choice
    scalars = scalar_inputs(slot, required, local)
    for term in unassigned_terms(local, args, scalars=scalars):
        if term in choice.fields and term not in local.quoted:
            continue  # An installed label containing digits is not itself a supplied ID.
        eligible = []
        for field in fields:
            if term in scalars and field not in scalars[term]:
                continue
            try:
                plan.dialogue.argument_value(choice, field, {"quote": term})
            except ValueError:
                continue
            eligible.append(field)
        if eligible:
            yield Candidate("quote", term, tuple(eligible))
    visible = {field: set(plan.sources(slot, field)) for field in fields if field in required}
    for ref in outputs:
        if {"from": ref} in args.values():
            continue
        eligible = tuple(field for field in visible if ref in visible[field])
        if eligible:
            yield Candidate("from", ref, eligible)


def recover_required_inputs(plan, slot, args, local, outputs, ask):
    """Review one incomplete signature without changing any accepted field.

    The caller supplies only the outputs still eligible after prior source
    decisions. Opaque keys keep installed field names separate from decisions.
    """
    choice = slot.choice
    if any("quote" in value and not local.independent_literal(value["quote"]) for value in args.values()):
        record_decision(Decision.INPUT_CONFLICT)
        raise ValueError("A quoted operand cannot supply another input from only part of its wording.")
    required = set(choice.required) - args.keys()
    if not required:
        return {}
    if len(required) > MAX_SOURCES:
        record_decision(Decision.INPUT_INFEASIBLE)
        return {}
    dialogue = plan.dialogue
    fields = {name: key for key, name in field_ids(choice.fields).items() if name not in args}
    inventory = {}
    for i, candidate in enumerate(candidates(plan, slot, args, local, outputs, required, fields), 1):
        if i > MAX_SOURCES:
            record_decision(Decision.INPUT_INFEASIBLE)
            return {}
        inventory[f"v{i}"] = candidate
    if not covers_required({name: [key for key, row in inventory.items() if name in row.eligible]
                            for name in required}):
        record_decision(Decision.INPUT_INFEASIBLE)
        return {}
    inputs = {key: name for name, key in fields.items()}
    choices = {key: {**candidate.argument,
                     **(outputs[candidate.source] if candidate.kind == "from" else {}),
                     "eligible": [fields[name] for name in candidate.eligible]}
               for key, candidate in inventory.items()}
    focus = {"instruction": slot.evidence, "operation": choice.selector, "alreadyAssigned": args,
             "definition": dialogue.capabilities[choice.selector["capability"]]["description"],
             "inputs": {key: {"name": name, "type": choice.fields[name], "required": name in required}
                        for key, name in inputs.items()},
             "candidates": choices}
    prompt = ("Which missing input does each candidate supply in this instruction? Return each candidate ID "
              "mapped to its eligible input ID only if the instruction explicitly supplies that literal or "
              "requests that producer's data. Ordering and references to prior work alone do not consume data. "
              "Use unused for exclusions, timing, background and unrelated values. Use unclear for ambiguous "
              "roles or competing alternatives. Do not assign by elimination or reuse already assigned values.")
    schema = record({key: {"enum": [*row["eligible"], "unused", "unclear"]} for key, row in choices.items()})
    limit = 32 if len(choice.required) == len(choices) == 1 else 32 + 12 * len(choices)
    reply = ask(dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                schema, limit, "omitted input evidence")
    if not isinstance(reply, dict) or reply.keys() != inventory.keys():
        record_decision(Decision.INPUT_UNSUPPORTED)
        raise ValueError("Incomplete source decisions about omitted inputs.")
    additions = {}
    for key, role in reply.items():
        if role == "unused":
            continue
        if role == "unclear":
            record_decision(Decision.INPUT_AMBIGUOUS)
            raise ValueError("An omitted input has no unambiguous source.")
        if not isinstance(role, str) or role not in choices[key]["eligible"]:
            record_decision(Decision.INPUT_UNSUPPORTED)
            raise ValueError("Invalid source decision about an omitted input.")
        if inputs[role] in additions:
            record_decision(Decision.INPUT_CONFLICT)
            raise ValueError("An omitted input has no unambiguous source.")
        additions[inputs[role]] = inventory[key].argument
    if not required <= additions.keys():
        record_decision(Decision.INPUT_UNSUPPORTED)
        raise ValueError("An omitted input has no source-supported assignment.")
    record_decision(Decision.INPUT_RECOVERED)
    return additions
