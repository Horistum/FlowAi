"""Represent a single protected sequence with source anchors and scoped results."""
import json

from operations_profile import record
from source_slots import bind_source_slots
from staged_profile import OperationFields


def protected_sequence(draft, selection, selected, clauses, manual, ask):
    labels = {name: draft.choices[name] for name, cap in selection.labels.items()
              if cap in selected and name in draft.choices}
    if not labels:
        return None
    step = record({"operation": {"enum": list(labels)}, "clause": {"enum": list(clauses)}})
    arm = {"type": "array", "items": step, "minItems": 1, "maxItems": 12}
    schema = {"oneOf": [record({"differentProcedure": {"const": True}}),
                        record({"ordinary": arm, "onFailure": arm, "afterHandling": {"enum": ["recover", "propagate"]}})]}
    signatures = {name: choice.row() for name, choice in labels.items()}
    prompt = ("Write the complete sequence of normal operations protected by ONE failure handler, and the work "
              "only the failure handler performs. An ordinary operation starts only after the previous succeeds. "
              "Attach exactly the source clause asking for each operation. Choose an installed binding when the "
              "request names its mechanism and the contract supplies the needed outputs. Use the portable operation "
              "for work whose implementation is unspecified. If the handler covers only part of the workflow, there "
              "is nested control, or this structure cannot express the request, use differentProcedure. Keep the "
              "failure after handling unless recovery is requested. Original clauses: " + json.dumps(clauses, ensure_ascii=False)
              + "\nOperation contracts: " + json.dumps(signatures, ensure_ascii=False))
    answer = ask(draft.dialogue.conversation(prompt), schema, 320, "protected sequence")
    if not isinstance(answer, dict) or answer.keys() != {"ordinary", "onFailure", "afterHandling"}:
        return None
    if answer["afterHandling"] not in ("recover", "propagate"):
        return None
    groups, used = {}, set()
    for arm in ("ordinary", "onFailure"):
        rows = answer[arm]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
            return None
        group = []
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != {"operation", "clause"}
                    or not all(isinstance(value, str) for value in row.values())
                    or row["operation"] not in labels or row["clause"] not in clauses):
                return None
            name = row["operation"]
            used.add(name)
            group.append({"do": name, "for": clauses[row["clause"]]})
        groups[arm] = group
    if {labels[name].selector["capability"] for name in used} != selected or not selection.bindings <= used:
        return None
    region = {"attempt": groups["ordinary"], "onFailure": groups["onFailure"], "disposition": answer["afterHandling"]}
    plan = OperationFields(draft.dialogue, {"manual": manual, "body": [region]})
    return bind_source_slots(draft, plan, clauses, ask)
