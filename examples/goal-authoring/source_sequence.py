"""Compile sequential work, optionally inside a shared failure boundary, from source clauses."""
from collections import Counter
import json
import re

from operations_profile import GroundedArguments, record
from operation_graph import Call, Region, compile_operations, supported_handlers
from source_actions import requested_actions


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
        ordered.setdefault(row["position"], []).append(Call(name, clauses[row["clause"]]))
    steps = []
    for position in sorted(ordered):
        group = ordered[position]
        if len(group) > 1:
            if len(group) != 2:
                return None
            anchors = {step.label: step.evidence for step in group}
            source = (group[0].evidence if len(set(anchors.values())) == 1
                      else json.dumps(anchors, ensure_ascii=False))
            names = [step.label for step in group]
            prompt = ("Which of these two operations must happen first according to the supplied instructions? "
                      "Choose unclear if their execution order cannot be established. Operations: " + ", ".join(names))
            order = ask(draft.dialogue.conversation(prompt, goal=source), record({"first": {"enum": [*names, "unclear"]}}),
                        32, "compound operation order")
            if not isinstance(order, dict) or order.get("first") not in names:
                return None
            group.sort(key=lambda step: step.label != order["first"])
        steps.extend(group)
    return compile_operations(draft, steps, manual=manual, ask=ask)


def source_sequence(draft, selection, selected, clauses, manual, ask, *, protected, failure_clause=None, failure_action=None):
    recovered = set()
    if protected and failure_clause is not None:
        if failure_clause not in clauses.values():
            raise ValueError('Failure action evidence must be an original source clause.')
        recovered = requested_actions(draft.dialogue, failure_clause, ask, evidence=failure_action)
    allowed = selected | recovered
    labels = {name: draft.choices[name] for name, cap in selection.labels.items()
              if (cap in allowed or protected and failure_clause is None) and name in draft.choices}
    if not labels:
        return None
    if not protected and len(labels) == len(selected) and 2 <= len(labels) <= 8:
        # Repeated or ambiguous work proceeds through the general sketch author.
        proposal = single_occurrences(draft, labels, clauses, manual, ask)
        return (proposal, selected) if proposal is not None else None
    ordinary = {name: choice for name, choice in labels.items() if choice.selector['capability'] in selected}
    if not ordinary:
        return None
    def arm_schema(names):
        step = record({"operation": {"enum": [*names, "unresolved"]}, "clause": {"enum": [*clauses, "unresolved"]}})
        return {"type": "array", "items": step, "minItems": 1, "maxItems": 12}
    structure = {"ordinary": arm_schema(ordinary)}
    if protected:
        structure.update(onFailure=arm_schema(labels), afterHandling={"enum": ["recover", "propagate"]})
    schema = record(structure)
    signatures = {name: choice.row() for name, choice in labels.items()}
    shape = ("Ordinary operations are protected by one handler. Each ordinary operation starts only after the "
             "preceding one succeeds. A failure skips remaining ordinary operations. Put only failure-specific "
             "operations in onFailure. "
             "Keep the workflow failed after handling unless continuation is requested."
             if protected else "Only ordinary sequential operations are representable. By default a failed operation stops the sequence.")
    if manual:
        shape += " The requested manual launch is already provided; it is not an operation in this sequence."
    prompt = ("Write only the operation order and failure boundary. Literal arguments and connections from "
              "earlier results to later inputs will be bound in the next stage. " + shape +
              " Attach the clause requesting each occurrence. One sentence can require several operations. "
              "Select concrete bindings for explicitly specified mechanisms. Ignore exclusions and background. "
              "Failure-only work may use a catalog operation omitted from the initial inventory, but only when "
              "its source clause explicitly requests that action. "
              "Use unresolved for a requested operation or source anchor that cannot be represented.")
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
                    or row["operation"] not in (ordinary if arm == 'ordinary' else labels) or row["clause"] not in clauses):
                return None
            name = row["operation"]
            group.append(Call(name, clauses[row["clause"]]))
        groups[arm] = group
    # A repeated label anchored to the very same sentence has no occurrence identity.
    # Remove a non-executing clause only on an independent source decision. Real
    # compound work needs the richer sketch with distinct operands for each call.
    counts = Counter((step.label, step.evidence) for group in groups.values() for step in group)
    ambiguous = {source for (_, source), count in counts.items() if count > 1}
    for source in sorted(ambiguous):
        roles = ["requests work", "exclusion or background", "unclear"]
        prompt = ("Does this sentence request an operation to perform inside the workflow, "
                  "or only say what must be left alone or describe its surroundings?")
        verdict = ask(draft.dialogue.conversation(prompt, goal=source), record({"role": {"enum": roles}}),
                      32, "repeated occurrence evidence")
        if verdict != {"role": "exclusion or background"}:
            return None
        groups = {arm: [step for step in group if step.evidence != source] for arm, group in groups.items()}
    if not all(groups.values()):
        return None
    used = {step.label for group in groups.values() for step in group}
    observed = {labels[name].selector["capability"] for name in used}
    if not selected <= observed or not selection.bindings <= used:
        return None
    if not supported_handlers(draft, groups.get("onFailure", ()), selected, observed, ask,
                              reviewed={failure_clause: recovered}):
        return None
    body = groups["ordinary"]
    if protected:
        body = [Region(tuple(body), tuple(groups["onFailure"]), answer["afterHandling"])]
    return compile_operations(draft, body, manual=manual, ask=ask), observed


def instruction_order(draft, selected, clauses, confirmed, ask):
    """Resolve one command per sentence before drafting.

    None means this decoder is inapplicable. An empty tuple means the evidence
    was inconclusive and the general sketch must resolve the dependencies.
    """
    if (not 2 <= len(selected) == len(clauses) <= 8 or not selected <= draft.choices.keys()
            or draft.dialogue.inputs["userAnswers"]):
        return None
    names = sorted(selected)
    options = [*names, "other or compound"]
    prompt = ("Identify the single action commanded in each sentence. Choose other or compound for "
              "background, exclusions, or multiple actions. Are these simple commands to be executed "
              "in the order written? Use explicit reordering if a temporal dependency changes this order.")
    focus = {"sentences": clauses, "definitions": {k: draft.dialogue.capabilities[k]["description"] for k in names}}
    modes = ["listed order", "explicit reordering", "uncertain"]
    schema = record({"actions": record(dict.fromkeys(clauses, {"enum": options})), "sequence": {"enum": modes}})
    answer = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 schema, 56 + 18 * len(names), "source instruction order")
    if not isinstance(answer, dict) or answer.get("sequence") != modes[0]:
        return ()
    actions = answer.get("actions")
    if (not isinstance(actions, dict) or actions.keys() != clauses.keys()
            or not all(isinstance(name, str) for name in actions.values()) or set(actions.values()) != selected
            or any(actions.get(key) != name for name, key in confirmed.items())):
        return ()
    return tuple(Call(actions[key], clause) for key, clause in clauses.items())


def check_instruction_order(draft, intent, commands, ask):
    """Recheck the original instruction sequence after any alternative decoding or repair."""
    if not commands:
        return
    workflows = intent["workflows"]
    nodes = workflows[0]["body"] if len(workflows) == 1 else []
    if [node.get("capability") for node in nodes] != [cmd.label for cmd in commands]:
        raise ValueError(f"Preserve the source instruction order {[cmd.label for cmd in commands]}.")
    for node, cmd in zip(nodes, commands, strict=True):
        if node.get("uses"):
            continue
        entry = draft.dialogue.capabilities[cmd.label]
        primary = entry.get("authoringAliases", {})
        if len(primary) != 1:
            continue
        field, = primary
        choice = draft.choices[cmd.label]
        if field not in choice.fields:
            continue
        local = GroundedArguments({"request": {"userText": cmd.evidence, "context": {}}, "userAnswers": []})
        identifiers = local.quoted | {word for word in local.atoms if re.search(r"\w[-_./:@]\w", word)}
        if len(identifiers) != 1:
            continue
        value, = identifiers
        params = node["params"]
        if params.get(field) == value:
            continue
        focus = {"instruction": cmd.evidence, "definition": entry["description"], "input": field,
                 "aliases": primary[field], "identifier": value}
        question = ("Is this identifier explicitly the object supplied to this input? Exclude background, "
                    "prohibitions, other fields and references to results. Use uncertain if ambiguous.")
        reply = ask(draft.dialogue.conversation(question, goal=json.dumps(focus, ensure_ascii=False)),
                    record({"role": {"enum": ["object", "other", "uncertain"]}}), 32, "source object evidence")
        if reply == {"role": "other"}:
            continue
        if reply != {"role": "object"} or field in params or value in params.values():
            raise ValueError(f"Resolve the source identifier for {cmd.label}.{field} against {cmd.evidence!r}.")
        params[field] = draft.dialogue.argument_value(choice, field, {"quote": value})
