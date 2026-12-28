# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Verify the compiler's local projections and merges for a validated operation layout."""
from .contracts import nonblank, require
from .scope_regions import CONTROLS, RESERVED_IDENTIFIERS, covers, join_key


_ARMS = {arm for arms, _ in CONTROLS.values() for arm in arms}
_END = object()
_CONTROLS = {
    "branch": ("condition", {"then": "then", "otherwise": "otherwise"}),
    "retry": ("retry", {"body": "body"}),
    "attempt": ("try", {"body": "body", "onFailure": "errorHandler"}),
}


def review_joins(plan, layout, operations):
    """Return a shallow task/control tree for match_tasks, leaving the authorized plan intact."""
    require(layout and isinstance(plan, dict), "Joined inputs require a supported control layout and canonical plan.")
    review = _JoinReview(layout["inputs"])
    nodes, _ = review.group(layout["body"], plan.get("nodes"))
    positions = {task["id"]: step for step, task in review.tasks.items()}
    review.consumers(operations, positions)
    review.relations(plan.get("dependencyRelations"), operations, positions)
    return nodes


class _JoinReview:
    def __init__(self, inputs):
        # The canonical input text of a Boolean or null literal can otherwise
        # look identical to a binding. A reused VALUE edge cannot disambiguate it.
        self.names = {item["name"] for item in inputs} | RESERVED_IDENTIFIERS
        self.node_ids = set()
        self.tasks = {}
        self.bindings = {}
        self.merges = {}
        self.edges = {}

    def take(self, nodes, arms=()):
        node = next(nodes, None)
        require(isinstance(node, dict) and isinstance(node.get("kind"), str),
                "Missing or invalid statement in the joined scope.")
        identifier = node.get("id")
        nonblank(identifier)
        require(identifier not in self.node_ids, "A joined plan requires distinct node identities.")
        self.node_ids.add(identifier)
        require(not any(node.get(arm) for arm in _ARMS if arm not in arms),
                "Unexpected nested statements in the joined scope.")
        return node

    def bind(self, node, name):
        require(isinstance(name, str) and name.isidentifier() and name not in self.names,
                "Missing, invalid or ambiguous result binding in the joined scope.")
        self.names.add(name)
        self.bindings[node["id"]] = name

    def assignment(self, nodes, expression):
        node = self.take(nodes)
        require(node.get("kind") == "set" and isinstance(node.get("detail"), str)
                and not any(value for key, value in node.items() if key not in ("id", "kind", "detail")),
                "Expected a plain local assignment at the declared join boundary.")
        name, separator, value = node["detail"].partition(" = ")
        require(separator and value == expression,
                "A joined assignment has the wrong output projection or ordered merge sources.")
        self.bind(node, name)
        return node["id"]

    def link(self, source, target, *, merge=False, consumer=None):
        # A channel names the binding root. Only the SET detail establishes the selected field.
        name = self.bindings[source]
        evidence = f"flow.merge:{self.bindings[target]}:{name}" if merge else None
        # A task's VALUE edge records the module binding in addition to the
        # channel. Its paired ORDERING edge does not carry parameter evidence.
        value_evidence = f"{consumer['module']}.{consumer['action']}.params.{name}" if consumer else evidence
        self.edges[source, target, "VALUE"] = (name, value_evidence)
        self.edges[source, target, "ORDERING"] = (None, evidence)

    def projection(self, nodes, ref):
        source = self.tasks[ref["step"]]["id"]
        require(source in self.bindings, "A joined producer has no result binding.")
        alias = self.assignment(nodes, f"{self.bindings[source]}.{ref['output']}")
        self.link(source, alias)
        return alias

    def group(self, body, actual, *, aliases=(), propagate=False):
        """Only consume aliases at an arm's tail and merges beside their owning decision."""
        require(isinstance(actual, list), "Expected canonical statements in a joined region.")
        nodes = iter(actual)
        clean = []
        for item in body:
            if isinstance(item, int):
                task = self.take(nodes)
                require(task["kind"] not in CONTROLS and task["kind"] != "set" and task.get("module") and task.get("action"),
                        "A joined scope requires a bound operation at every declared position.")
                self.tasks[item] = task
                if task.get("resultName") is not None:
                    self.bind(task, task["resultName"])
                clean.append(task)
                continue
            kind, arms = _CONTROLS[item["kind"]]
            control = self.take(nodes, arms.values()).copy()
            require(control.get("kind") == kind, "A joined decision or its enclosing control moved.")
            joins = item.get("joins", [])
            sources = {}
            for arm, field in arms.items():
                control[field], sources[arm] = self.group(
                    item.get(arm, []), control.get(field, []), aliases=[pair[arm] for pair in joins],
                    propagate=arm == "onFailure" and item["disposition"] == "propagate")
            clean.append(control)
            for index, pair in enumerate(joins):
                left, right = sources["then"][index], sources["otherwise"][index]
                merged = self.assignment(nodes, f"merge({self.bindings[left]}, {self.bindings[right]})")
                self.link(left, merged, merge=True)
                self.link(right, merged, merge=True)
                self.merges[join_key(pair)] = merged
        projections = [self.projection(nodes, ref) for ref in aliases]
        if propagate:
            marker = self.take(nodes)
            require(marker.get("kind") == "rethrow-caught-failure", "Missing failure propagation in the joined scope.")
            clean.append(marker)
        require(next(nodes, _END) is _END, "Unexpected statement or extra local assignment in the joined scope.")
        return clean, projections

    def consumers(self, operations, positions):
        used = set()
        for step, op in enumerate(operations, 1):
            task = self.tasks[step]
            expected = set()
            for field, ref in op.get("valueFrom", {}).items():
                if "join" not in ref:
                    continue
                merged = self.merges.get(join_key(ref["join"]))
                require(merged and isinstance(task.get("inputs"), dict)
                        and task["inputs"].get(field) == self.bindings[merged],
                        "A scoped input does not read the declared merged value.")
                self.link(merged, task["id"], consumer=task)
                expected.add(merged)
            dependencies = task.get("dependencies", [])
            require(isinstance(dependencies, list) and all(isinstance(dep, str) for dep in dependencies)
                    and len(dependencies) == len(set(dependencies)) and set(dependencies) - positions.keys() == expected,
                    "The operation's local prerequisites differ from the declared joins.")
            used.update(expected)
        require(used == set(self.merges.values()), "Unconsumed merge in the joined scope.")

    def relations(self, relations, operations, positions):
        """Account for each synthetic edge once, including a merge reused by multiple input fields."""
        require(isinstance(relations, list), "Missing dependency relations for a joined input.")
        local = self.bindings.keys() - positions.keys()
        for edge in relations:
            require(isinstance(edge, dict), "Invalid dependency in the joined scope.")
            source, target, kind = edge.get("sourceNodeId"), edge.get("targetNodeId"), edge.get("kind")
            require((source is None or isinstance(source, str)) and isinstance(target, str) and isinstance(kind, str),
                    "Unresolved dependency in the joined scope.")
            if source not in local and target not in local:
                if kind in ("WORKSPACE", "STATE"):
                    continue
                require(source in positions and target in positions and positions[source] < positions[target]
                        and covers(operations[positions[source] - 1], operations[positions[target] - 1]),
                        "An operation dependency bypasses the declared join boundary.")
                continue
            expected = self.edges.pop((source, target, kind), None)
            require(expected and edge.get("resolution") == "RESOLVED" and edge.get("evidence") == "DATA_REFERENCE"
                    and edge.get("path") == [source, target] and not edge.get("candidates")
                    and (edge.get("channel"), edge.get("evidenceReference")) == expected,
                    "Unexpected or unresolved dependency for a joined value.")
        require(not self.edges, "Missing resolved VALUE or ORDERING dependency for a joined value.")
