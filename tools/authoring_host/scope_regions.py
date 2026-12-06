"""Compare operator-declared control regions with the compiler's canonical plan."""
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
                    base[field] = bool(handler and handler[-1]["kind"] == "fail" and handler[-1].get("detail") == "error")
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
