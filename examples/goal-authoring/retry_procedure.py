"""Bind explicit retry policies to independent work and exhaustion instructions."""
import json

from operations_profile import GroundedArguments, record
from source_slots import named_values
from staged_profile import OperationFields, SlotArguments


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
    schema = {"oneOf": [record({"differentProcedure": {"const": True}}), schema]}
    source = {key: clauses[key.removeprefix("retry_")] for key in policies}
    prompt = ("Map each explicit retry policy to the source instruction requesting the repeated operation and "
              "the instruction requesting work ONLY after all attempts are exhausted. Read every clause. Choose "
              "the installed capability for each. Report a differentProcedure if these regions cannot express ALL "
              "requested work, if either arm needs several actions, if there is cross-region data, if an installed "
              "implementation is required, or if any policy lacks an exhaustion action. Use propagate unless the "
              "author asks to recover or continue. Exclusions and background are not actions. A limit can be in "
              "a different clause from the repeated operation. Source clauses: " + json.dumps(clauses, ensure_ascii=False)
              + "\nRetry policies: " + json.dumps(source, ensure_ascii=False)
              + "\nSelected workflow operations: " + json.dumps(sorted(selected))
              + "\nRegistered portable operations (an independently requested exhaustion action may be missing from the first selection): "
              + json.dumps(caps, ensure_ascii=False))
    packet = ask(draft.dialogue.conversation(prompt), schema, 40 + 100 * len(policies), "retry procedure")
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
    for slot in plan.slots.values():
        slot.choice = draft.choices[slot.choice.selector["capability"]]
    fields = SlotArguments(plan)
    while fields.key is not None:
        slot = plan.slots[fields.key]
        messages = fields.messages()
        cap = slot.choice.selector["capability"]
        messages[0] = {**messages[0], "content": messages[0]["content"] + "\nOperation definition: " + caps[cap]
                       + " Copy explicitly supplied operands for THIS operation. Retry bounds and failure "
                         "disposition already belong to the enclosing control. A notification need not have "
                         "any custom subject or body unless the author asks for its wording."}
        key = fields.key
        proposal = fields.accept(ask(messages, fields.schema(), 200, "retry operation inputs"))
        if key in fields.fields:
            local = GroundedArguments({"request": {"userText": slot.evidence, "context": {}}, "userAnswers": []})
            for field, value in fields.fields[key].items():
                resolved = draft.dialogue.argument_value(slot.choice, field, value)
                if (isinstance(resolved, str) and resolved in named_values(draft.dialogue.arguments)
                        and resolved not in local.atoms and any(
                            other is not slot and other.choice == slot.choice and resolved in other.evidence
                            for other in plan.slots.values())):
                    raise ValueError(f"{key}.{field} is taken from a different operation's instruction.")
        if proposal is not None:
            return (proposal, observed) if "normalizedIntent" in proposal else None
    return None
