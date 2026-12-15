"""Acquire source facts without generating calls, allocating IDs or binding arguments."""
from dataclasses import dataclass
import json

from operations_profile import record
from source_retry import only_retry_policy
from source_control_review import handler_outcome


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


def label_order(draft, labels, ask):
    """For row bindings only ordering is unknown. Argument evidence is collected per field."""
    actions = {"type": "array", "maxItems": 16, "items": {"enum": list(labels)}}
    schema = {"oneOf": [record({"differentProcedure": {"const": True}}),
                        record({"ordinary": actions, "onFailure": actions, "disposition": {"enum": ["recover", "propagate"]}})]}
    prompt = ("Design ONE independent record's execution. Give its actions in order. Later ordinary actions "
              "run only after earlier ones succeed. Failure-only work belongs to onFailure. Use recover when "
              "another independent record must proceed after a failure. Include only explicitly requested "
              "work. Use differentProcedure if the goal requires any work outside the per-record procedure, "
              "nested controls, runtime output data, or multiple calls to the same route per record. Available "
              "operations:\n" + "\n".join(labels.values()))
    answer = ask(draft.dialogue.conversation(prompt), schema, 180, "operation order")
    if not isinstance(answer, dict) or answer.keys() != {"ordinary", "onFailure", "disposition"}:
        return None
    packet = {"afterHandling": answer["disposition"]}
    for key in ("ordinary", "onFailure"):
        if not isinstance(answer[key], list):
            return None
        packet[key] = [{"operation": name} for name in answer[key]]
    return [packet]


def policy_anchors(draft, clauses, names, policies, ask):
    """Project known policy IDs onto clause pairs. No control nodes or arguments are created here."""
    caps = {name: draft.dialogue.capabilities[name]["description"] for name in draft.choices
            if name in draft.dialogue.capabilities}
    work_clauses = [key for key, text in clauses.items() if not only_retry_policy(text)]
    schema = record({key: record({"workClause": {"enum": [*work_clauses, "unresolved"]}, "work": {"enum": sorted(names)},
                                  "exhaustionClause": {"enum": [*clauses, "unresolved"]}, "onExhaustion": {"enum": list(caps)},
                                  "afterHandling": {"enum": ["propagate", "recover"]}})
                     for key in policies})
    source = {key: clauses[key.removeprefix("retry_")] for key in policies}
    prompt = ("Map each explicit retry policy to the source instruction requesting the repeated operation and "
              "the instruction requesting work ONLY after all attempts are exhausted. Read every clause. Choose "
              "the installed capability for each. Mark the corresponding clause unresolved when a single action "
              "cannot represent its work, when data crosses the regions, or when the source requests no "
              "exhaustion action. A limit can be stated separately from the repeated work. An additional "
              "exhaustion action can come from the catalog even when omitted from the initial inventory. "
              "Use propagate for a failed run, recover for continuation. Return one row for each policy.")
    goal = json.dumps({"source": clauses, "policies": source, "selectedOperations": sorted(names),
                       "operationCatalog": caps}, ensure_ascii=False)
    answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 40 + 100 * len(policies), "policy anchors")
    if not isinstance(answer, dict) or answer.keys() != policies.keys():
        return None
    packets = []
    for key in policies:
        row = answer[key]
        if not isinstance(row, dict) or row.keys() != schema["properties"][key]["properties"].keys():
            return None
        if "unresolved" in row.values():
            return None
        packets.append({"ordinary": [{"operation": row["work"], "clause": row["workClause"], "policy": key}],
                        "onFailure": [{"operation": row["onExhaustion"], "clause": row["exhaustionClause"]}],
                        "afterHandling": row["afterHandling"]})
    return packets


def full_outline(draft, clauses, labels, schema, protected, policies, repeated, manual, ask):
    multiple = len(policies) > 1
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
    if repeated:
        prompt += (" Describe ONE record only. Apply this same procedure independently to every source row. "
                   "Include each requested route once. Use unresolved for work outside the procedure.")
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
        return {"type": "array", "items": record(spec), "minItems": 1, "maxItems": 16}

    work, failure = fields(ordinary, True), fields(labels, False)
    structure = {"ordinary": arm(work)}
    if protected:
        structure.update(onFailure=arm(failure), afterHandling={"enum": ["recover", "propagate"]})
    schema = record(structure)
    multiple = len(policies) > 1
    if multiple:
        schema = record({"blocks": {"type": "array", "minItems": 1, "maxItems": len(policies), "items": schema}})
    # Restrict the model to missing facts. The same arm validator, occurrence checks,
    # bindings and compiler handle the full outline and both smaller projections.
    if labels_only:
        packets = label_order(draft, labels, ask)
    else:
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
        disposition = packet.get("afterHandling")
        if not body or protected and (not handlers or disposition not in ("recover", "propagate")):
            return None
        if protected:
            # Multiple handlers need separate evidence. Never copy a terminal policy across regions.
            owned = {step.clause: clauses[step.clause] for step in handlers if step.clause}
            disposition = handler_outcome(clauses if len(packets) == 1 else owned) or disposition
        blocks.append(Block(body, handlers, disposition))
    return blocks
