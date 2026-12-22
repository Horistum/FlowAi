# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Keep source arguments attached to their own occurrences across repairs."""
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


def bare_identifier(instruction):
    parts = instruction.strip().rstrip(".!?;").split()
    if len(parts) != 2 or not parts[0].isalpha():
        return None
    identifier = parts[1].strip('"‘’„“”«»' + "'" + chr(96))
    return identifier if re.fullmatch(r"[\w]+(?:[-_./:@][\w]+)+", identifier) else None


def direct_operand(draft, name, instruction):
    """Recognize the narrow command form 'verb identifier' after source alignment."""
    return _direct_operand(draft.dialogue, draft.choices.get(name), name, instruction)


def _direct_operand(dialogue, choice, name, instruction):
    if choice is None or choice.selector.get("uses"):
        return None
    primary = object_roles(dialogue, name)
    if len(primary) != 1:
        return None
    field, = primary
    if field not in choice.fields:
        return None
    identifier = bare_identifier(instruction)
    if not identifier or identifier not in dialogue.arguments.atoms:
        return None
    return field, identifier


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
class SourceOccurrence:
    """The nth use of one catalog selector in the verified source structure."""
    label: str
    ordinal: int


@dataclass(frozen=True)
class ResultOrigin:
    occurrence: SourceOccurrence
    output: str


@dataclass(frozen=True)
class InputBinding:
    """A field of one source call in the structurally checked program."""
    occurrence: SourceOccurrence
    clause_id: str | None
    field: str
    origin: str | ResultOrigin
    local: bool = True
    direct: bool = False

    @property
    def slot(self):
        return self.occurrence, self.clause_id, self.field


class BindingReview:
    """Retain verified inputs and require actual corrections to disputed assignments."""

    def __init__(self):
        self.pinned = frozenset()
        self.added = frozenset()
        self.disputes = []

    def discard_unreviewed(self):
        """An invalid review cannot establish or revoke any assignment."""
        self.pinned -= self.added
        self.added = frozenset()

    def dispute(self, review):
        # A clause verdict cannot identify a particular field or grant authority
        # to replace an input verified earlier. Preserve independent direct evidence.
        for key, row in review.items():
            verdict = row["verdict"]
            if verdict not in ("wrong operand or result", "extra operation or argument",
                               "changed display text", "used excluded resource"):
                continue
            disputed = frozenset(b for b in self.added if b.clause_id == key and not b.direct)
            if disputed:
                self.pinned -= disputed
                self.disputes.append((disputed, verdict == "extra operation or argument"))
        self.added = frozenset()

    def check(self, current):
        # Use the occurrence, canonical field and producer position, never a
        # generated node ID. Revisiting an earlier rejection is not a correction.
        if not self.pinned <= current:
            raise ValueError("A repair cannot discard or replace a source-bound input or result.")
        slots = {binding.slot: binding for binding in current}
        for disputed, removable in self.disputes:
            if disputed <= current:
                raise ValueError("Correct the disputed source inputs before resubmitting the workflow.")
            for binding in disputed - current:
                replacement = slots.get(binding.slot)
                if replacement is None and removable:
                    continue
                if replacement is None or not replacement.local:
                    raise ValueError("A corrected input needs its own source clause or a visible result.")
        self.added = current - self.pinned
        self.pinned = current


def literal_identity(value):
    """Preserve nested scalar types and ignore the order of object keys."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def source_bindings(dialogue, aligned):
    """A movable group has unique selectors. Repetitions in other arms keep their own ordinal."""
    identities = []
    counts = Counter()
    producers = {}
    for index, (call, node) in enumerate(aligned):
        counts[call.label] += 1
        identities.append(SourceOccurrence(call.label, counts[call.label]))
        key = node["id"].replace("-", "_")
        if key in producers:
            raise ValueError("Ambiguous source result identifier.")
        producers[key] = index
    sources = {}
    for call, _ in aligned:
        if call.evidence not in sources:
            sources[call.evidence] = GroundedArguments(
                {"request": {"userText": call.evidence, "context": {}}, "userAnswers": []})
    bindings = set()
    for index, (call, node) in enumerate(aligned):
        source = sources[call.evidence]
        params = node.get("params", {})
        choice = dialogue.choices[call.label]
        roles = object_roles(dialogue, call.label)
        canonical = {alias: field for field, aliases in roles.items() for alias in aliases}
        direct = None
        if not dialogue.arguments.context and not dialogue.inputs["userAnswers"]:
            direct = _direct_operand(dialogue, choice, call.label, call.evidence)
        assigned = {}
        for name, value in params.items():
            if name == "system" and choice.selector.get("uses"):
                continue  # Generated system IDs do not identify a source input.
            field = canonical.get(name, name)
            if field in assigned and literal_identity(assigned[field]) != literal_identity(value):
                raise ValueError("Conflicting names for the same source input.")
            assigned[field] = value
        for field, value in assigned.items():
            key = identities[index], call.clause_id, field
            fixed = direct is not None and field == direct[0]
            if fixed and value != direct[1]:
                raise ValueError(f"{call.label}.{field} contradicts its direct source operand.")
            if isinstance(value, str) and value.startswith("ref:"):
                producer, _, output = value[4:].partition(".")
                position = producers.get(producer)
                if position is None or position >= index:
                    raise ValueError("An input needs an earlier source result.")
                bindings.add(InputBinding(*key, ResultOrigin(identities[position], output)))
                continue
            literal = literal_identity(value)
            local = source.contains_phrase(value if isinstance(value, str) else literal)
            if (not local and field in roles and counts[call.label] > 1 and isinstance(value, str)
                    and value not in dialogue.arguments.context.values() and not dialogue.inputs["userAnswers"]
                    and any(sibling.label == call.label and value in sources[sibling.evidence].atoms
                            for sibling, _ in aligned)):
                raise ValueError(f"{call.label}.{field} was copied from a different source occurrence.")
            bindings.add(InputBinding(*key, literal, local, fixed))
    return frozenset(bindings)
