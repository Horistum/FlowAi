# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compile sequential work, optionally inside a shared failure boundary, from source clauses."""
from collections import Counter
from dataclasses import dataclass, replace
from graphlib import CycleError, TopologicalSorter
from itertools import groupby, pairwise
import json
import re

from catalog_diagnostics import Decision, record_decision
from operations_profile import GroundedArguments, record
from operation_graph import Call, Region, SourceOrder, compile_operations, declared_program, supported_handlers
from record_integrity import occurrences
from record_inputs import bind_record_call, prepare_records
from source_outline import Block, read_blocks
from source_regions import separate_regions
from handler_activation import UnresolvedCondition
from control_evidence import qualified
from source_control_review import DisputedOutcome, resolve_activation, resolve_outcomes, walk
from source_actions import requested_actions
from source_identity import bare_identifier, direct_operand, object_roles
from source_retry import adjacent_attempt_count, retry_policies
from source_slots import align_clause_ids
from source_words import command_head, tokens, word_form


_BEFORE = {"before", "před", "vor", "antes"}
_AFTER = {"after", "po", "nach", "después"}


def _ordering_operand(text):
    """Separate an unquoted terminal relation from the original action and its operands."""
    parts = text.rstrip().rstrip(".!;").rsplit(None, 1)
    if len(parts) != 2 or not word_form(parts[1]):
        return None
    words = tokens(parts[0])
    if len(words) < 3:
        return None
    i = -2 if words[-1].key == "de" else -1
    direction = words[i].key
    if direction not in _BEFORE | _AFTER or (i == -2) != (direction in {"antes", "después"}):
        return None
    if not text[words[i].start - 1].isspace():
        return None
    return parts[1].casefold(), direction in _BEFORE, text[:words[i].start].rstrip()


@dataclass(frozen=True)
class Precedence:
    earlier: int
    later: int
    instruction: int
    operands: str


def temporal_edges(sentences, *, inventory=()):
    """Resolve references against the full source inventory before projecting onto a candidate."""
    def head(text):
        verb = command_head(text)
        return verb.casefold() if verb and not qualified(text) else None

    heads = list(map(head, sentences))
    counts = Counter(heads) | Counter(map(head, inventory))
    targets = {verb: index for index, verb in enumerate(heads) if verb and counts[verb] == 1}
    for index, verb in enumerate(heads):
        relation = _ordering_operand(sentences[index]) if verb else None
        if not relation:
            continue
        other, before, operands = relation
        target = targets.get(other)
        if (target is None or target == index or len(operands.split()) < 2
                or _ordering_operand(operands) or any(c in operands for c in '"«»„“”‘’' + "'" + chr(96))):
            continue
        earlier, later = (index, target) if before else (target, index)
        yield Precedence(earlier, later, index, operands)


def dependency_graph(edges, vertices, *, observed=()):
    """Combine source edges with a projection of the order actually observed.

    A path through an operation without a literal anchor still orders its two
    endpoints. The projection is admissible exactly when the union is acyclic.
    """
    graph = TopologicalSorter({i: () for i in vertices})
    for edge in edges:
        graph.add(edge.later, edge.earlier)
    for earlier, later in pairwise(observed):
        graph.add(later, earlier)
    try:
        # Check the whole graph before a tie among unrelated roots can obscure a cycle.
        graph.prepare()
    except CycleError as error:
        if observed:
            raise ValueError("Preserve the explicit source dependencies between the requested operations.") from error
        raise ValueError("The requested operation order contains a cycle.") from error
    return graph


def check_scoped_order(body, sentences, anchor):
    """Compare only operations that can occur on the same path through the control tree."""
    edges = tuple(temporal_edges(sentences))
    if not edges:
        return
    graph = dependency_graph(edges, range(len(sentences)))
    # A missing anchor must not erase a dependency through the missing operation.
    before = [set() for _ in sentences]
    for edge in edges:
        before[edge.later].add(edge.earlier)
    while graph.is_active():
        ready = graph.get_ready()
        for key in ready:
            for parent in tuple(before[key]):
                before[key].update(before[parent])
        graph.done(*ready)

    # Do not let a repeated object pick which of several calls a clause identifies.
    calls = [(node, anchor(node)) for node in walk(body) if node["kind"] == "operation"]
    counts = Counter(text for _, text in calls) | Counter(sentences)
    unique = {text: i for i, text in enumerate(sentences) if counts[text] == 1}
    # Use the node itself to match the two traversals. Generated IDs may be absent.
    positions = {id(node): unique.get(text) for node, text in calls}

    def visit(group, prohibited):
        # A handler runs after any failing prefix. Keep those constraints separate
        # from normal continuation, including failures escaping nested handlers.
        prohibited = prohibited.copy()
        failures = set()
        for node in group:
            kind = node["kind"]
            if kind == "operation":
                index = positions[id(node)]
                if index in prohibited:
                    raise ValueError("Preserve the explicit source dependencies between the requested operations.")
                if index is not None:
                    prohibited.update(before[index])
                failures.update(prohibited)
            elif kind == "branch":
                yes, true_failures = visit(node["then"], prohibited)
                no, false_failures = visit(node.get("otherwise", ()), prohibited)
                prohibited = yes | no
                failures.update(true_failures, false_failures)
            elif kind == "attempt":
                prohibited, prefixes = visit(node["body"], prohibited)
                handled, errors = visit(node["onFailure"], prefixes)
                failures.update(errors)
                if node["disposition"] == "recover":
                    prohibited.update(handled)
                else:
                    failures.update(handled)
            elif kind == "retry":
                prohibited, errors = visit(node["body"], prohibited)
                failures.update(errors)
        return prohibited, failures

    visit(body, set())


def check_outline_order(plan, clauses):
    """Reject an inverted outline before it can become a constraint on subsequent repairs."""
    check_scoped_order(plan.body, list(clauses.values()), lambda node: plan.slots[node["id"]].evidence)


def ordered_sources(calls, inventory):
    """Keep full clauses for review. Bind only the operand-bearing prefixes."""
    calls = list(calls)
    texts = [call.evidence if call.arguments is None and call.system is None else "" for call in calls]
    edges = tuple(temporal_edges(texts, inventory=inventory))
    for edge in edges:
        calls[edge.instruction] = replace(calls[edge.instruction], evidence=edge.operands)
    return calls, edges


def temporal_order(calls, *, inventory=(), check_partial=False, selection=None):
    """Return a total ordering only when the explicit dependencies uniquely determine it."""
    calls, edges = ordered_sources(calls, inventory)
    if not edges:
        return None
    if selection is not None:
        selection.pin_precedence(calls, edges)
    indices = range(len(calls))
    graph = dependency_graph(edges, indices)
    ordered = []
    while graph.is_active():
        ready = graph.get_ready()
        if len(ready) > 1:
            if check_partial:
                dependency_graph(edges, indices, observed=indices)
            return None
        ordered.extend(ready)
        graph.done(*ready)
    return tuple(calls[index] for index in ordered)


def project_regions(dialogue, group, clauses):
    """Retain the source owners of a rejected order. Only unambiguous calls in one arm may move."""
    if group and all(isinstance(item, Call) for item in group):
        calls, edges = ordered_sources(group, clauses.values())
        if edges and len({call.label for call in calls}) == len(calls):
            return SourceOrder.from_calls(dialogue, calls, edges)
    return tuple(replace(item, body=project_regions(dialogue, item.body, clauses),
                         failure=project_regions(dialogue, item.failure, clauses))
                 if isinstance(item, Region) else item for item in group)


def rebind_reconciled(draft, proposal, clauses, ask):
    """Bind a corrected portable layout again without trusting the discarded sketch's arguments."""
    intent = proposal["normalizedIntent"]
    ordered = list(occurrences(intent))
    if (intent.get("systems") or intent.get("inputs") or draft.dialogue.arguments.context or
            draft.dialogue.inputs["userAnswers"] or any("uses" in c.node or
            any(not isinstance(v, str) or v.startswith("ref:") for v in c.node["params"].values())
            for c in ordered)):
        return proposal, None  # Do not rebuild explicit data dependencies or external bindings.
    names = {c.node["id"]: c.node["capability"] for c in ordered}
    anchors = align_clause_ids(draft.dialogue, names, clauses, {}, ask)
    calls = [Call(name, clauses[anchors[key]], clause_id=anchors[key]) for key, name in names.items()]
    if len(set((call.label, call.evidence) for call in calls)) != len(calls):
        raise ValueError("Each retained occurrence needs its own source instruction.")
    program = aligned_program(intent, calls)
    draft.terms.clear()
    return compile_operations(draft, program, manual=bool(intent.get("triggers")), ask=ask,
                              check_outline=lambda plan: check_outline_order(plan, clauses)), calls


def aligned_program(intent, calls):
    """Match the reviewed control tree to source calls in lexical order, independent of allocated IDs."""
    positions = {c.node["id"]: index for index, c in enumerate(occurrences(intent), 1)}

    def layout(group):
        return [positions[node["id"]] if node["kind"] == "operation" else
                {**node, **{arm: layout(node[arm]) for arm in ("body", "onFailure", "then", "otherwise") if arm in node}}
                for node in group]

    return declared_program({"body": layout(intent["workflows"][0]["body"])}, calls)


def single_occurrences(draft, labels, clauses, manual, ask, *, selection=None):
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
        ordered.setdefault(row["position"], []).append(Call(name, clauses[row["clause"]], clause_id=row["clause"]))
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
    steps = temporal_order(steps, inventory=clauses.values(), check_partial=True, selection=selection) or steps
    return compile_operations(draft, steps, manual=manual, ask=ask, selection=selection)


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


def resolve_blocks(dialogue, blocks, clauses, ask, *, repeated=False):
    """Keep each handler with its source occurrences before expanding records or pinning a repair."""
    focus, attempts = {}, {}
    declared = retry_policies(clauses)
    for index, block in enumerate(blocks, 1):
        if not block.handlers:
            continue
        key = f"handler{index}"
        if count := adjacent_attempt_count(block, clauses, declared):
            attempts[key] = count
        focus[key] = {arm: [{"operation": step.label, "clause": step.clause} for step in rows]
                      for arm, rows in (("protected", block.ordinary), ("onFailure", block.handlers))}
    try:
        outcomes = resolve_outcomes(dialogue, clauses, focus, ask, repeated=repeated, attempts=attempts)
    except DisputedOutcome as dispute:
        if len(focus) != 1:
            raise
        protected, = (b for b in blocks if b.handlers)
        policies = {s.policy for s in protected.ordinary}
        if len(policies) != 1 or "once" in policies or policies != declared.keys():
            raise
        name, = focus
        outcomes = {name: resolve_activation(dialogue, clauses, focus[name], dispute.clause, ask,
                                             attempts=attempts.get(name))}
    return [replace(block, disposition=outcomes[f"handler{index}"]) if block.handlers else block
            for index, block in enumerate(blocks, 1)]


def review_terminal_action(dialogue, block, portable, clauses, ask):
    """Distinguish a path-specific action from a common final action in an independent procedure."""
    for arm, other in (("ordinary", "handlers"), ("handlers", "ordinary")):
        steps = getattr(block, arm)
        if not steps:
            continue
        step = steps[-1]
        if (step.label not in portable or any(item.label == step.label for item in getattr(block, other))
                or step.policy != "once"):
            continue
        options = ["success only", "failure only", "after either outcome", "not a final action"]
        prompt = ("For one record, when must the selected operation occur? Consider the end of successful "
                  "processing separately from the end of failed processing. An instruction to perform this "
                  "action for every outcome belongs to both. Identify the source clause requiring it. "
                  "Choose not a final action for ordinary work, exclusions or missing instructions.")
        goal = json.dumps({"source": clauses, "operation": portable[step.label]}, ensure_ascii=False)
        schema = record({"when": {"enum": options}, "clause": {"enum": [*clauses, "none"]}})
        answer = ask(dialogue.conversation(prompt, goal=goal), schema, 56, "terminal action scope")
        if (not isinstance(answer, dict) or answer.keys() != {"when", "clause"} or answer["when"] not in options
                or not isinstance(answer["clause"], str) or answer["clause"] not in (*clauses, "none")):
            raise ValueError("Invalid source evidence for a terminal operation.")
        if answer["when"] == ("success only" if arm == "handlers" else "failure only"):
            raise ValueError("A terminal operation is on the wrong path.")
        if answer["when"] != "after either outcome":
            continue
        if answer["clause"] not in clauses:
            raise ValueError("A common final action requires a source instruction.")
        if not getattr(block, other) or getattr(block, other)[-1].label in portable:
            raise ValueError("The order of the final actions is ambiguous.")
        copied = replace(step, clause=answer["clause"])
        block = replace(block, **{other: (*getattr(block, other), copied)})
    return block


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
            # A failed outline can fall back to a free sketch. Keep the independent
            # action decision even when there is no complete program to compare.
            if recovered:
                capability, = recovered
                selection.failure_call = Call(capability, failure_action or failure_clause)
        choices = {name: draft.choices[name] for name, cap in selection.labels.items()
                   if (cap in selected | recovered or protected and failure_clause is None) and name in draft.choices}
        if (not selection.declared and not protected and not policies
                and len(choices) == len(selected) and 2 <= len(choices) <= 8):
            proposal = single_occurrences(draft, choices, clauses, manual, ask, selection=selection)
            return (proposal, selected) if proposal is not None else None
        labels = {name: choice.row() for name, choice in choices.items()}
        ordinary = {name: row for name, row in labels.items() if selection.labels[name] in selected}
    if not ordinary:
        return None
    blocks = read_blocks(draft, clauses, ordinary, labels, protected, policies, bool(routes), manual, ask)
    if not blocks:
        return None
    if policies:
        declared = retry_policies(clauses)
        active = {}
        for block in blocks:
            for step in block.ordinary:
                local = "retry_" + step.clause
                if local in policies and step.policy not in (local, "once"):
                    record_decision(Decision.RETRY_CONFLICT)
                    return None
                if step.policy != "once":
                    active.setdefault(step.policy, []).append(step.clause)
        # A detached policy can govern several actions. A bound on a single
        # direct command cannot migrate to a neighbouring clause or expand it.
        for key, bounds in policies.items():
            policy = declared.get(key)
            if (not policy or policy.bounds != bounds
                    or policy.operand and active.get(key) != [policy.clause]):
                record_decision(Decision.RETRY_CONFLICT)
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
        record_decision(Decision.RETRY_CONFLICT)
        return None
    evidence = {}
    if routes:
        if len(blocks) != 1 or any(counts[key] != 1 for key in routes):
            return None
        for arm in ("ordinary", "handlers"):
            names = [s.label for b in blocks for s in getattr(b, arm)]
            if len(names) != len(set(names)):
                return None
    else:
        handlers = [Call(s.label, clauses[s.clause], clause_id=s.clause) for b in blocks for s in b.handlers]
        if not recovered <= {selection.labels[call.label] for call in handlers if call.evidence == failure_clause}:
            return None
        if not supported_handlers(draft, handlers, selected, observed, ask, reviewed={failure_clause: recovered}):
            return None
        if protected and policies:
            blocks = separate_regions(draft.dialogue, blocks, clauses, ask)
        # Keep independently corroborated handler capabilities available to
        # repair even if the outcome or the subsequent input assignment fails.
        if observed - selected:
            selection.confirmed_operations = set(observed)
    if protected:
        try:
            blocks = resolve_blocks(draft.dialogue, blocks, clauses, ask, repeated=bool(routes))
        except UnresolvedCondition:
            raise
        except ValueError:
            # The outcome is still unknown. A single portable procedure can
            # retain its source inventory without inventing a disposition.
            if (not routes and policies and not selection.bindings
                    and sum(bool(b.handlers) for b in blocks) == 1
                    and not tuple(temporal_edges(list(clauses.values())))):
                def unbound(step, arm):
                    return Call(step.label, clauses[step.clause], clause_id=step.clause)
                selection.pending_program = tuple(build_program(blocks, policies, unbound))
            raise
    if routes:
        if protected:
            blocks[0] = review_terminal_action(draft.dialogue, blocks[0],
                {name: labels[name] for name in portable}, clauses, ask)
        pin_record_layout(coverage, blocks[0], routes, policies)
        table = prepare_records(draft, coverage, ask)
        if table is None:
            return None
        columns, rows = table

    def bind(step, arm):
        if routes:
            return bind_record_call(draft, routes, columns, step.label, arm, ask, evidence)
        if selection.declared:
            call = selection.declared.get(step.clause)
            if call is None or call.label != step.label:
                raise ValueError("The selected operation does not match the declared source action.")
            return call
        return Call(step.label, clauses[step.clause], clause_id=step.clause)

    program = tuple(build_program(blocks, policies, bind))

    def review_order(plan):
        # The same source constraints apply whether the first proposal was
        # admissible or inverted. A legal repair can move independent calls
        # within an arm, without changing who owns a handler or retry.
        constrained = project_regions(draft.dialogue, program, clauses) if protected or policies else program
        if constrained != program:
            selection.pin_program(constrained, observed)
        check_outline_order(plan, clauses)
        if constrained == program:
            selection.pin_program(program, observed)

    return compile_operations(draft, program, manual=manual, ask=ask,
                              rows=rows if routes else None, check_outline=review_order), observed


def atomic_inventory(draft, selected, clauses, confirmed, ask):
    """Check a short inventory against independent, single-action source clauses.

    Never introduce a name from the text into the catalog. Recover omitted
    operations only with a one-to-one assignment that preserves every original
    selection. Compound or repeated work still needs the general outline.
    """
    if (not 2 <= len(clauses) <= 8 or len(selected) >= len(clauses)
            or draft.dialogue.inputs["userAnswers"] or draft.dialogue.arguments.context):
        return selected
    remaining = [text for key, text in clauses.items() if key not in confirmed.values()]
    if not remaining or not all(bare_identifier(text) for text in remaining):
        return selected
    inventory = set(confirmed)
    for text in remaining:
        found = requested_actions(draft.dialogue, text, ask, evidence=text)
        if not found or found & inventory:
            return selected
        name, = found
        if not direct_operand(draft, name, text):
            return selected
        inventory.add(name)
    return inventory if selected <= inventory and len(inventory) == len(clauses) else selected


def instruction_order(draft, selected, clauses, confirmed, ask, *, selection=None):
    """Resolve one command per sentence before drafting.

    None means this decoder is inapplicable. An empty tuple means the evidence
    was inconclusive and the general sketch must resolve the dependencies.
    """
    if (not 2 <= len(selected) <= len(clauses) <= 8 or not selected <= draft.choices.keys()
            or draft.dialogue.inputs["userAnswers"]):
        return None
    names = sorted(selected)
    options = [*names, "other or compound"]
    prompt = ("Identify the single action commanded in each sentence. Choose other or compound for "
              "background, exclusions, or multiple actions. Are these simple commands to be executed "
              "in the order written? Use explicit reordering if a temporal dependency changes this order.")
    surplus = len(clauses) > len(selected)
    if surplus:
        # A separate prohibition does not make the positive commands unordered.
        # Never discard background, shared operands, or a compound instruction.
        options.append("prohibition only")
        prompt += (" Use prohibition only for a sentence that solely forbids an operation. "
                   "Choose other or compound for a qualification, a repeated command or a mixture "
                   "of requested and forbidden work. Compare the order of the positive instructions.")
    focus = {"sentences": clauses, "definitions": {k: draft.dialogue.capabilities[k]["description"] for k in names}}
    modes = ["listed order", "explicit reordering", "uncertain"]
    schema = record({"actions": record(dict.fromkeys(clauses, {"enum": options})), "sequence": {"enum": modes}})
    answer = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 schema, 56 + 18 * len(clauses), "source instruction order")
    actions = answer.get("actions") if isinstance(answer, dict) else None
    if (isinstance(actions, dict) and actions.keys() == clauses.keys() and answer.get("sequence") in modes
            and all(isinstance(name, str) for name in actions.values())
            and Counter(actions.values()) == Counter(names + ["prohibition only"] * (len(clauses) - len(names)))
            and all(actions.get(key) == name for name, key in confirmed.items())):
        calls = tuple(Call(actions[key], clause, clause_id=key) for key, clause in clauses.items() if actions[key] in selected)
        if ordered := temporal_order(calls, inventory=clauses.values(), selection=selection,
                                     check_partial=answer["sequence"] == modes[0]):
            return ordered
        if answer["sequence"] == modes[0]:
            return calls
    if surplus:
        return None  # The general occurrence reader handles more complex procedures.
    return independent_commands(draft, selected, clauses, confirmed, ask)


def independent_commands(draft, selected, clauses, confirmed, ask):
    """Recover a closed list before drafting, without consulting any proposed order."""
    anchored = {key: name for name, key in confirmed.items()}
    if len(anchored) != len(confirmed) or not anchored.keys() <= clauses.keys() or not confirmed.keys() <= selected:
        return ()
    remaining = {key: text for key, text in clauses.items() if key not in anchored}
    names = sorted(selected - confirmed.keys())
    if (not remaining or len(remaining) != len(names) or not all(
            any(direct_operand(draft, name, text) for name in names) for text in remaining.values())):
        return ()
    # A gate can be a prerequisite even when stated last. Never move it solely
    # because the other clauses each have a direct object.
    for key in anchored:
        prompt = ("Is this a standalone instruction at this position in a list? Choose qualified for relative "
                  "timing, conditions, references to another operation or a compound instruction.")
        answer = ask(draft.dialogue.conversation(prompt, goal=clauses[key]),
                     record({"role": {"enum": ["standalone", "qualified", "unclear"]}}), 24, "instruction independence")
        if answer != {"role": "standalone"}:
            return ()
    definitions = {name: draft.dialogue.capabilities[name]["description"] for name in names}
    prompt = ("Which single operation is directly commanded here? Choose none for prohibitions, background, "
              "and conditions. Candidate definitions: " + json.dumps(definitions))
    for key, text in remaining.items():
        answer = ask(draft.dialogue.conversation(prompt, goal=text),
                     record({"operation": {"enum": [*names, "none"]}}), 32, "remaining command evidence")
        name = answer.get("operation") if isinstance(answer, dict) else None
        if (not isinstance(name, str) or name not in definitions or name in anchored.values()
                or not direct_operand(draft, name, text)):
            return ()
        anchored[key] = name
    return tuple(Call(anchored[key], text, clause_id=key) for key, text in clauses.items())


def check_directional_pair(choice, primary, instruction, local, params):
    """Keep the grammatical object and a named destination in separate input slots.

    Punctuation in just one name is no evidence for its role. This narrow form
    only corroborates complete, already bound pairs in the installed signature.
    """
    if primary not in choice.required or local.quoted or qualified(instruction):
        return False
    match = re.match(r"[^\W\d_]+\s+([\w./:@-]+)\s+(?i:into|to|do|na|nach|in|a|hacia)\s+"
                     r"([\w./:@-]+?)(?=\s|[.!;,]?$)", instruction)
    if not match:
        return False
    subject, destination = match.groups()
    if subject == destination or not {subject, destination} <= local.atoms:
        return False
    targets = (choice.fields.keys() & {"destination", "to", "target", "recipient"}) - {primary}
    assigned = targets & params.keys()
    if len(assigned) != 1:
        return False
    target, = assigned
    if subject not in (params.get(primary), params[target]) or destination not in (params.get(primary), params[target]):
        return False  # A role name, an anaphora or an incomplete pair still needs full review.
    if params.get(primary) != subject or params[target] != destination:
        raise ValueError(f"Preserve the source relation between {primary} and {target}.")
    return True


def check_instruction_order(draft, intent, commands, ask):
    """Compare every proposal and repair against the same source-only decision."""
    if not commands:
        return
    workflows = intent["workflows"]
    nodes = workflows[0]["body"] if len(workflows) == 1 else []
    if [node.get("capability") for node in nodes] != [
            draft.dialogue.choices[cmd.label].selector["capability"] for cmd in commands]:
        raise ValueError(f"Preserve the source instruction order {[cmd.label for cmd in commands]}.")
    for node, cmd in zip(nodes, commands, strict=True):
        check_source_object(draft, cmd, [node], ask, complete=True)


def check_source_object(draft, cmd, nodes, ask, *, complete=False):
    """Match one portable source object to its candidates. Only a whole command can replace parameters."""
    nodes = [node for node in nodes if not node.get("uses")]
    if not nodes or cmd.label not in draft.choices:
        return
    if complete and len(nodes) != 1:
        raise ValueError("A complete instruction requires a single assigned operation.")
    entry = draft.dialogue.capabilities[cmd.label]
    primary = object_roles(draft.dialogue, cmd.label)
    if len(primary) != 1:
        return
    field, = primary
    choice = draft.choices[cmd.label]
    if field not in choice.fields:
        return
    local = GroundedArguments({"request": {"userText": cmd.evidence, "context": {}}, "userAnswers": []})
    if complete and check_directional_pair(choice, field, cmd.evidence, local, nodes[0]["params"]):
        return
    identifiers = local.quoted | {word for word in local.atoms if re.search(r"\w[-_./:@]\w", word)}
    if len(identifiers) != 1:
        return
    value, = identifiers
    direct = direct_operand(draft, cmd.label, cmd.evidence)
    if (complete and direct and not draft.dialogue.arguments.context and not draft.dialogue.inputs["userAnswers"]
            and set(choice.required) <= {field}):
        # One bare argument supplies one role. Inherited results and copied
        # display text need independent evidence outside this closed form.
        params = nodes[0]["params"]
        if any(params[key] != value for key in (field, *primary[field]) if key in params):
            raise ValueError(f"Resolve the source identifier for {cmd.label}.{field} against {cmd.evidence!r}.")
        nodes[0]["params"] = {field: draft.dialogue.argument_value(choice, field, {"quote": value})}
        return
    if any(node["params"].get(key) == value for node in nodes for key in (field, *primary[field])):
        return
    if not direct:
        focus = {"instruction": cmd.evidence, "definition": entry["description"], "input": field,
                 "aliases": primary[field], "identifier": value}
        question = ("Is this identifier explicitly the object supplied to this input? Exclude background, "
                    "prohibitions, other fields and references to results. Use uncertain if ambiguous.")
        reply = ask(draft.dialogue.conversation(question, goal=json.dumps(focus, ensure_ascii=False)),
                    record({"role": {"enum": ["object", "other", "uncertain"]}}), 32, "source object evidence")
        if reply == {"role": "other"}:
            return
        if reply != {"role": "object"}:
            raise ValueError("Ambiguous source identifier.")
    params = nodes[0]["params"]
    if not complete or any(key in params for key in (field, *primary[field])) or value in params.values():
        raise ValueError(f"Resolve the source identifier for {cmd.label}.{field} against {cmd.evidence!r}.")
    params[field] = draft.dialogue.argument_value(choice, field, {"quote": value})
