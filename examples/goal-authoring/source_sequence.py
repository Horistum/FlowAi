"""Compile sequential work, optionally inside a shared failure boundary, from source clauses."""
import json

from operations_profile import record
from anchored_arguments import bind_anchored_arguments
from staged_profile import OperationFields


def source_sequence(draft, selection, selected, clauses, manual, ask, *, protected):
    labels = {name: draft.choices[name] for name, cap in selection.labels.items()
              if cap in selected and name in draft.choices}
    if not labels:
        return None
    step = record({"operation": {"enum": list(labels)}, "clause": {"enum": list(clauses)}})
    arm = {"type": "array", "items": step, "minItems": 1, "maxItems": 12}
    structure = {"ordinary": arm}
    if protected:
        structure.update(onFailure=arm, afterHandling={"enum": ["recover", "propagate"]})
    schema = {"oneOf": [record(structure), record({"differentProcedure": {"const": True}})]}
    signatures = {name: choice.row() for name, choice in labels.items()}
    shape = ("Ordinary operations are protected by one handler. Put only failure-specific operations in onFailure. "
             "Keep the workflow failed after handling unless continuation is requested."
             if protected else "Only ordinary sequential operations are representable. By default a failed operation stops the sequence.")
    prompt = ("Write the operations requested in execution order. " + shape +
              " Attach the clause requesting each occurrence. One sentence can require several operations. "
              "Select concrete bindings for explicitly specified mechanisms. Ignore exclusions and background. "
              "Choose differentProcedure for any missing control or work outside this structure.")
    goal = json.dumps({"source": clauses, "availableOperations": signatures}, ensure_ascii=False)
    answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 320, "source sequence")
    if not isinstance(answer, dict) or answer.keys() != structure.keys():
        return None
    if protected and answer["afterHandling"] not in ("recover", "propagate"):
        return None
    groups, used = {}, set()
    for arm in (("ordinary", "onFailure") if protected else ("ordinary",)):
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
    body = groups["ordinary"]
    if protected:
        body = [{"attempt": body, "onFailure": groups["onFailure"], "disposition": answer["afterHandling"]}]
    return bind_anchored_arguments(draft, OperationFields(draft.dialogue, {"manual": manual, "body": body}), ask)
