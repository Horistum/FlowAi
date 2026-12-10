"""Bind explicit retry policies to independent work and exhaustion instructions."""
import json

from anchored_arguments import bind_anchored_arguments
from operations_profile import record
from staged_profile import OperationFields


def retry_procedure(draft, selected, clauses, ask):
    """Offer the compact representation only when every requested operation fits its control graph."""
    policies = draft.source_retries
    if not policies or len(policies) > 8:
        return None
    caps = {name: draft.dialogue.capabilities[name]["description"] for name in draft.choices
            if name in draft.dialogue.capabilities}
    if not selected or not selected <= caps.keys():
        return None
    instructions = list(clauses)
    schema = record({key: record({"workClause": {"enum": instructions}, "work": {"enum": sorted(selected)},
                                  "exhaustionClause": {"enum": instructions}, "onExhaustion": {"enum": list(caps)},
                                  "afterHandling": {"enum": ["propagate", "recover"]}})
                     for key in policies})
    schema = {"oneOf": [schema, record({"differentProcedure": {"const": True}})]}
    source = {key: clauses[key.removeprefix("retry_")] for key in policies}
    prompt = ("Map each explicit retry policy to the source instruction requesting the repeated operation and "
              "the instruction requesting work ONLY after all attempts are exhausted. Read every clause. Choose "
              "the installed capability for each. Report a differentProcedure if these regions cannot express ALL "
              "requested work, if either arm needs several actions, if there is cross-region data, if an installed "
              "implementation is required, or if any policy lacks an exhaustion action. Use propagate unless the "
              "author asks to recover or continue. Exclusions and background are not actions. A limit can be in "
              "a different clause from the repeated operation. Bind exhaustion work even if it is missing from "
              "the initial selection. Return a row per policy.")
    goal = json.dumps({"source": clauses, "policies": source, "selectedOperations": sorted(selected),
                       "operationCatalog": caps}, ensure_ascii=False)
    packet = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 40 + 100 * len(policies), "retry procedure")
    if packet == {"differentProcedure": True} or not isinstance(packet, dict) or packet.keys() != policies.keys():
        return None
    body, anchored, observed = [], set(), set()
    for key, (count, delay) in policies.items():
        row = packet[key]
        if (not isinstance(row, dict) or row.keys() != {"workClause", "work", "exhaustionClause", "onExhaustion", "afterHandling"}
                or not all(isinstance(value, str) for value in row.values())
                or row["work"] not in selected or row["onExhaustion"] not in caps
                or row["workClause"] not in clauses or row["exhaustionClause"] not in clauses
                or row["afterHandling"] not in ("recover", "propagate")):
            return None
        work, handler = (row["workClause"], row["work"]), (row["exhaustionClause"], row["onExhaustion"])
        if work in anchored or handler in anchored or work == handler:
            return None
        anchored.update((work, handler))
        observed.update((work[1], handler[1]))
        repeated = {"retry": [{"do": work[1], "for": clauses[work[0]]}], "maxAttempts": count, "delaySeconds": delay}
        body.append({"attempt": [repeated], "onFailure": [{"do": handler[1], "for": clauses[handler[0]]}],
                     "disposition": row["afterHandling"]})
    if not selected <= observed:
        return None
    for clause, cap in sorted(anchored):
        if cap in selected:
            continue
        if draft.dialogue.capabilities[cap].get("loweringStrategy") == "approval-gate":
            return None
        prompt = ("Does this source instruction actually request the following operation after exhaustion? "
                  "A failure or timeout alone does not request another operation. "
                  "Operation: " + cap + ". " + caps[cap])
        verdict = ask(draft.dialogue.conversation(prompt, goal=clauses[clause]),
                      record({"requested": {"type": "boolean"}}), 32, "exhaustion work")
        if verdict != {"requested": True}:
            return None
    plan = OperationFields(draft.dialogue, {"manual": False, "body": body})
    proposal = bind_anchored_arguments(draft, plan, ask)
    return proposal, observed
