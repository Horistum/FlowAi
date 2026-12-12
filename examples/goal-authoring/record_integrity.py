"""Reconcile expanded operation occurrences with independent source records."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from operation_graph import Call, Region, substitute


@dataclass(frozen=True)
class Occurrence:
    node: dict
    workflow: int
    # Structural positions survive duplicate or missing model-assigned labels.
    attempts: tuple
    path: tuple
    scope: tuple


def occurrences(intent):
    def visit(group, workflow, path, attempts, scope):
        for index, node in enumerate(group):
            position = (*path, index)
            kind = node["kind"]
            if kind == "operation":
                yield Occurrence(node, workflow, attempts, position, scope)
                continue
            nested = (*attempts, position) if kind == "attempt" else attempts
            for key in ("body", "then", "otherwise", "onFailure"):
                control = (kind, key, node.get("disposition"), node.get("maxAttempts"), node.get("delaySeconds"))
                yield from visit(node.get(key, ()), workflow, (*position, key), nested, (*scope, control))
    for index, workflow in enumerate(intent["workflows"]):
        yield from visit(workflow["body"], index, (), (), ())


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


def check_enumeration(arguments, values):
    """Reject partial projections of one explicit list of opaque identifiers.

    Require at least two matching members. An isolated identifier or a different
    list in surrounding documentation is insufficient evidence of membership.
    """
    token = r"[\w]+(?:[-.:@][\w]+)+"
    separator = r"(?:,\s+(?:(?:and|a|und|y)\s+)?|\s+(?:and|a|und|y)\s+)"
    listing = re.compile(r"(?<![\w/.-])" + token + "(?:" + separator + token + r"){2,}(?![\w/-])")
    for text in arguments.texts:
        for match in listing.finditer(text):
            names = set(re.findall(token, match[0]))
            if len(names & values) >= 2 and not names <= values:
                raise ValueError("Incomplete source record enumeration.")


def reconcile_records(matches, arguments, expected, layout=None):
    """Compare complete tuples, retaining multiplicity and local failure ownership."""
    if not matches:
        return
    columns = sorted({key for calls in matches.values() for _, row in calls for key in row})
    if not columns:
        raise ValueError("A repeated procedure needs a source record identity.")
    groups = defaultdict(list)
    seen = set()
    for label, calls in matches.items():
        for occurrence, row in calls:
            position = (occurrence.workflow, occurrence.path)
            if position in seen:
                raise ValueError("A call cannot satisfy multiple record routes.")
            seen.add(position)
            groups[occurrence.workflow, occurrence.attempts].append((label, occurrence, row))
    # Preserve the sequence, including branch ownership and the actual retry interval.
    # Grouping by route first would turn A1 A2 B1 B2 into two valid-looking records.
    actual = []
    width = len(matches)
    for (_, owner), entries in groups.items():
        entries.sort(key=lambda entry: entry[1].path)
        if len(entries) % width or (owner and len(entries) != width):
            raise ValueError("Incomplete or repeated service calls for a source record.")
        for start in range(0, len(entries), width):
            chunk = entries[start:start + width]
            if {key for key, _, _ in chunk} != matches.keys():
                raise ValueError("Interleaved or incomplete record operations.")
            shape = tuple((key, occurrence.scope) for key, occurrence, _ in chunk)
            if layout is None:
                layout = shape
            if shape != layout:
                raise ValueError("A record operation changed order, outcome or control boundary.")
            record = {}
            for _, _, part in chunk:
                for key, value in part.items():
                    if record.setdefault(key, value) != value:
                        raise ValueError(f"The shared source record fields must agree on {key}.")
            actual.append(record)
    observed = identities(actual, columns)
    if len(actual) < 2 or len(actual) != len(observed):
        raise ValueError("Expected distinct source records exactly once.")
    supplied = context_records(arguments, columns)
    if supplied is None and len(columns) == 1:
        check_enumeration(arguments, {row[columns[0]] for row in actual})
    for table in (supplied, expected):
        if table is not None and identities(table, columns) != observed:
            raise ValueError("The workflow changed source record membership or field associations.")

    return actual


def check_record_program(program, workflows, rows, dialogue):
    """Match the independently bound record expressions in actual execution order.

    Route association and membership have already been checked. Use the resulting
    row order for portable steps too, without relying on generated operation IDs.
    """
    if not program:
        return

    def check_group(expected, actual, row):
        if len(expected) != len(actual):
            raise ValueError("Changed the number of operations in a record.")
        for item, node in zip(expected, actual, strict=True):
            if isinstance(item, Region):
                if item.failure:
                    if node["kind"] != "attempt" or node["disposition"] != item.disposition:
                        raise ValueError("Changed the outcome of a record.")
                    check_group(item.failure, node["onFailure"], row)
                    check_group(item.body, node["body"], row)
                else:
                    if node["kind"] != "retry" or (node["maxAttempts"], node["delaySeconds"]) != item.retry:
                        raise ValueError("Changed the retry boundary of a record.")
                    check_group(item.body, node["body"], row)
                continue
            if not isinstance(item, Call) or node["kind"] != "operation":
                raise ValueError("Unexpected record operation.")
            choice = dialogue.choices[item.label]
            if (node.get("uses") != choice.selector.get("uses") or
                    node["capability"] != choice.selector["capability"]):
                raise ValueError("Changed the selected operation for a record.")
            if item.system is None:
                expected_inputs = {field: dialogue.argument_value(choice, field, substitute(value, row))
                                   for field, value in item.arguments.items()}
                if node["params"] != expected_inputs:
                    raise ValueError("The operation must use its own record's input values.")

    if len(workflows) != 1 or len(workflows[0]["body"]) != len(rows) * len(program):
        raise ValueError("Expected one complete procedure per source record.")
    body = workflows[0]["body"]
    for index, row in enumerate(rows):
        offset = index * len(program)
        check_group(program, body[offset:offset + len(program)], row)
