# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Keep a portable operation's object attached to its own occurrence across repairs."""
from collections import Counter
from dataclasses import dataclass
import json
import re

from operations_profile import GroundedArguments, record


def object_roles(dialogue, name):
    """Return canonical object inputs and their installed spelling alternatives."""
    choice = dialogue.choices[name]
    if choice.selector.get("uses"):
        return {}
    entry = dialogue.capabilities[name]
    roles = entry.get("authoringAliases", {})
    if not roles and entry.get("category") == "communication" and "to" in choice.fields:
        return {"to": []}
    if not roles and len(choice.required) == 1 and entry.get("loweringStrategy") != "approval-gate":
        return {choice.required[0]: []}
    return roles


def identifiers(words):
    """A number alone can be a limit or interval. Never use a substring of a name."""
    return words.quoted | {atom for atom in words.atoms if re.fullmatch(r"[\w]+(?:[-./:@]+\w+)*", atom)
                           and re.search(r"[-_./:@0-9]", atom) and any(c.isalpha() for c in atom)}


def review_object(dialogue, choice, instruction, local, args, ask):
    """Resolve a missing object independently of the model's first field assignment."""
    if choice.selector.get("uses") or dialogue.arguments.context or dialogue.inputs["userAnswers"]:
        return
    name = choice.selector["capability"]
    roles = object_roles(dialogue, name)
    if len(roles) != 1:
        return
    field, = roles
    if field not in choice.fields or field in args or any(alias in args for alias in roles[field]):
        return
    terms = identifiers(local)
    if len(terms) != 1:
        return
    term, = terms
    assigned = [key for key, arg in args.items() if arg == {"quote": term}]
    if (len(assigned) > 1 or any(k in choice.required or k == "channel" for k in assigned)
            or any(arg.get("sourceTerm") == term for arg in args.values())
            or any(re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", instruction, re.I) for k in assigned)):
        return
    entry = dialogue.capabilities[name]
    meaning = ("the recipient of this communication" if entry.get("category") == "communication"
               else "the object of this operation")
    prompt = (f"Does the name identify {meaning}? Read only this instruction. Choose object only for a "
              "directly supplied name. Choose other for channel names, display wording, expected states, "
              "conditions, exclusions, references to earlier work or other inputs. Choose unclear when "
              "the instruction does not establish a single role.")
    focus = {"instruction": instruction, "operation": entry["description"], "input": field, "name": term}
    answer = ask(dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 record({"role": {"enum": ["object", "other", "unclear"]}}), 32, "occurrence object evidence")
    if answer == {"role": "other"}:
        return
    if answer != {"role": "object"} or instruction.count(term) != 1:
        raise ValueError("The source does not establish an unambiguous object for this operation.")
    for key in assigned:
        del args[key]
    args[field] = {"quote": local.resolve({"quote": term})}


@dataclass(frozen=True)
class ResultOrigin:
    occurrence: int | str
    output: str


@dataclass(frozen=True)
class InputBinding:
    """A field of one source call in the structurally checked program."""
    occurrence: int | str
    clause_id: str | None
    field: str
    origin: str | ResultOrigin


def source_bindings(dialogue, aligned, *, by_label=False):
    """Key repeated calls by position. Unique partially ordered calls may move as a unit."""
    identities = [call.label if by_label else i for i, (call, _) in enumerate(aligned)]
    producers = {}
    for index, (_, node) in enumerate(aligned):
        key = node["id"].replace("-", "_")
        if key in producers:
            raise ValueError("Ambiguous source result identifier.")
        producers[key] = index
    counts = Counter(call.label for call, _ in aligned)
    sources = {}
    for call, _ in aligned:
        if call.evidence not in sources:
            sources[call.evidence] = GroundedArguments(
                {"request": {"userText": call.evidence, "context": {}}, "userAnswers": []})
    bindings = set()
    for index, (call, node) in enumerate(aligned):
        source = sources[call.evidence]
        params = node.get("params", {})
        roles = object_roles(dialogue, call.label)
        canonical = {alias: field for field, aliases in roles.items() for alias in aliases}
        for field, value in params.items():
            if not isinstance(value, str) or not value.startswith("ref:"):
                continue
            producer, _, output = value[4:].partition(".")
            position = producers.get(producer)
            if position is None or position >= index:
                raise ValueError("An input needs an earlier source result.")
            bindings.add(InputBinding(identities[index], call.clause_id, canonical.get(field, field),
                                      ResultOrigin(identities[position], output)))
        for field, aliases in roles.items():
            values = [params[key] for key in (field, *aliases) if key in params]
            if not values:
                continue
            value = values[0]
            if any(other != value for other in values):
                raise ValueError("Conflicting names for the same source input.")
            if not isinstance(value, str) or value.startswith("ref:"):
                continue
            if value in source.atoms:
                bindings.add(InputBinding(identities[index], call.clause_id, field, value))
            elif (counts[call.label] > 1 and value not in dialogue.arguments.context.values()
                  and not dialogue.inputs["userAnswers"] and any(
                      sibling.label == call.label and value in sources[sibling.evidence].atoms
                      for sibling, _ in aligned)):
                raise ValueError(f"{call.label}.{field} was copied from a different source occurrence.")
    return frozenset(bindings)
