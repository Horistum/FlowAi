# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Resolve finite source data and parameter expressions independently of control flow."""
import json

from operation_graph import Call, Column
from record_integrity import context_records, identities
from operations_profile import record
from source_http import UnresolvedRecordIdentity
from record_arguments import portable_arguments
from source_value_facts import bind_relationship_fields, review_common_endpoints, review_relationships, source_value_facts


def source_rows(draft, routes, shared, ask, *, identity_check=None):
    columns = list(dict.fromkeys(column for route in routes.values() for column in route.slots))
    if not 1 <= len(columns) <= 8:
        return None
    variable = [key for key in columns if key not in shared]
    if not variable:
        return None
    cell = {"type": "string", "minLength": 1}
    schema = record({"rows": {"type": "array", "items": record({key: cell for key in variable}), "maxItems": 16}})
    descriptions = "\n".join(route.describe(key) for key, route in routes.items())
    prompt = ("Which exact source records must this one procedure handle? Fill each route-template column with "
              "its source value for that record. Preserve the association between each identifier and its record. "
              "Common values repeat across the rows. For a route affecting a source object, use its source name, "
              "distinguishing it from a destination. Exclude negative examples and service documentation. Return "
              "empty rows if any required value, association or membership is unclear. Routes:\n" + descriptions)
    if shared:
        prompt += "\nThe source already fixes these inputs across all rows: " + json.dumps(shared, ensure_ascii=False)
    messages = draft.dialogue.conversation(prompt)
    repair_columns = False
    inferred = {}
    for attempt in range(2):
        packet = ask(messages, schema, 64 + 28 * len(columns) * 4, "service record table")
        if repair_columns:
            if (not isinstance(packet, dict) or packet.keys() != set(variable) or
                    any(not isinstance(values, list) or len(values) != record_count for values in packet.values())):
                return None
            rows = [dict(zip(variable, values)) for values in zip(*(packet[key] for key in variable), strict=True)]
        else:
            rows = packet.get("rows") if isinstance(packet, dict) and packet.keys() == {"rows"} else None
        if not isinstance(rows, list) or not 2 <= len(rows) <= 16:
            return None
        if any(not isinstance(row, dict) or row.keys() != set(variable) for row in rows):
            return None
        rows = [dict(row, **shared, **inferred) for row in rows]
        for row in rows:
            for value in row.values():
                if not isinstance(value, str) or len(value) > 256 or value not in draft.dialogue.arguments.atoms:
                    return None
            for route in routes.values():
                if route.slots:
                    draft.dialogue.arguments.formatted(route.path, {key: {"quote": row[key]} for key in route.slots})
        if len({tuple(row[col] for col in columns) for row in rows}) != len(rows):
            return None
        if identity_check is None:
            break
        try:
            identity_check(rows)
            break
        except UnresolvedRecordIdentity as error:
            if attempt:
                raise
            facts = source_value_facts(draft.dialogue, ask)
            relationships = review_relationships(draft.dialogue, facts, {value for row in rows for value in row.values()}, ask)
            inferred = bind_relationship_fields(draft.dialogue, routes,
                [field for field in error.fields if field in variable], relationships, ask, records=rows)
            variable = [field for field in variable if field not in inferred]
            if not variable:
                return None
            candidates = sorted({value for row in rows for value in row.values()} |
                                {value for values in facts.values() for value in values
                                 if value in draft.dialogue.arguments.atoms})
            # Constrain the bounded repair to copied data; role descriptions never introduce new values.
            record_count = len(rows)
            repair_columns = True
            schema = record({key: {"type": "array", "minItems": record_count, "maxItems": record_count,
                                   "items": {"enum": candidates}} for key in variable})
            messages = [*draft.dialogue.conversation(prompt),
                        {"role": "assistant", "content": "Copied source values and reviewed relationships: " +
                         json.dumps({'values': facts, 'relationships': relationships}, ensure_ascii=False)},
                        {"role": "user", "content": "Re-extract the table COLUMN BY COLUMN, in the same record order, from the original source. "
                         "The rejected assignment confused distinct path fields: " + str(error) +
                         " Check each role against the original clauses; do not infer new names or copy a destination into a source field. "
                         "Fixed inputs resolved through source roles: " + json.dumps({**shared, **inferred}, ensure_ascii=False) +
                         ". Available copied values: " + json.dumps(candidates, ensure_ascii=False)}]
    reviewed = review_common_endpoints(draft.dialogue, routes, rows, [k for k in columns if k not in inferred], ask)
    if reviewed:
        rows = [dict(row, **reviewed) for row in rows]
        for row in rows:
            for route in routes.values():
                if route.slots:
                    draft.dialogue.arguments.formatted(route.path, {key: {"quote": row[key]} for key in route.slots})
        if identity_check is not None:
            identity_check(rows)
        inferred.update(reviewed)
    judgments = ["exact", "wrong or missing data"]
    prompt = ("Independently verify that the table contains every requested record exactly once, with its "
              "own identifiers. Check shared settings and the role of each path parameter against the original "
              "request. Reject swapped records and a destination substituted for a source. "
              "Routes:\n" + descriptions + "\nCandidate table: " + json.dumps(rows, ensure_ascii=False))
    result = ask(draft.dialogue.conversation(prompt), record({"table": {"enum": judgments}}), 24, "record association review")
    if result != {"table": "exact"}:
        return None
    shared.update(inferred)
    return columns, rows


def prepare_records(draft, coverage, ask):
    """Pin one independently reviewed source table for all candidate and repair paths."""
    routes = {k: coverage.routes[k] for k, mode in coverage.selected.items() if mode == "for each record"}
    if not routes:
        return None

    def check_identity(rows):
        for route in routes.values():
            coverage.check_distinct_fields(route, rows, draft.dialogue)

    shared = coverage.shared_values.copy()
    columns = list(dict.fromkeys(column for route in routes.values() for column in route.slots))
    supplied = context_records(draft.dialogue.arguments, columns) if columns else None
    if supplied is not None:
        if not 2 <= len(supplied) <= 16 or len(identities(supplied, columns)) != len(supplied):
            raise ValueError("A source table needs two to sixteen distinct records.")
        rows = [{key: row[key] for key in columns} for row in supplied]
        if any(row[key] != value for row in rows for key, value in shared.items()):
            raise ValueError("The supplied table conflicts with shared service inputs.")
        check_identity(rows)
        table = columns, rows
    else:
        table = source_rows(draft, routes, shared, ask, identity_check=check_identity)
    if table:
        rows = tuple(dict(row) for row in table[1])
        if coverage.expected_rows is not None and identities(rows, table[0]) != identities(coverage.expected_rows, table[0]):
            raise ValueError("A repair cannot replace the original source records.")
        coverage.shared_values.update(shared)
        coverage.expected_rows = rows
    return table


def bind_record_call(draft, routes, columns, name, arm, ask, evidence):
    """Produce a symbolic call. The operation graph expands each column for the current row."""
    if route := routes.get(name):
        bindings = {key: Column(key) for key in route.slots}
        path = {"template": route.path, "bindings": bindings} if bindings else {"quote": route.path}
        return Call(route.binding, arguments={"method": {"quote": route.method}, "path": path},
                    system={route.endpoint_field: {"quote": route.address}})
    roles = portable_arguments(draft, name, arm, columns, ask, evidence_cache=evidence)
    arguments = {}
    for field, parts in roles.items():
        values = [Column(p["column"]) if "column" in p else p for p in parts]
        arguments[field] = values[0] if len(values) == 1 else {"words": values}
    return Call(name, arguments=arguments)
