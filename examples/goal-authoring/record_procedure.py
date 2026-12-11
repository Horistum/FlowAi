"""Author a single protected service procedure and expand it over the source's record table."""
import json
from textwrap import indent

from operations_profile import record
from source_http import UnresolvedRecordIdentity
from source_value_facts import bind_relationship_fields, review_relationships, source_value_facts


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


def portable_arguments(draft, action, arm, columns, ask):
    choice = draft.choices[action]
    if not choice.fields:
        return {}
    part = {"oneOf": [record({"column": {"enum": columns}}), record({"quote": {"type": "string", "minLength": 1}})]}
    binding = record({"field": {"enum": list(choice.fields)}, "parts": {"type": "array", "minItems": 1, "maxItems": 8, "items": part}})
    schema = record({"arguments": {"type": "array", "maxItems": len(choice.fields), "items": binding}})
    prompt = ("Which fields are requested for ONE occurrence of " + action + " on the " + arm + " path? "
              "Use column for data that changes with the current record and quote for exact source words. To "
              "compose a requested display field, list its parts in order; they are joined by spaces. The "
              "ordinary path indicates success and the failure handler indicates failure. Supply destination or "
              "channel as specified. Omit unspecified wording, subject and body. Fields: " + choice.row()
              + "\nAvailable record columns: " + json.dumps(columns))
    response = ask(draft.dialogue.conversation(prompt), schema, 200, "per-record operation inputs")
    values = {}
    if not isinstance(response, dict) or response.keys() != {"arguments"} or not isinstance(response["arguments"], list):
        raise ValueError("Invalid record operation inputs.")
    for row in response["arguments"]:
        if not isinstance(row, dict) or row.keys() != {"field", "parts"}:
            raise ValueError("Invalid record operation field.")
        field, parts = row["field"], row["parts"]
        if not isinstance(field, str) or field not in choice.fields or field in values or not isinstance(parts, list) or not 1 <= len(parts) <= 8:
            raise ValueError("Invalid field or composition for a per-record operation.")
        for item in parts:
            if isinstance(item, dict) and item.keys() == {"column"} and item["column"] in columns:
                continue
            if not isinstance(item, dict) or item.keys() != {"quote"}:
                raise ValueError("Expected a source column or a fixed source value.")
            draft.dialogue.arguments.resolve(item)
        values[field] = parts
    if not set(choice.required) <= values.keys():
        raise ValueError("The record operation is missing a required argument.")
    return values


def record_procedure(draft, selection, selected, ask):
    coverage = selection.route_coverage
    routes = {key: selection.routes[key] for key in coverage.selected}
    if not routes or set(coverage.selected.values()) != {"for each record"}:
        return None
    route_caps = {route.capability for route in routes.values()}
    portable = selected - route_caps
    if not portable <= draft.choices.keys() or selection.bindings - {route.binding for route in routes.values()}:
        return None
    names = [*routes, *sorted(portable)]
    actions = {"type": "array", "maxItems": 16, "items": {"enum": names}}
    schema = {"oneOf": [record({"differentProcedure": {"const": True}}),
                        record({"ordinary": actions, "onFailure": actions, "disposition": {"enum": ["recover", "propagate"]}})]}
    prompt = ("Design ONE independent record's execution. Give its actions in order. Later ordinary actions "
              "run only after earlier ones succeed. Failure-only work belongs to onFailure. Use recover when "
              "another independent record must proceed after a failure. Include only explicitly requested "
              "work. Use differentProcedure if the goal requires any work outside the per-record procedure, "
              "nested controls, runtime output data, or multiple calls to the same route per record. Available "
              "operations:\n" + "\n".join([*(r.describe(k) for k, r in routes.items()),
                                                *(draft.choices[k].row() for k in sorted(portable))]))
    control = ask(draft.dialogue.conversation(prompt), schema, 180, "record procedure")
    if not isinstance(control, dict) or control.keys() != {"ordinary", "onFailure", "disposition"}:
        return None
    body, handler, outcome = control["ordinary"], control["onFailure"], control["disposition"]
    if (not all(isinstance(arm, list) and 1 <= len(arm) <= 16 and all(isinstance(k, str) and k in names for k in arm)
                for arm in (body, handler)) or outcome not in ("recover", "propagate")):
        return None
    ordered = body + handler
    if set(ordered) != set(names) or any(ordered.count(key) != 1 for key in routes):
        return None
    def check_identity(rows):
        for route in routes.values():
            coverage.check_distinct_fields(route, rows, draft.dialogue)
    table = source_rows(draft, routes, coverage.shared_values, ask, identity_check=check_identity)
    if table is None:
        return None
    columns, rows = table
    roles = {}
    for arm, actions in (("normal", body), ("failure", handler)):
        for name in actions:
            if name in portable:
                if (arm, name) in roles:
                    return None  # Two distinct occurrences need their own source evidence.
                roles[arm, name] = portable_arguments(draft, name, arm, columns, ask)

    def call(name, arm, row):
        if route := routes.get(name):
            args = [json.dumps(row[column], ensure_ascii=False) for column in route.slots]
        else:
            args = []
            for field, parts in roles[arm, name].items():
                copied = [json.dumps(row[p["column"]] if "column" in p else p["quote"], ensure_ascii=False) for p in parts]
                value = copied[0] if len(copied) == 1 else "words(" + ", ".join(copied) + ")"
                args.append(field + "=" + value)
        return name + "(" + ", ".join(args) + ")"

    groups = []
    for row in rows:
        ordinary = "\n".join(call(name, "normal", row) for name in body)
        caught = [call(name, "failure", row) for name in handler]
        if outcome == "propagate":
            caught.append("raise")
        groups.append("try:\n" + indent(ordinary, "    ") + "\nexcept Failure:\n" + indent("\n".join(caught), "    "))
    return draft.read("\n".join(groups))
