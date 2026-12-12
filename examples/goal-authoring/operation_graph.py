"""One ordered, scoped operation tree for source evidence and pre-bound arguments.

OperationFields owns ID allocation, predecessor and data edges, signatures, control
limits and visibility. Source decoders supply facts, never generate executable text.
"""
from dataclasses import dataclass, replace

from anchored_arguments import bind_anchored_arguments
from staged_profile import OperationFields
from source_actions import requested_actions


@dataclass(frozen=True)
class Call:
    label: str
    evidence: str = ""
    arguments: dict | None = None
    system: dict | None = None


@dataclass(frozen=True)
class Region:
    body: tuple
    failure: tuple = ()
    disposition: str | None = None
    retry: tuple | None = None


@dataclass(frozen=True)
class Branch:
    condition: str
    then: tuple
    otherwise: tuple = ()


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


def operation_plan(draft, operations, *, manual=False):
    """Lower in lexical order. A handler is outside the retry it protects."""
    bound = []

    def group(items, row=None):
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
            return {"if": item.condition, "then": group(item.then, row), "otherwise": group(item.otherwise, row)}
        if isinstance(item, Call):
            if item.label not in draft.dialogue.choices:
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
    plan = OperationFields(draft.dialogue, outline, bound=bool(bound))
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


def compile_operations(draft, operations, *, manual=False, ask=None):
    plan, fields, systems = operation_plan(draft, operations, manual=manual)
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


def check_program(program, workflows, rows, dialogue):
    """Keep control regions and row expressions intact across sketch repairs.

    Route association and membership have already been checked. Use the resulting
    row order for portable steps too, without relying on generated operation IDs.
    """
    if not program:
        return
    if rows is None:
        rows = (None,)  # A non-iterated source outline is executed once.

    def check_group(expected, actual, row):
        if len(expected) != len(actual):
            raise ValueError("Changed the number of source operations.")
        for item, node in zip(expected, actual, strict=True):
            if isinstance(item, Region):
                if item.failure:
                    if node["kind"] != "attempt" or node["disposition"] != item.disposition:
                        raise ValueError("Changed the source failure boundary or disposition.")
                    check_group(item.failure, node["onFailure"], row)
                    body = (Region(item.body, retry=item.retry),) if item.retry else item.body
                    check_group(body, node["body"], row)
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
            if item.arguments is not None and item.system is None:
                expected_inputs = {field: dialogue.argument_value(choice, field, substitute(value, row))
                                   for field, value in item.arguments.items()}
                if node["params"] != expected_inputs:
                    raise ValueError("The operation must use its own record's input values.")

    if len(workflows) != 1 or len(workflows[0]["body"]) != len(rows) * len(program):
        raise ValueError("The workflow must preserve the complete source procedure.")
    body = workflows[0]["body"]
    for index, row in enumerate(rows):
        offset = index * len(program)
        check_group(program, body[offset:offset + len(program)], row)
