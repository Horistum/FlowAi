"""Compile sequential work, optionally inside a shared failure boundary, from source clauses."""
from collections import Counter
from dataclasses import dataclass
from itertools import groupby
import json
import re

from operations_profile import GroundedArguments, record
from operation_graph import Call, ForEach, Region, compile_operations, supported_handlers
from record_inputs import bind_record_call, prepare_records
from source_retry import only_retry_policy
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


@dataclass(frozen=True)
class Step:
    label: str
    clause: str
    policy: str = "once"


@dataclass(frozen=True)
class Block:
    ordinary: tuple
    handlers: tuple
    disposition: str | None


def read_blocks(draft, clauses, ordinary, labels, protected, policies, repeated, manual, ask):
    """One occurrence language for plain work, protected sequences and repeated data."""
    def fields(names, retryable):
        fields = {"operation": {"enum": [*names, "unresolved"]}, "clause": {"enum": [*clauses, "unresolved"]}}
        if retryable and policies:
            fields["policy"] = {"enum": ["once", *policies]}
        return fields

    def arm(spec):
        return {"type": "array", "items": record(spec), "minItems": 1, "maxItems": 16}

    work, failure = fields(ordinary, True), fields(labels, False)
    structure = {"ordinary": arm(work)}
    if protected:
        structure.update(onFailure=arm(failure), afterHandling={"enum": ["recover", "propagate"]})
    schema = record(structure)
    multiple = len(policies) > 1
    if multiple:
        schema = record({"blocks": {"type": "array", "minItems": 1, "maxItems": len(policies), "items": schema}})
    prompt = ("Write only the operation order and control boundaries. Attach the source clause requesting each "
              "occurrence. Several operations can share a sentence. Include each requested action, ignoring "
              "exclusions and background. Ordinary work runs in order until the first failure. Select concrete "
              "bindings for explicitly specified mechanisms. Choose unresolved if this structure cannot express "
              "the request. Arguments and result references will be bound separately. ")
    if repeated:
        prompt += ("Describe ONE record only. Apply this same procedure independently to every source row. "
                   "Include each requested route once. Use unresolved for work outside the procedure. ")
    if policies:
        prompt += ("Use the policy ID on exactly the work it repeats. Consecutive steps with the same ID "
                   "are retried together. Use once for other steps. Each policy belongs to one contiguous "
                   "group. Keep independent failure boundaries in separate blocks in execution order. ")
    if protected:
        prompt += ("Put only failure-specific operations in onFailure, outside any retry. These may use a "
                   "capability omitted from the inventory only if explicitly requested. Use propagate unless "
                   "the source requests recovery or continuation to the next independent record. ")
    if manual:
        prompt += "The requested manual launch is already provided."
    focus = {"source": clauses, "availableOperations": labels}
    if policies:
        focus["policies"] = {key: clauses[key.removeprefix("retry_")] for key in policies}
    answer = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 schema, 320 + 160 * len(policies), "source sequence")
    if multiple:
        if not isinstance(answer, dict) or answer.keys() != {"blocks"}:
            return None
        packets = answer["blocks"]
        if not isinstance(packets, list) or not 1 <= len(packets) <= len(policies):
            return None
    else:
        packets = [answer]

    def read_arm(rows, spec):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
            return ()
        group = []
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != spec.keys() or
                    any(not isinstance(v, str) or v == "unresolved" or v not in spec[k]["enum"]
                        for k, v in row.items()) or only_retry_policy(clauses[row["clause"]])):
                return ()
            group.append(Step(row["operation"], row["clause"], row.get("policy", "once")))
        return tuple(group)

    blocks = []
    for packet in packets:
        if not isinstance(packet, dict) or packet.keys() != structure.keys():
            return None
        body = read_arm(packet["ordinary"], work)
        handlers = read_arm(packet["onFailure"], failure) if protected else ()
        disposition = packet.get("afterHandling")
        if not body or protected and (not handlers or disposition not in ("recover", "propagate")):
            return None
        blocks.append(Block(body, handlers, disposition))
    return blocks


def distinct_occurrences(draft, blocks, clauses, ask):
    counts = Counter((step.label, step.clause) for block in blocks for step in (*block.ordinary, *block.handlers))
    ambiguous = {key for (_, key), count in counts.items() if count > 1}
    for key in sorted(ambiguous):
        roles = ["requests work", "exclusion or background", "unclear"]
        prompt = ("Does this sentence request an operation to perform inside the workflow, "
                  "or only say what must be left alone or describe its surroundings?")
        verdict = ask(draft.dialogue.conversation(prompt, goal=clauses[key]), record({"role": {"enum": roles}}),
                      32, "repeated occurrence evidence")
        if verdict != {"role": "exclusion or background"}:
            return None
    return [Block(tuple(s for s in b.ordinary if s.clause not in ambiguous),
                  tuple(s for s in b.handlers if s.clause not in ambiguous), b.disposition) for b in blocks]


def build_program(blocks, policies, bind):
    """Retry a contiguous run as a unit. Handlers run only after the protected body fails."""
    program = []
    for block in blocks:
        body = []
        for policy, group in groupby(block.ordinary, key=lambda step: step.policy):
            calls = tuple(bind(step, "normal") for step in group)
            if policy == "once":
                body.extend(calls)
            else:
                body.append(Region(calls, retry=policies[policy]))
        if block.handlers:
            handler = tuple(bind(step, "failure") for step in block.handlers)
            program.append(Region(tuple(body), handler, block.disposition))
        else:
            program.extend(body)
    return program


def pin_record_layout(coverage, block, routes, policies):
    # Freeze the source outline before argument binding or any sketch repair.
    layout = []
    for arm, items in (("body", block.ordinary), ("onFailure", block.handlers)):
        for step in items:
            if step.label not in routes:
                continue
            scope = []
            if block.handlers:
                scope.append(("attempt", arm, block.disposition, None, None))
            if step.policy != "once":
                scope.append(("retry", "body", None, *policies[step.policy]))
            layout.append((step.label, tuple(scope)))
    if coverage.expected_layout is not None and coverage.expected_layout != tuple(layout):
        raise ValueError("A repair cannot replace the original record procedure.")
    coverage.expected_layout = tuple(layout)


def source_sequence(draft, selection, selected, clauses, manual, ask, *, protected,
                    failure_clause=None, failure_action=None, policies=None):
    """Resolve the vocabulary, read a single outline, then supply either clause or row bindings."""
    policies = policies or {}
    if len(policies) > 8 or any(draft.source_retries.get(k) != v for k, v in policies.items()):
        return None
    coverage = selection.route_coverage
    routes = {key: selection.routes[key] for key in coverage.selected}
    recovered = set()
    if routes:
        if set(coverage.selected.values()) != {"for each record"}:
            return None
        portable = selected - {route.capability for route in routes.values()}
        if not portable <= draft.choices.keys():
            return None
        labels = {key: route.describe(key) for key, route in routes.items()}
        labels.update({name: draft.choices[name].row() for name in sorted(portable)})
        ordinary = labels
    else:
        if protected and failure_clause is not None:
            if failure_clause not in clauses.values():
                raise ValueError("Failure action evidence must be an original source clause.")
            recovered = requested_actions(draft.dialogue, failure_clause, ask, evidence=failure_action)
        choices = {name: draft.choices[name] for name, cap in selection.labels.items()
                   if (cap in selected | recovered or protected and failure_clause is None) and name in draft.choices}
        if not protected and not policies and len(choices) == len(selected) and 2 <= len(choices) <= 8:
            proposal = single_occurrences(draft, choices, clauses, manual, ask)
            return (proposal, selected) if proposal is not None else None
        labels = {name: choice.row() for name, choice in choices.items()}
        ordinary = {name: row for name, row in labels.items() if selection.labels[name] in selected}
    if not ordinary:
        return None
    blocks = read_blocks(draft, clauses, ordinary, labels, protected, policies, bool(routes), manual, ask)
    if not blocks:
        return None
    if policies:
        for block in blocks:
            for step in block.ordinary:
                local = "retry_" + step.clause
                if local in policies and step.policy not in (local, "once"):
                    return None
    if not routes:
        blocks = distinct_occurrences(draft, blocks, clauses, ask)
        if not blocks or any(not b.ordinary or protected and not b.handlers for b in blocks):
            return None
    steps = [step for block in blocks for step in (*block.ordinary, *block.handlers)]
    counts = Counter(step.label for step in steps)
    observed = {selection.labels[name] for name in counts}
    bindings = {routes[name].binding if name in routes else name for name in counts}
    if not selected <= observed or not selection.bindings <= bindings:
        return None
    runs = [key for block in blocks for key, _ in groupby(block.ordinary, key=lambda step: step.policy)
            if key != "once"]
    if Counter(runs) != Counter(policies.keys()):
        return None
    evidence = {}
    if routes:
        if len(blocks) != 1 or any(counts[key] != 1 for key in routes):
            return None
        for arm in ("ordinary", "handlers"):
            names = [s.label for b in blocks for s in getattr(b, arm)]
            if len(names) != len(set(names)):
                return None
        pin_record_layout(coverage, blocks[0], routes, policies)
        table = prepare_records(draft, coverage, ask)
        if table is None:
            return None
        columns, rows = table
    else:
        handlers = (Call(s.label, clauses[s.clause]) for b in blocks for s in b.handlers)
        if not supported_handlers(draft, handlers, selected, observed, ask, reviewed={failure_clause: recovered}):
            return None

    def bind(step, arm):
        if routes:
            return bind_record_call(draft, routes, columns, step.label, arm, ask, evidence)
        return Call(step.label, clauses[step.clause])

    program = build_program(blocks, policies, bind)
    if routes:
        template = tuple(program)
        if coverage.expected_program is not None and coverage.expected_program != template:
            raise ValueError("A repair cannot reassign record inputs.")
        coverage.expected_program = template
        program = [ForEach(tuple(rows), template)]
    return compile_operations(draft, program, manual=manual, ask=ask), observed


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


def direct_operand(draft, name, instruction):
    """Recognize the narrow command form 'verb identifier' after source alignment."""
    choice = draft.choices.get(name)
    if choice is None or choice.selector.get("uses"):
        return None
    primary = draft.dialogue.capabilities[name].get("authoringAliases", {})
    if len(primary) != 1:
        return None
    field, = primary
    if field not in choice.fields:
        return None
    parts = instruction.strip().rstrip(".!?;").split()
    if len(parts) != 2 or not parts[0].isalpha():
        return None
    identifier = parts[1].strip('"‘’„“”«»' + "'" + chr(96))
    if not re.fullmatch(r"[\w]+(?:[-_./:@][\w]+)+", identifier) or identifier not in draft.dialogue.arguments.atoms:
        return None
    return field, identifier


def check_instruction_order(draft, intent, commands, ask, *, clauses=None, confirmed=None):
    """Validate order when known and recover direct operands across all decoding paths."""
    workflows = intent["workflows"]
    nodes = workflows[0]["body"] if len(workflows) == 1 else []
    if not commands:
        # A failed order decision cannot erase independently anchored arguments.
        # With one unassigned instruction, require positive action evidence first.
        if not clauses or not confirmed or len(nodes) != len(clauses):
            return
        remaining = [text for key, text in clauses.items() if key not in confirmed.values()]
        unbound = [node for node in nodes if node.get("capability") not in confirmed]
        if len(remaining) != 1 or len(unbound) != 1 or unbound[0].get("kind") != "operation":
            return
        node, = unbound
        name = node["capability"]
        if not direct_operand(draft, name, remaining[0]):
            return
        prompt = ("Which single operation is directly commanded here? Choose none for prohibitions, background, "
                  "and conditions. Candidate definition: " + draft.dialogue.capabilities[name]["description"])
        answer = ask(draft.dialogue.conversation(prompt, goal=remaining[0]),
                     record({"operation": {"enum": [name, "none"]}}), 32, "remaining command evidence")
        if answer != {"operation": name}:
            raise ValueError("The remaining source instruction does not establish this operation.")
        nodes, commands = [node], [Call(name, remaining[0])]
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
        if not direct_operand(draft, cmd.label, cmd.evidence):
            focus = {"instruction": cmd.evidence, "definition": entry["description"], "input": field,
                     "aliases": primary[field], "identifier": value}
            question = ("Is this identifier explicitly the object supplied to this input? Exclude background, "
                        "prohibitions, other fields and references to results. Use uncertain if ambiguous.")
            reply = ask(draft.dialogue.conversation(question, goal=json.dumps(focus, ensure_ascii=False)),
                        record({"role": {"enum": ["object", "other", "uncertain"]}}), 32, "source object evidence")
            if reply == {"role": "other"}:
                continue
            if reply != {"role": "object"}:
                raise ValueError("Ambiguous source identifier.")
        if field in params or value in params.values():
            raise ValueError(f"Resolve the source identifier for {cmd.label}.{field} against {cmd.evidence!r}.")
        params[field] = draft.dialogue.argument_value(choice, field, {"quote": value})
