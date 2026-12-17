# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Keep a portable operation's object attached to its own occurrence across repairs."""
from collections import Counter
import json
import re

from operations_profile import GroundedArguments, record


def object_fields(entry):
    fields = set(entry.get("requiredParams", ())) | set(entry.get("authoringAliases", {}))
    if entry.get("category") == "communication":
        fields.update(("to", "channel"))
    return fields


def standalone(value, flags=0):
    """Keep punctuation at sentence boundaries, exclude longer identifiers and URL segments."""
    return re.compile(r"(?<![\w./@-])" + re.escape(value) + r"(?![\w/@-]|[.:][\w/])", flags)


def supplied_role(dialogue, field, value):
    """An unrelated answer or context entry is never evidence for a new role."""
    for path, item in dialogue.arguments.context.items():
        if path.rsplit("/", 1)[-1] == field and item == value:
            return True
    label = standalone(field, re.I)
    for reply in dialogue.inputs["userAnswers"]:
        answer = reply["answer"].strip()
        if answer == value and label.search(reply.get("question", "")):
            return True
        if label.search(answer) and standalone(value).search(answer):
            return True
    return False


def object_roles(dialogue, name):
    """Select a role for single-object inference. A confirmed call can own more fields."""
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


def occurrence_objects(dialogue, aligned):
    """Index by structural traversal, since a repair can reallocate every generated ID."""
    counts = Counter(call.label for call, _ in aligned)
    sources = {}
    for call, _ in aligned:
        if call.evidence not in sources:
            sources[call.evidence] = GroundedArguments(
                {"request": {"userText": call.evidence, "context": {}}, "userAnswers": []})
    objects = {}
    for index, (call, node) in enumerate(aligned):
        source = sources[call.evidence]
        choice = dialogue.choices[call.label]
        if choice.selector.get("uses"):
            continue
        entry = dialogue.capabilities[call.label]
        params = node.get("params", {})
        # Each required operand and each destination has a separate identity.
        # Leave optional descriptions and localized conditions to role review.
        for field in sorted(object_fields(entry) & choice.fields.keys()):
            spellings = (field, *entry.get("authoringAliases", {}).get(field, ()))
            values = [params[key] for key in spellings if key in params]
            if not values:
                continue
            value = values[0]
            if any(other != value for other in values):
                raise ValueError("Conflicting names for the same source input.")
            if not isinstance(value, str) or value.startswith("ref:"):
                continue
            if source.contains_phrase(value):
                objects[index, field] = value
            elif (counts[call.label] > 1 and any(
                    sibling.label == call.label and sources[sibling.evidence].contains_phrase(value)
                    for sibling, _ in aligned)
                  and not any(supplied_role(dialogue, key, value) for key in spellings)):
                raise ValueError(f"{call.label}.{field} was copied from a different source occurrence.")
    return objects
