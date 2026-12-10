"""Compile sequential work, optionally inside a shared failure boundary, from source clauses."""
from collections import Counter
import json

from operations_profile import record
from anchored_arguments import bind_anchored_arguments
from staged_profile import OperationFields


def single_occurrences(draft, labels, clauses, manual, ask):
    """Try a finite sequence in which each selected operation occurs once."""
    positions = list(range(1, len(labels) + 1))
    cell = record({"clause": {"enum": [*clauses, "repeated", "unresolved"]}, "position": {"enum": positions}})
    prompt = ("Locate each selected operation in the source and number the operations in execution order "
              "starting at 1. Use repeated when that operation must execute more than once. Use unresolved "
              "when it is absent or its source is unclear. Several different operations can share a sentence. "
              "A prohibition or a later reference does not request another occurrence.")
    focus = {"source": clauses, "operations": {key: choice.row() for key, choice in labels.items()}}
    answer = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 record(dict.fromkeys(labels, cell)), 32 + 34 * len(labels), "operation occurrence inventory")
    if not isinstance(answer, dict) or answer.keys() != labels.keys():
        return None
    ordered = {}
    for name, row in answer.items():
        if (not isinstance(row, dict) or row.keys() != {"clause", "position"} or not isinstance(row["clause"], str)
                or row["clause"] not in clauses or type(row["position"]) is not int
                or row["position"] not in positions):
            return None
        ordered.setdefault(row["position"], []).append({"do": name, "for": clauses[row["clause"]]})
    steps = []
    for position in sorted(ordered):
        group = ordered[position]
        if len(group) > 1:
            if len(group) != 2:
                return None
            anchors = {step["do"]: step["for"] for step in group}
            source = (group[0]["for"] if len(set(anchors.values())) == 1
                      else json.dumps(anchors, ensure_ascii=False))
            names = [step["do"] for step in group]
            prompt = ("Which of these two operations must happen first according to the supplied instructions? "
                      "Choose unclear if their execution order cannot be established. Operations: " + ", ".join(names))
            order = ask(draft.dialogue.conversation(prompt, goal=source), record({"first": {"enum": [*names, "unclear"]}}),
                        32, "compound operation order")
            if not isinstance(order, dict) or order.get("first") not in names:
                return None
            group.sort(key=lambda step: step["do"] != order["first"])
        steps.extend(group)
    plan = OperationFields(draft.dialogue, {"manual": manual, "body": steps})
    return bind_anchored_arguments(draft, plan, ask)


def source_sequence(draft, selection, selected, clauses, manual, ask, *, protected):
    labels = {name: draft.choices[name] for name, cap in selection.labels.items()
              if cap in selected and name in draft.choices}
    if not labels:
        return None
    if not protected and len(labels) == len(selected) and 2 <= len(labels) <= 8:
        # Repeated or ambiguous work proceeds through the general sketch author.
        return single_occurrences(draft, labels, clauses, manual, ask)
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
    groups = {}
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
            group.append({"do": name, "for": clauses[row["clause"]]})
        groups[arm] = group
    # A repeated label anchored to the very same sentence has no occurrence identity.
    # Remove a non-executing clause only on an independent source decision. Real
    # compound work needs the richer sketch with distinct operands for each call.
    counts = Counter((step["do"], step["for"]) for group in groups.values() for step in group)
    ambiguous = {source for (_, source), count in counts.items() if count > 1}
    for source in sorted(ambiguous):
        roles = ["requests work", "exclusion or background", "unclear"]
        prompt = ("Does this sentence request an operation to perform inside the workflow, "
                  "or only say what must be left alone or describe its surroundings?")
        verdict = ask(draft.dialogue.conversation(prompt, goal=source), record({"role": {"enum": roles}}),
                      32, "repeated occurrence evidence")
        if verdict != {"role": "exclusion or background"}:
            return None
        groups = {arm: [step for step in group if step["for"] != source] for arm, group in groups.items()}
    if not all(groups.values()):
        return None
    used = {step["do"] for group in groups.values() for step in group}
    if {labels[name].selector["capability"] for name in used} != selected or not selection.bindings <= used:
        return None
    body = groups["ordinary"]
    if protected:
        body = [{"attempt": body, "onFailure": groups["onFailure"], "disposition": answer["afterHandling"]}]
    return bind_anchored_arguments(draft, OperationFields(draft.dialogue, {"manual": manual, "body": body}), ask)
