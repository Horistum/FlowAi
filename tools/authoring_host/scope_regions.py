# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compare operator-declared control regions with the compiler's canonical plan."""
import re

from .contracts import MAX_COLLECTION_ITEMS, MAX_JSON_DEPTH, HostError, integer, keys, nonblank, require


# These are wire fields of CanonicalPlanNode. Each enclosing decision contributes
# its location and all operands that determine which arm executes.
CONTROLS = {
    "condition": (("then", "otherwise"), ("condition",)),
    "loop": (("body",), ("item", "source")),
    "retry": (("body",), ("max", "delay", "backoff")),
    "try": (("body", "errorHandler"), ("propagate",)),
    "parallel": (("branches",), ("failFast",)),
    "match": (("cases", "errorCase", "defaultSteps"), ("source",)),
}
MAX_STATEMENTS = 2000
RESERVED_IDENTIFIERS = frozenset(("true", "false", "null", "not"))


def validate_path(path):
    require(isinstance(path, list) and len(path) <= MAX_JSON_DEPTH, "Enclosing regions exceed the host nesting limit or are not a list")
    for part in path:
        require(isinstance(part, dict) and isinstance(part.get("kind"), str) and part["kind"] in CONTROLS,
                "Unknown scope region kind")
        arms, controls = CONTROLS[part["kind"]]
        arm = part.get("arm")
        require(arm in arms, "Unknown arm for the selected region")
        indexed = arm in ("branches", "cases")
        identity = ("index", "name" if arm == "branches" else "condition") if indexed else ()
        keys(part, ("node", "kind", "arm", *controls, *identity))
        integer(part["node"], 1, MAX_COLLECTION_ITEMS)
        if indexed:
            integer(part["index"], 1, MAX_COLLECTION_ITEMS)
        for field in (*controls, *identity):
            value = part[field]
            if field in ("propagate", "failFast"):
                require(type(value) is bool, f"Supply true or false for {field}")
            elif field == "max":
                integer(value, 1)
            elif field != "index" and not (field == "name" and value is None):
                nonblank(value)


def covers(producer, consumer):
    """An earlier result is usable in the same arm or a descendant, never across a join."""
    path = producer.get("regionPath", [])
    return consumer.get("regionPath", [])[:len(path)] == path


def value_sources(operations, preceding_count, consumer, reference):
    """Resolve operator positions before any compiler-generated statements are inserted."""
    if isinstance(reference, dict) and "join" in reference:
        keys(reference, ("join",))
        pair = reference["join"]
        keys(pair, ("then", "otherwise"))
        sources = (pair["then"], pair["otherwise"])
    else:
        sources = (reference,)
    for source in sources:
        keys(source, ("step", "output"))
        number, output = source["step"], source["output"]
        require(type(number) is int and 1 <= number <= preceding_count, "Select a preceding producer step")
        require(isinstance(output, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", output), "Invalid output name")
    if len(sources) == 1:
        require(covers(operations[reference["step"] - 1], consumer),
                "A scoped input requires a producer available on every path to this operation")
        return sources

    left, right = (operations[src["step"] - 1].get("regionPath", []) for src in sources)
    require(left and left[-1]["kind"] == "condition" and left[-1]["arm"] == "then"
            and right == [*left[:-1], dict(left[-1], arm="otherwise")]
            and sources[0]["step"] < sources[1]["step"],
            "A join needs a then producer and an otherwise producer directly inside the same condition")
    # A descendant of a *later* sibling can use the merge. A later operation
    # still inside the otherwise arm, or outside this parent, cannot.
    path = consumer.get("regionPath", [])
    depth = len(left) - 1
    require(path[:depth] == left[:-1] and (len(path) == depth or path[depth]["node"] > left[-1]["node"]),
            "The join must be available after the condition on every path to this operation")
    return sources


def join_key(pair):
    left, right = pair["then"], pair["otherwise"]
    return left["step"], left["output"], right["step"], right["output"]


def _joined_outputs(operations):
    """Index distinct pairs by the then slot, which belongs to exactly one direct arm."""
    pending = {}
    count = 0
    for pos, operation in enumerate(operations):
        references = operation.get("valueFrom", {})
        require(isinstance(references, dict), "valueFrom must map input names to preceding step outputs")
        for reference in references.values():
            if not isinstance(reference, dict) or "join" not in reference:
                continue
            value_sources(operations, pos, operation, reference)
            key = join_key(reference["join"])
            outputs = pending.setdefault(key[0], {})
            if key not in outputs:
                count += 1
                require(len(operations) + 3 * count <= MAX_STATEMENTS, "Structured Intent statement limit exceeded")
                outputs[key] = reference["join"]
    return pending, count


def _check_envelope(operation, path):
    """Include both the enclosing controls and the deepest nested literal in the host wire budget."""
    # result / normalizedIntent / workflows / [0] / body / [i] / params / system
    depth = 8 + 2 * len(path) + 2 * sum(part["arm"] in ("branches", "cases") for part in path)
    require(depth <= MAX_JSON_DEPTH, "The scoped workflow exceeds the JSON nesting limit before dispatch")
    values = operation.get("parameters", operation.get("inputs", {}))
    require(isinstance(values, dict), "Operation arguments must be a JSON object")
    pending = [(value, depth) for value in values.values()]
    while pending:
        value, level = pending.pop()
        require(level <= MAX_JSON_DEPTH, "An operation argument exceeds the JSON nesting limit before dispatch")
        if isinstance(value, (list, dict)):
            children = value.values() if isinstance(value, dict) else value
            pending.extend((child, level + 1) for child in children)


def control_layout(operations, *, partial=False):
    """Consume paths in canonical order. Return a public Intent skeleton with one-based operation slots.

    An operator can enter an unfinished last arm interactively. A completed declaration
    must have all mandatory arms. Wider canonical controls stay on the full profile.
    """
    paths = [op.get("regionPath", []) for op in operations]
    for op, path in zip(operations, paths):
        validate_path(path)
        _check_envelope(op, path)
    pending, join_count = _joined_outputs(operations)
    if not any(paths):
        return None
    cursor = controls = 0
    predicates = {}
    supported = True

    def group(prefix):
        nonlocal cursor, controls, supported
        items = []
        depth = len(prefix)
        while cursor < len(paths) and paths[cursor][:depth] == prefix:
            if len(paths[cursor]) == depth:
                cursor += 1
                items.append(cursor)
                continue
            first = paths[cursor][depth]
            pos, kind = first["node"], first["kind"]
            require(pos == len(items) + 1, "The region node must count all preceding siblings in this arm")
            controls += 1
            base = {"id": f"control-{controls}"}
            arms, fields = CONTROLS[kind]
            previous = (-1, 0)
            prior = None
            children = {}
            while cursor < len(paths) and len(paths[cursor]) > depth and paths[cursor][:depth] == prefix:
                part = paths[cursor][depth]
                if part["node"] != pos:
                    break
                require(part["kind"] == kind and all(first[k] == part[k] for k in fields),
                        "Every arm must retain its control kind and settings")
                arm = part["arm"]
                current = (arms.index(arm), part.get("index", 0))
                require(current > previous, "Region arms must be contiguous and in canonical order")
                if "index" in part:
                    require(part["index"] == (previous[1] + 1 if prior == arm else 1),
                            "Indexed arms must be consecutive from one")
                previous, prior = current, arm
                children[arm] = group([*prefix, part])
            if kind == "condition":
                require("then" in children, "A condition must start with its true arm")
                predicate = first["condition"]
                require(not any(p.get("condition") == predicate and p["kind"] == "condition" for p in prefix),
                        "A nested branch may not retest the same Boolean input")
                require(predicate not in RESERVED_IDENTIFIERS, "Select a Boolean input, not a literal or operator")
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", predicate):
                    supported = False
                predicates[predicate] = dict(name=predicate, type="boolean", required=True)
                branch = dict(base, kind="branch", when="ref:" + predicate, **children)
                pairs = {}
                for slot in children["then"]:
                    if isinstance(slot, int):
                        pairs.update(pending.pop(slot, {}))
                if pairs:
                    branch["joins"] = [pairs[key] for key in sorted(pairs)]
                items.append(branch)
            elif kind == "try":
                require("body" in children and ("errorHandler" in children or partial and cursor == len(paths)),
                        "An attempt requires both a body and a failure handler")
                require(not any(p["kind"] == "retry" for p in prefix), "A retry cannot contain an attempt")
                items.append(dict(base, kind="attempt", disposition="propagate" if first["propagate"] else "recover",
                                  body=children["body"], onFailure=children.get("errorHandler", [])))
            elif kind == "retry":
                require(not any(p["kind"] == "retry" for p in prefix), "Nested retries are unavailable")
                delay = re.fullmatch(r"(0|[1-9][0-9]{0,3})s", first["delay"])
                require(delay and int(delay[1]) <= 3600 and first["max"] <= 100 and first["backoff"] == "fixed",
                        "Intent requires a fixed retry with 1..100 attempts and 0..3600 seconds delay")
                items.append(dict(base, kind="retry", maxAttempts=first["max"], delaySeconds=int(delay[1]), **children))
            else:
                supported = False
                items.append(None)  # Count this control when validating the next sibling.
        return items

    body = group([])
    require(not pending and (supported or not join_count), "Joins require supported structured controls")
    if supported:
        require(controls + len(paths) + 3 * join_count <= MAX_STATEMENTS, "Structured Intent statement limit exceeded")
    if not supported or partial:
        return None
    return dict(body=body, inputs=list(predicates.values()))


def validate_review(operations, *, joined=False):
    has_join = False
    require(control_layout(operations), "A structured review needs explicit, supported regions")
    for pos, op in enumerate(operations):
        nonblank(op.get("action"))
        refs = op.get("valueFrom", {})
        require(isinstance(refs, dict), "Invalid occurrence output references")
        for source in refs.values():
            if joined:
                projections = value_sources(operations, pos, op, source)
                has_join |= len(projections) == 2
                require(all(len(item["output"]) <= 64 for item in projections), "Invalid reviewed output name")
            else:
                keys(source, ("step", "output"))
                integer(source["step"], 1, pos)
                nonblank(source["output"])
                require(covers(operations[source["step"] - 1], op), "Unavailable producer on the reviewed path")
    require(has_join == joined, "Only version 11 requires and accepts joined operation inputs")


def match_inputs(inputs, layout):
    names = {field["name"] for field in layout["inputs"]}
    return (len(names) == len(inputs) and names == {field["name"] for field in inputs}
            and all(field.get("type") == "boolean" and field.get("required") is True
                    and field.get("defaultValue") is None and field.get("defaultExpression") is None
                    and not field.get("choices") for field in inputs))


def scoped_tasks(nodes):
    """Return (task, exact enclosing region path) in canonical traversal order."""
    result = []

    def walk(group, path):
        for pos, node in enumerate(group, 1):
            kind = node["kind"]
            if kind not in CONTROLS:
                require(node.get("module") and node.get("action"), "Unexpected control or unbound operation in scoped plan")
                result.append((node, path))
                continue
            arms, controls = CONTROLS[kind]
            base = {"node": pos, "kind": kind}
            for field in controls:
                if field == "propagate":
                    handler = node.get("errorHandler") or []
                    base[field] = bool(handler and handler[-1]["kind"] == "rethrow-caught-failure")
                else:
                    base[field] = node.get(field)
            require(kind != "try" or node.get("body"),
                    "Workflow-wide failure policy requires independent requirements")
            start = len(result)
            for arm in arms:
                descriptor = dict(base, arm=arm)
                children = node.get(arm, [])
                if arm in ("branches", "cases"):
                    field = "name" if arm == "branches" else "condition"
                    for index, branch in enumerate(children, 1):
                        require(branch["steps"], "Unexpected empty branch in scoped plan")
                        walk(branch["steps"], [*path, {**descriptor, "index": index, field: branch.get(field)}])
                else:
                    if arm == "errorHandler" and base["propagate"]:
                        children = children[:-1]
                    walk(children, [*path, descriptor])
            require(len(result) > start, "Unexpected empty control in scoped plan")

    walk(nodes, [])
    return result


def match_tasks(nodes, operations):
    try:
        tasks = scoped_tasks(nodes)
    except HostError as error:
        return [], str(error)
    if len(tasks) != len(operations) or any(path != op.get("regionPath", []) for (_, path), op in zip(tasks, operations)):
        return [], "The compiled operations or their controlling regions differ from the declared scope."
    return [task for task, _ in tasks], None
