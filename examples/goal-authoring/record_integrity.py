"""Reconcile expanded operation occurrences with independent source records."""
from collections import Counter, defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Occurrence:
    node: dict
    workflow: int
    # Structural positions survive duplicate or missing model-assigned labels.
    attempts: tuple
    arm: str


def occurrences(intent):
    def visit(group, workflow, path, attempts, arm):
        for index, node in enumerate(group):
            position = (*path, index)
            if node["kind"] == "operation":
                yield Occurrence(node, workflow, attempts, arm)
                continue
            nested = (*attempts, position) if node["kind"] == "attempt" else attempts
            for key in ("body", "then", "otherwise", "onFailure"):
                yield from visit(node.get(key, ()), workflow, (*position, key), nested,
                                 key if node["kind"] == "attempt" else arm)
    for index, workflow in enumerate(intent["workflows"]):
        yield from visit(workflow["body"], index, (), (), "body")


def context_records(arguments, columns):
    """Use only an unambiguous table with the complete requested column signature."""
    tables = [table for table in arguments.context.values() if isinstance(table, list) and table
              and all(isinstance(row, dict) and all(isinstance(row.get(k), str) for k in columns)
                      for row in table)]
    if len(tables) > 1:
        raise ValueError("Ambiguous record tables for the requested fields.")
    return tables[0] if tables else None


def identities(rows, columns):
    return Counter(tuple(row[k] for k in columns) for row in rows)


def reconcile_records(matches, arguments, expected):
    """Compare complete tuples, retaining multiplicity and local failure ownership."""
    if not matches:
        return
    columns = sorted({key for calls in matches.values() for _, row in calls for key in row})
    if not columns:
        raise ValueError("A repeated procedure needs a source record identity.")
    groups = defaultdict(list)
    arms = {}
    seen = set()
    for label, calls in matches.items():
        for occurrence, row in calls:
            if id(occurrence.node) in seen:
                raise ValueError("A call cannot satisfy multiple record routes.")
            seen.add(id(occurrence.node))
            if arms.setdefault(label, occurrence.arm) != occurrence.arm:
                raise ValueError("A record operation changed its failure boundary.")
            owner = occurrence.attempts
            groups[occurrence.workflow, owner].append((label, occurrence, row))
    actual = []
    for (_, owner), entries in groups.items():
        # A protected procedure owns one record. Flat procedures retain the
        # occurrence order of each operation, including repeated projected keys.
        by_route = defaultdict(list)
        for label, occurrence, row in entries:
            by_route[label].append(row)
        counts = {len(by_route[label]) for label in matches}
        if len(counts) != 1 or (owner and counts != {1}):
            raise ValueError("Incomplete or repeated service calls for a source record.")
        for parts in zip(*by_route.values(), strict=True):
            record = {}
            for part in parts:
                for key, value in part.items():
                    if record.setdefault(key, value) != value:
                        raise ValueError(f"The shared source record fields must agree on {key}.")
            actual.append(record)
    observed = identities(actual, columns)
    if len(actual) < 2 or len(actual) != len(observed):
        raise ValueError("Expected distinct source records exactly once.")
    supplied = context_records(arguments, columns)
    for table in (supplied, expected):
        if table is not None and identities(table, columns) != observed:
            raise ValueError("The workflow changed source record membership or field associations.")
