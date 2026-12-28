# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Acquire source facts without generating calls, allocating IDs or binding arguments."""
from collections import Counter
from dataclasses import dataclass
import json

from operations_profile import record
from control_evidence import explicit_launch, failure_marker, outcome_span, qualified
from source_identity import bare_identifier
from source_matching import MAX_SOURCES
from source_retry import only_retry_policy, policy_text, retry_policies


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


class _ClauseCoverage:
    """Reject incomplete portable projections before an outline can constrain repairs.

    A set of capability names loses the distinction between two commands for
    the same operation. Keep the clause IDs, including identical source text.
    A repeated head can veto a narrow projection, never author an action.
    """
    def __init__(self, clauses, policies, ask, *, manual=False):
        self.clauses = clauses
        self.direct = {key: policy.clause for key, policy in retry_policies(clauses).items()
                       if policy.operand and key in policies}
        self.manual = manual
        self.ask = ask
        self.background = {}

    def only_background(self, missing):
        """A short label can resemble a command. Review it once, without the proposed outline."""
        pending = {key: self.clauses[key] for key in missing if key not in self.background}
        if len(pending) > MAX_SOURCES:
            return False
        if pending:
            roles = ["requested work", "background only", "manual trigger only", "unclear"]
            prompt = ("Classify each supplied clause independently in its own language. Requested work includes "
                      "any command to run an operation, including failure work and approvals. Use background only "
                      "for a label or fact requesting no action. Manual trigger only means launching the whole "
                      "workflow manually with no other action. Use unclear for ambiguous or incomplete evidence.")
            messages = [{"role": "system", "content": prompt},
                        {"role": "user", "content": json.dumps(pending, ensure_ascii=False)}]
            schema = record(dict.fromkeys(pending, {"enum": roles}))
            answer = self.ask(messages, schema, 32 + 14 * len(pending), "source action evidence")
            valid = (isinstance(answer, dict) and answer.keys() == pending.keys()
                     and all(role in roles for role in answer.values()))
            for key in pending:
                self.background[key] = valid and (answer[key] == "background only"
                                                  or self.manual and answer[key] == "manual trigger only")
        return all(self.background[key] for key in missing)

    def covers(self, work, handlers):
        def head(text):
            return next(iter(text.split(maxsplit=1)), "").casefold()

        ordinary, failure = Counter(work), Counter(handlers)
        heads = set()
        for key in ordinary.keys() | failure.keys():
            text = self.clauses[key]
            marker = failure_marker(text)
            instruction = text[marker.end():] if marker else text
            heads.add(head(instruction))
        missing = []
        for key, text in self.clauses.items():
            if self.background.get(key) and (ordinary[key] or failure[key]):
                return False
            if key in self.direct.values():
                if ordinary[key] != 1 or failure[key]:
                    return False
                continue
            if only_retry_policy(text):
                continue
            marker = failure_marker(text)
            if marker:
                # A terminal disposition alone is not another failure operation.
                effect = outcome_span(text[marker.end():])
                if failure and not failure[key] and (effect is None or effect[0] != 0):
                    return False
                continue
            # A qualifier inside a quoted value or a direct object such as
            # "no-7" is data. Keep real prohibitions on the command itself.
            operand = bare_identifier(text)
            if qualified(head(text) if operand else policy_text(text)) or self.manual and explicit_launch(text):
                continue
            if not ordinary[key] and not failure[key]:
                if head(text) in heads:
                    return False
                if operand:
                    missing.append(key)
            elif operand and (ordinary[key] != 1 or failure[key]):
                return False
        return self.only_background(missing)


def policy_anchors(draft, clauses, names, policies, ask, *, coverage=None):
    """Project known policy IDs onto clause pairs. No control nodes or arguments are created here."""
    caps = {name: draft.dialogue.capabilities[name]["description"] for name in draft.choices
            if name in draft.dialogue.capabilities}
    actions = [key for key, text in clauses.items() if not only_retry_policy(text)]
    ordinary = [key for key in actions if not failure_marker(clauses[key])]
    coverage = coverage or _ClauseCoverage(clauses, policies, ask)
    direct = coverage.direct
    # A local limit cannot be borrowed by another invocation, even if the two
    # limits are numerically equal. Keep the general outline for shared bodies.
    def options(policy):
        work = [key for key in ordinary if "retry_" + key not in policies or policy == "retry_" + key]
        if policy in direct:
            work = [key for key in work if key == direct[policy]]
        handlers = [key for key in actions if key not in direct.values()
                    and ("retry_" + key not in policies or policy == "retry_" + key)]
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
    if not names.keys() <= observed or not coverage.covers(
            (row["workClause"] for row in answer.values()),
            (row["exhaustionClause"] for row in answer.values())):
        return None
    return packets


def full_outline(draft, clauses, labels, schema, protected, policies, repeated, manual, ask):
    multiple = len(policies) > 1
    shape = ("Ordinary operations are protected by one handler. Each ordinary operation starts only after the "
             "preceding one succeeds. A failure skips remaining ordinary operations. Put only failure-specific "
             "operations in onFailure. "
             "Handler outcomes are decided separately."
             if protected else "Only ordinary sequential operations are representable. By default a failed operation stops the sequence.")
    if protected and policies and not repeated and not multiple:
        shape = ("List all ordinary work in execution order, including work before and after the retry. "
                 "Put only failure-specific work in onFailure. A handler explicitly for exhaustion applies "
                 "to the repeated group. A handler for any failure protects the whole sequence. "
                 "Handler outcomes are decided separately.")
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
                   "group. Each separate source command needs its own entry, even for the same operation. "
                   "Runtime attempts never add entries.")
        if multiple:
            prompt += " Keep independent failure boundaries in separate blocks in execution order."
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
    coverage = _ClauseCoverage(clauses, policies, ask, manual=manual) if policies and not repeated else None
    packets = None
    if (coverage and protected and len(ordinary) <= 2 * len(policies)
            and ordinary.keys() <= draft.dialogue.capabilities.keys()):
        packets = policy_anchors(draft, clauses, ordinary, policies, ask, coverage=coverage)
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
    if coverage and not coverage.covers(
            (step.clause for block in blocks for step in block.ordinary),
            (step.clause for block in blocks for step in block.handlers)):
        return None
    return blocks
