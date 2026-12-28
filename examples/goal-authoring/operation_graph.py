# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""One ordered, scoped operation tree for source evidence and pre-bound arguments.

OperationFields owns ID allocation, predecessor and data edges, signatures, control
limits and visibility. Source decoders supply facts, never generate executable text.
"""
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from anchored_arguments import bind_anchored_arguments
from operations_profile import JoinedOutput
from record_integrity import occurrences
from staged_profile import MAX_DEPTH, MAX_STATEMENTS, OperationFields, SourceOutput
from source_actions import requested_actions
from source_identity import literal_identity, source_bindings


@dataclass(frozen=True)
class Call:
    label: str
    evidence: str = ""
    arguments: dict | None = None
    system: dict | None = None
    clause_id: str | None = None


Selector = tuple[str, str | None]


@dataclass(frozen=True)
class SourceOrder:
    """One occurrence per catalog selector, with only the proven order relations."""
    sources: Mapping[Selector, Call]
    pairs: frozenset[tuple[Selector, Selector]]

    @classmethod
    def from_calls(cls, dialogue, calls, edges):
        keys = []
        sources = {}
        for call in calls:
            selector = dialogue.choices[call.label].selector
            key = selector["capability"], selector.get("uses")
            if key in sources:
                raise ValueError("An ordered source operation requires one unambiguous occurrence.")
            sources[key] = call
            keys.append(key)
        pairs = frozenset((keys[edge.earlier], keys[edge.later]) for edge in edges)
        return cls(MappingProxyType(sources), pairs)

    def project(self, intent):
        """Carry the source clauses into any legal order without relying on candidate operands."""
        workflows = intent["workflows"]
        nodes = workflows[0]["body"] if len(workflows) == 1 else ()
        return self.project_group(nodes)

    def project_group(self, nodes):
        order = [(node.get("capability"), node.get("uses")) for node in nodes]
        positions = {key: i for i, key in enumerate(order)}
        if (len(positions) != len(nodes) or positions.keys() != self.sources.keys()
                or any(positions[a] >= positions[b] for a, b in self.pairs)):
            raise ValueError("Preserve the explicit source dependencies between the requested operations.")
        return tuple(self.sources[key] for key in order)


@dataclass(frozen=True)
class Region:
    body: tuple | SourceOrder
    failure: tuple | SourceOrder = ()
    disposition: str | None = None
    retry: tuple | None = None


@dataclass(frozen=True)
class Branch:
    condition: str
    then: tuple
    otherwise: tuple = ()
    joins: tuple[JoinedOutput, ...] = ()


@dataclass(frozen=True)
class Column:
    name: str


@dataclass(frozen=True)
class ForEach:
    """A closed, finite collection. Substitute typed cells only, never source text."""
    rows: tuple
    body: tuple


def substitute(value, row):
    if isinstance(value, Column):
        if not row or value.name not in row:
            raise ValueError(f"Unbound record column {value.name}.")
        return {"quote": row[value.name]}
    if isinstance(value, dict):
        return {key: substitute(item, row) for key, item in value.items()}
    if isinstance(value, list):
        return [substitute(item, row) for item in value]
    return value


def _outline(dialogue, operations, manual, inputs):
    """Lower in lexical order. A handler is outside the retry it protects."""
    bound = []

    def group(items, row=None):
        if isinstance(items, SourceOrder):
            raise ValueError("A partial source order needs a concrete operation sequence.")
        body = []
        for item in items:
            if isinstance(item, ForEach):
                if row is not None or not 1 <= len(item.rows) <= 16 or not item.body:
                    raise ValueError("Invalid record expansion.")
                for current in item.rows:
                    body.extend(group(item.body, current))
            else:
                body.append(lower(item, row))
        return body

    def lower(item, row):
        if isinstance(item, Branch):
            shape = {"if": item.condition, "then": group(item.then, row), "otherwise": group(item.otherwise, row)}
            if item.joins:
                shape["joins"] = item.joins
            return shape
        if isinstance(item, Call):
            if item.label not in dialogue.choices:
                raise ValueError("Unknown catalog operation.")
            if item.arguments is None:
                if not item.evidence or item.system is not None:
                    raise ValueError("An unbound occurrence requires source evidence.")
                return {"do": item.label, "for": item.evidence}
            if item.evidence:
                raise ValueError("Conflicting operation binding modes.")
            bound.append(replace(item, arguments=substitute(item.arguments, row), system=substitute(item.system, row)))
            return {"do": item.label}
        if not isinstance(item, Region) or not item.body:
            raise ValueError("A control region needs a nonempty body.")
        body = group(item.body, row)
        if item.retry is not None:
            attempts, delay = item.retry
            body = [{"retry": body, "maxAttempts": attempts, "delaySeconds": delay}]
        if item.failure:
            return {"attempt": body, "onFailure": group(item.failure, row),
                    "disposition": item.disposition}
        if item.retry is None or item.disposition is not None:
            raise ValueError("Invalid control region.")
        return body[0]

    outline = {"manual": manual, "body": group(operations)}
    return OperationFields(dialogue, outline, bound=bool(bound), inputs=inputs), bound


def operation_plan(draft, operations, *, manual=False):
    plan, bound = _outline(draft.dialogue, operations, manual, None)
    if not bound:
        return plan, None, {}
    if len(bound) != len(plan.slots):
        raise ValueError("Partial binding is not permitted.")
    fields, systems = {}, {}
    for key, call in zip(plan.slots, bound, strict=True):
        fields[key] = call.arguments
        if call.system is not None:
            choice = plan.slots[key].choice
            systems[key] = draft.validated_config(choice, call.system)
    return plan, fields, systems


def bound_program(dialogue, operations, inputs):
    """Lower a closed operation inventory with declared Boolean inputs through the usual slot checks."""
    plan, bound = _outline(dialogue, operations, False, inputs)
    if not bound or len(bound) != len(plan.slots) or any(call.system is not None for call in bound):
        raise ValueError("A declared workflow needs one complete binding per occurrence.")
    return plan.reply({key: call.arguments for key, call in zip(plan.slots, bound, strict=True)})


def declared_program(layout, calls, *, declarations=None):
    """Decode public positions into the same Call, Region and Branch tree as source-driven outlines."""
    cursor = controls = 0
    predicates = set()
    if declarations is not None and (not isinstance(layout, dict) or set(layout) != {"body", "inputs"}
                                     or len(declarations) != len(calls)):
        raise ValueError("Expected the complete reviewed layout and operation inventory.")

    def decode(items, path=()):
        nonlocal cursor, controls
        if not isinstance(items, list) or len(path) > MAX_DEPTH:
            raise ValueError("Invalid reviewed control depth or body.")
        decoded = []
        for pos, item in enumerate(items, 1):
            if type(item) is int:
                if cursor >= len(calls) or item != cursor + 1:
                    raise ValueError("Invalid reviewed operation position")
                if declarations is not None:
                    declared = declarations[cursor].get("regionPath", [])
                    if literal_identity(declared) != literal_identity(path):
                        raise ValueError("The reviewed layout changed an operation's control path.")
                decoded.append(calls[cursor])
                cursor += 1
                continue
            if not isinstance(item, dict) or "kind" not in item:
                raise ValueError("Invalid reviewed control.")
            controls += 1

            def validate_control(*fields, optional=()):
                required = {"kind", *fields}
                if declarations is not None:
                    if item.get("id") != f"control-{controls}" or item.keys() - required - {"id"} - set(optional):
                        raise ValueError("The reviewed layout changed a control.")
                if not required <= item.keys() or "joins" in item and "joins" not in optional:
                    raise ValueError("Invalid reviewed control fields.")

            def arm(name, kind, **settings):
                part = dict(node=pos, kind=kind, arm="errorHandler" if name == "onFailure" else name, **settings)
                return decode(item.get(name, []), (*path, part))

            if item["kind"] == "branch" and isinstance(item.get("when"), str) and item["when"].startswith("ref:"):
                validate_control("when", "then", optional=("otherwise", "joins"))
                condition = item["when"][4:]
                if declarations is not None and any(p.get("condition") == condition for p in path):
                    raise ValueError("Nested conditions cannot retest a Boolean input.")
                predicates.add(condition)
                joins = ()
                if "joins" in item:
                    pairs = item["joins"]
                    if (declarations is None or not isinstance(pairs, list)
                            or not 1 <= len(pairs) <= MAX_STATEMENTS // 3):
                        raise ValueError("Invalid branch joins.")
                    joins = tuple(JoinedOutput.read(pair) for pair in pairs)
                    if tuple(sorted(set(joins))) != joins:
                        raise ValueError("Each branch join must appear once in canonical order.")
                decoded.append(Branch(condition, arm("then", "condition", condition=condition),
                                      arm("otherwise", "condition", condition=condition), joins))
            elif item["kind"] == "retry":
                validate_control("body", "maxAttempts", "delaySeconds")
                retry = item["maxAttempts"], item["delaySeconds"]
                decoded.append(Region(arm("body", "retry", max=retry[0], delay=f"{retry[1]}s", backoff="fixed"),
                                      retry=retry))
            elif item["kind"] == "attempt":
                validate_control("body", "onFailure", "disposition")
                if not item["onFailure"]:
                    raise ValueError("A declared handler cannot be empty.")
                propagate = item["disposition"] == "propagate"
                decoded.append(Region(arm("body", "try", propagate=propagate),
                                      arm("onFailure", "try", propagate=propagate), item["disposition"]))
            else:
                raise ValueError("Unknown reviewed control")
        return tuple(decoded)

    program = decode(layout["body"])
    if declarations is not None:
        inputs = layout["inputs"]
        if (not isinstance(inputs, list) or not all(isinstance(field, dict) and isinstance(field.get("name"), str)
                                                   for field in inputs)
                or {field["name"] for field in inputs} != predicates):
            raise ValueError("The reviewed layout changed the branch inputs.")
    if cursor != len(calls):
        raise ValueError("Incomplete reviewed operation inventory")
    return program


def compile_operations(draft, operations, *, manual=False, ask=None, selection=None, rows=None, check_outline=None):
    """Lower every source reader through the same inventory before any argument repair."""
    program = tuple(operations)
    materialized = (ForEach(tuple(rows), program),) if rows is not None else program
    plan, fields, systems = operation_plan(draft, materialized, manual=manual)
    if check_outline is not None:
        check_outline(plan)
    if selection is not None:
        selection.pin_program(program, {slot.choice.selector["capability"] for slot in plan.slots.values()})
    if fields is None:
        return bind_anchored_arguments(draft, plan, ask)
    return plan.reply(fields, system_config=systems)


def supported_handlers(draft, handlers, selected, observed, ask, *, reviewed=None):
    """Additional handler capabilities need independent, clause-local evidence."""
    for call in handlers:
        capability = draft.choices[call.label].selector["capability"]
        if capability in selected:
            continue
        if draft.dialogue.capabilities[capability].get("loweringStrategy") == "approval-gate":
            return False
        evidence = (reviewed or {}).get(call.evidence)
        if evidence is None:
            evidence = requested_actions(draft.dialogue, call.evidence, ask)
        if capability not in evidence or not evidence <= observed:
            return False
    return True


def check_program(program, workflows, rows, dialogue, *, systems=()):
    """Keep control regions and row expressions intact across sketch repairs.

    Route association and membership have already been checked. Use the resulting
    row order for portable steps too, without relying on generated operation IDs.
    """
    if not program:
        return source_bindings(dialogue, ())
    if rows is None:
        rows = (None,)  # A non-iterated source outline is executed once.
    allocated = iter(systems)
    aligned = []
    seen = []
    projected = False

    def expected_value(choice, field, value, node):
        nonlocal projected
        if not isinstance(value, SourceOutput):
            return dialogue.argument_value(choice, field, value)
        projected = True
        if not 0 < value.position <= len(seen):
            raise ValueError("The projection does not name a preceding producer.")
        producer = seen[value.position - 1].get("id")
        requires = node.get("requires")
        if not isinstance(producer, str) or not isinstance(requires, list) or producer not in requires:
            raise ValueError("A projected value needs its precise producer prerequisite.")
        return "ref:" + producer.replace("-", "_") + "." + value.field

    def check_group(expected, actual, row):
        if isinstance(expected, SourceOrder):
            expected = expected.project_group(actual)
        if len(expected) != len(actual):
            raise ValueError("Changed the number of source operations.")
        for item, node in zip(expected, actual, strict=True):
            if isinstance(item, Branch):
                if node["kind"] != "branch" or node.get("when") != "ref:" + item.condition:
                    raise ValueError("Changed the source branch predicate.")
                check_group(item.then, node["then"], row)
                check_group(item.otherwise, node.get("otherwise", ()), row)
                continue
            if isinstance(item, Region):
                if item.failure:
                    if node["kind"] != "attempt" or node["disposition"] != item.disposition:
                        raise ValueError("Changed the source failure boundary or disposition.")
                    body = (Region(item.body, retry=item.retry),) if item.retry else item.body
                    check_group(body, node["body"], row)
                    check_group(item.failure, node["onFailure"], row)
                else:
                    if node["kind"] != "retry" or (node["maxAttempts"], node["delaySeconds"]) != item.retry:
                        raise ValueError("Changed the source retry boundary or policy.")
                    check_group(item.body, node["body"], row)
                continue
            if not isinstance(item, Call) or node["kind"] != "operation":
                raise ValueError("Unexpected operation in the source outline.")
            choice = dialogue.choices[item.label]
            if (node.get("uses") != choice.selector.get("uses") or
                    node["capability"] != choice.selector["capability"]):
                raise ValueError("Changed the selected source operation.")
            if item.arguments is None:
                aligned.append((item, node))
            elif item.system is None:
                expected_inputs = {field: expected_value(choice, field, substitute(value, row), node)
                                   for field, value in item.arguments.items()}
                if choice.selector.get("uses") and systems:
                    system = next(allocated, None)
                    if not system or system.get("type") != choice.selector["systemType"]:
                        raise ValueError("Missing or incompatible system for a source operation.")
                    expected_inputs["system"] = system["name"]
                if literal_identity(node["params"]) != literal_identity(expected_inputs):
                    raise ValueError("The operation must use its own record's input values.")
            seen.append(node)

    if len(workflows) != 1 or len(workflows[0]["body"]) != len(rows) * len(program):
        raise ValueError("The workflow must preserve the complete source procedure.")
    body = workflows[0]["body"]
    for index, row in enumerate(rows):
        offset = index * len(program)
        check_group(program, body[offset:offset + len(program)], row)
    if next(allocated, None) is not None:
        raise ValueError("Unclaimed system in a source program.")
    if projected and (any(not isinstance(node.get("id"), str) or not node["id"] for node in seen)
                      or len({node["id"].replace("-", "_") for node in seen}) != len(seen)):
        raise ValueError("A projected value needs unambiguous producer identities.")
    paths = {call.node["id"]: call.path[:-1] for call in occurrences({"workflows": workflows})} if aligned else {}
    return source_bindings(dialogue, aligned, paths=paths)
