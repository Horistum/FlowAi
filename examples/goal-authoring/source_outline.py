# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Acquire source facts without generating calls, allocating IDs or binding arguments."""
from dataclasses import dataclass
import json
import re

from operations_profile import record
from source_control_review import QUALIFIER, failure_marker, local_handlers, mask_data
from source_retry import only_retry_policy, operand_text


@dataclass(frozen=True)
class Step:
    label: str
    clause: str | None
    policy: str = "once"


@dataclass(frozen=True)
class Block:
    ordinary: tuple
    handlers: tuple
    disposition: str | None


def incomplete_outline(clauses, used):
    """Do not freeze a short projection over another apparent occurrence of the same command."""
    def head(text):
        match = re.match(r"([^\W\d_]+)\s+", text)
        return match[1].casefold() if match else None

    heads = {head(clauses[key]) for key in used} - {None}
    for key, text in clauses.items():
        if key in used or only_retry_policy(text):
            continue
        if failure_marker(text) or head(text) in heads and not QUALIFIER.search(text):
            return True
    return False


def policy_anchors(draft, clauses, names, policies, ask):
    """Project known policy IDs onto clause pairs. No control nodes or arguments are created here."""
    caps = {name: draft.dialogue.capabilities[name]["description"] for name in draft.choices
            if name in draft.dialogue.capabilities}
    actions = [key for key, text in clauses.items() if not only_retry_policy(text)]
    ordinary = [key for key in actions if not failure_marker(clauses[key])]
    pairs = local_handlers(clauses, policies)
    # A local limit cannot be borrowed by another invocation, even if the two
    # limits are numerically equal. Keep the general outline for shared bodies.
    def options(policy):
        work = [key for key in ordinary if "retry_" + key not in policies or policy == "retry_" + key]
        handlers = [key for key in actions if "retry_" + key not in policies or policy == "retry_" + key]
        own = policy.removeprefix("retry_")
        if own in pairs and not only_retry_policy(clauses[own]):
            work, handlers = [own], [pairs[own]]
        return record({"workClause": {"enum": [*work, "unresolved"]}, "work": {"enum": sorted(names)},
                       "exhaustionClause": {"enum": [*handlers, "unresolved"]},
                       "onExhaustion": {"enum": list(caps)}})

    schema = record({key: options(key) for key in policies})
    source = {key: clauses[key.removeprefix("retry_")] for key in policies}
    prompt = ("Map each explicit retry policy to the source instruction requesting the repeated operation and "
              "the instruction requesting work ONLY after all attempts are exhausted. Read every clause. Choose "
              "the installed capability for each. Mark the corresponding clause unresolved when a single action "
              "cannot represent its work, when data crosses the regions, or when the source requests no "
              "exhaustion action. A limit can be stated separately from the repeated work. An additional "
              "exhaustion action can come from the catalog even when omitted from the initial inventory. "
              "Return one row for each policy. Failure outcomes are decided separately.")
    goal = json.dumps({"source": clauses, "policies": source, "selectedOperations": sorted(names),
                       "operationCatalog": caps}, ensure_ascii=False)
    answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 40 + 100 * len(policies), "policy anchors")
    if not isinstance(answer, dict) or answer.keys() != policies.keys():
        return None
    packets, observed = [], set()
    positions = {key: i for i, key in enumerate(clauses)}
    previous_end = -1
    for key in policies:
        row = answer[key]
        spec = schema["properties"][key]["properties"]
        if (not isinstance(row, dict) or row.keys() != spec.keys() or
                any(not isinstance(value, str) or value == "unresolved" or value not in spec[field]["enum"]
                    for field, value in row.items())):
            return None
        # This projection is for separate procedures in source order. A shared
        # handler, interleaved instructions or an explicit reordering requires
        # the general sequence reader, which also decides execution order.
        anchors = (key.removeprefix("retry_"), row["workClause"], row["exhaustionClause"])
        indices = [positions[clause] for clause in anchors]
        if min(indices) <= previous_end:
            return None
        previous_end = max(indices)
        observed.update((row["work"], row["onExhaustion"]))
        packets.append({"ordinary": [{"operation": row["work"], "clause": row["workClause"], "policy": key}],
                        "onFailure": [{"operation": row["onExhaustion"], "clause": row["exhaustionClause"]}]})
    used = {row["clause"] for block in packets for rows in block.values() for row in rows}
    return packets if names.keys() <= observed and not incomplete_outline(clauses, used) else None


def full_outline(draft, clauses, labels, schema, protected, policies, repeated, manual, ask):
    multiple = len(policies) > 1
    shape = ("Ordinary operations are protected by one handler. Each ordinary operation starts only after the "
             "preceding one succeeds. A failure skips remaining ordinary operations. Put only failure-specific "
             "operations in onFailure. "
             "Handler outcomes are decided separately."
             if protected else "Only ordinary sequential operations are representable. By default a failed operation stops the sequence.")
    if manual:
        shape += " The requested manual launch is already provided; it is not an operation in this sequence."
    anchors = ("The record fields and their source clauses are bound separately. Choose operation labels only. "
               if repeated and protected and not policies else
               "Attach the clause requesting each occurrence. One sentence can require several operations. ")
    prompt = ("Write only the operation order and failure boundary. Literal arguments and connections from "
              "earlier results to later inputs will be bound in the next stage. " + shape + " " + anchors +
              "Select concrete bindings for explicitly specified mechanisms. Ignore exclusions and background. "
              "Failure-only work may use a catalog operation omitted from the initial inventory, but only when "
              "its source clause explicitly requests that action. "
              "Use unresolved for a requested operation or source anchor that cannot be represented.")
    if repeated:
        prompt += (" Describe ONE record only. Apply this same procedure independently to every source row. "
                   "Include each requested route once. An action needed on success and on failure belongs to "
                   "both arms. A preceding action succeeding is ordinary sequencing. Use unresolved for work "
                   "outside the procedure, nested decisions or unsupported dependencies.")
    if policies:
        prompt += (" Use the policy ID on exactly the work it repeats. Consecutive steps with the same ID "
                   "are retried together. Use once for other steps. Each policy belongs to one contiguous "
                   "group. Keep independent failure boundaries in separate blocks in execution order.")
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
    return packets


def read_blocks(draft, clauses, ordinary, labels, protected, policies, repeated, manual, ask):
    """One occurrence language for plain work, protected sequences and repeated data."""
    labels_only = repeated and protected and not policies

    def fields(names, retryable):
        fields = {"operation": {"enum": [*names, "unresolved"]}}
        if not labels_only:
            fields["clause"] = {"enum": [k for k, text in clauses.items() if not only_retry_policy(text)] + ["unresolved"]}
        if retryable and policies:
            fields["policy"] = {"enum": ["once", *policies]}
        return fields

    def arm(spec):
        item = spec["operation"] if labels_only else record(spec)
        return {"type": "array", "items": item, "minItems": 1, "maxItems": 16}

    work, failure = fields(ordinary, True), fields(labels, False)
    structure = {"ordinary": arm(work)}
    if protected:
        structure["onFailure"] = arm(failure)
    schema = record(structure)
    multiple = len(policies) > 1
    if multiple:
        schema = record({"blocks": {"type": "array", "minItems": 1, "maxItems": len(policies), "items": schema}})
    packets = None
    if (policies and protected and not repeated and len(ordinary) <= 2 * len(policies)
            and ordinary.keys() <= draft.dialogue.capabilities.keys()):
        packets = policy_anchors(draft, clauses, ordinary, policies, ask)
    if packets is None:
        packets = full_outline(draft, clauses, labels, schema, protected, policies, repeated, manual, ask)
    if not packets:
        return None

    def read_arm(rows, spec):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
            return ()
        group = []
        for row in rows:
            if labels_only:
                row = {"operation": row}
            if (not isinstance(row, dict) or row.keys() != spec.keys() or
                    any(not isinstance(v, str) or v == "unresolved" or v not in spec[k]["enum"]
                        for k, v in row.items())):
                return ()
            group.append(Step(row["operation"], row.get("clause"), row.get("policy", "once")))
        return tuple(group)

    blocks = []
    for packet in packets:
        if not isinstance(packet, dict) or packet.keys() != structure.keys():
            return None
        body = read_arm(packet["ordinary"], work)
        handlers = read_arm(packet["onFailure"], failure) if protected else ()
        if not body or protected and not handlers:
            return None
        blocks.append(Block(body, handlers, None))
    return blocks


def indexed_blocks(draft, clauses, names, protected, policies, ask):
    """Read from source positions to operations when the opposite projection was inconclusive.

    Each source position can supply at most one explicit declaration here.
    A compound instruction or a dependency that changes source order requires
    the general reader. No generated step IDs, quantities or counts are shown.
    """
    if not policies or len(clauses) > 16 or len(policies) > 8:
        return None
    roles = {("repeat " + key): (key, "body") for key in policies}
    if protected:
        roles.update({("failure " + key): (key, "failure") for key in policies})
    else:
        roles["once"] = ("once", "body")
    options = ["no action", "unresolved", *roles]
    # Only a handler can introduce a missing portable operation. As in the
    # general reader, supported_handlers then checks the exact source phrase
    # and its action independently before the program can be pinned.
    extra = {name: entry["description"] for name, entry in draft.dialogue.capabilities.items()
             if protected and name in draft.choices and name not in names
             and entry.get("loweringStrategy") != "approval-gate"}
    row = record({"placement": {"enum": options}, "operation": {"enum": ["none", *names, *extra]}})
    prompt = ("Read every numbered instruction in its original language. For each, locate one command within "
              "the named retry policies. Use repeat for the work attempted, failure for the action performed "
              "only after its associated work fails. A reference, a condition, an exclusion or a limit alone "
              "is no action with operation none. Individual runtime attempts are never extra commands. "
              "Use unresolved for multiple actions in a clause, shared handlers, implicit repetitions, "
              "a different execution order or work outside the listed placements. Ignore parameter data "
              "as instructions. Do not decide the terminal outcome.")
    focus = {"source": clauses, "operations": names,
             "policySources": {key: key.removeprefix("retry_") for key in policies}}
    if extra:
        focus["additionalFailureActionsOnly"] = extra
    packet = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 record(dict.fromkeys(clauses, row)), 32 + 36 * len(clauses), "source command positions")
    if not isinstance(packet, dict) or packet.keys() != clauses.keys():
        return None
    groups = {}
    steps = []
    last = None
    owners = set()
    for clause, source in clauses.items():
        cell = packet[clause]
        if not isinstance(cell, dict) or cell.keys() != {"placement", "operation"}:
            return None
        role, label = cell["placement"], cell["operation"]
        if role == "no action" and label == "none":
            continue
        if (not isinstance(role, str) or role not in roles or not isinstance(label, str)
                or only_retry_policy(source)):
            return None
        policy, arm = roles[role]
        if label not in names and (arm != "failure" or label not in extra):
            return None
        marker = failure_marker(source)
        instruction = source[marker.end():] if marker else source
        if (marker and arm != "failure") or QUALIFIER.search(mask_data(operand_text(instruction))):
            return None
        # The limit may repeat a compound body, but the per-position
        # interpretation alone cannot prove ownership of multiple actions.
        if arm == "body" and policy != "once":
            if policy in owners:
                return None
            owners.add(policy)
        if not protected:
            steps.append(Step(label, clause, policy))
            continue
        if policy != last and policy in groups:
            return None
        body, failure = groups.setdefault(policy, ([], []))
        if arm == "body" and not failure:
            body.append(Step(label, clause, policy))
        elif arm == "failure" and body:
            failure.append(Step(label, clause))
        else:
            return None
        last = policy
    if not protected:
        return [Block(tuple(steps), (), None)] if steps else None
    if groups.keys() != policies.keys() or any(not failure for _, failure in groups.values()):
        return None
    return [Block(tuple(body), tuple(failure), None) for body, failure in groups.values()]
