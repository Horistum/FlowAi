# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Rebind competing portable operands to the source occurrence while preserving the checked control graph."""
from collections import Counter
from copy import copy
from dataclasses import replace
import json
import re

from input_evidence import recover_required_inputs
from operations_profile import GroundedArguments, record
from source_control_review import walk
from source_identity import field_options, literal_identity
from staged_profile import SlotArguments


def named_values(arguments):
    return arguments.quoted | {atom for atom in arguments.atoms if re.search(r"[0-9_./:@-]", atom)}


# These words only trigger review. They never select an operation or a producer.
RESULT_MENTION = re.compile(
    r"\b(?:returned|created|produced|generated|emitted|vrácen\w*|vytvořen\w*|vygenerovan\w*|"
    r"erzeugt\w*|zurückgegeben\w*|devuelt[oa]s?|generad[oa]s?)\b", re.I)


def shared_result_inputs(plan, ask):
    """Resolve competing result descriptions in a clause with one named object.

    Each candidate is a pair of an installed field and a visible producer. Each
    decision is checked before any field is committed. A richer sentence stays
    with the ordinary argument binder.
    """
    dialogue = plan.dialogue
    if dialogue.arguments.context or dialogue.inputs["userAnswers"]:
        return {}
    groups = {}
    for key, slot in plan.slots.items():
        name = slot.choice.selector["capability"]
        if dialogue.capabilities[name].get("loweringStrategy") != "approval-gate":
            groups.setdefault(slot.evidence, {})[key] = slot
    bindings = {}
    for sentence, slots in groups.items():
        if not 2 <= len(slots) <= 8 or len(RESULT_MENTION.findall(sentence)) < 2:
            continue
        words = GroundedArguments({"request": {"userText": sentence, "context": {}}, "userAnswers": []})
        identifiers = named_values(words)
        if len(identifiers) != 1 or words.quoted:
            continue
        identifier, = identifiers
        options, focus, primary = {}, {}, {}
        for key, slot in slots.items():
            choice = slot.choice
            entry = dialogue.capabilities[choice.selector["capability"]]
            aliases = entry.get("authoringAliases", {})
            roles = set(choice.required) | set(aliases)
            if choice.selector.get("uses") or len(roles) != 1 or not roles <= choice.fields.keys():
                break
            primary[key], = roles
            extra = choice.fields.keys() - roles - {alias for names in aliases.values() for alias in names}
            options[key] = {field + " from " + ref: (field, ref)
                            for field in sorted(extra) for ref in plan.sources(slot, field)}
            if not options[key]:
                break
            focus[key] = {"operation": choice.selector["capability"], "definition": entry["description"],
                          "objectField": primary[key], "choices": [*options[key], "unresolved"],
                          "availableResults": {
                              ref: plan.slots[ref.partition(".")[0]].choice.selector for ref in slot.sources}}
        else:
            prompt = ("Which earlier value is consumed in addition to the named object in each operation? "
                      "Choose the specific receiving field and producer. A result description is not a literal. "
                      "Use unresolved unless each operation acts on the same supplied object and takes exactly "
                      "one additional result. Select unresolved for any further supplied inputs.")
            packet = {"instruction": sentence, "object": identifier, "consumers": focus,
                      "output": "Map each consumer ID to one exact choice from that consumer's list."}
            schema = record({k: {"enum": [*choices, "unresolved"]} for k, choices in options.items()})
            decisions = ask(dialogue.conversation(prompt, goal=json.dumps(packet, ensure_ascii=False)),
                            schema, 32 + 24 * len(slots), "shared result inputs")
            if not isinstance(decisions, dict) or decisions.keys() != options.keys():
                raise ValueError("Incomplete compound result decisions.")
            if any(not isinstance(value, str) or value not in {*options[k], "unresolved"}
                   for k, value in decisions.items()):
                raise ValueError("An input needs a compatible visible source result.")
            if "unresolved" in decisions.values():
                continue
            for key, decision in decisions.items():
                field, ref = options[key][decision]
                bindings[key] = {primary[key]: {"quote": identifier}, field: {"from": ref}}
    return bindings


def review_result_descriptions(layout, proposal, clauses, ask):
    """Catch source descriptions that survived literal or localization review.

    Use a shared object as an independent anchor when the sketch has no clause
    annotations. Only replace the affected calls. Preserve unrelated reviews,
    bindings and the original visibility graph.
    """
    original = layout["plan"]
    dialogue = original.dialogue
    sentences = [s for s in clauses.values() if len(RESULT_MENTION.findall(s)) >= 2]
    if (not sentences or dialogue.arguments.context or dialogue.inputs["userAnswers"]
            or any(slot.choice.selector.get("uses") for slot in original.slots.values())):
        return
    nodes = {node["id"]: node for flow in proposal["normalizedIntent"]["workflows"]
             for node in walk(flow["body"]) if node["kind"] == "operation"}
    if nodes.keys() != original.slots.keys():
        raise ValueError("Result review requires the original operation occurrences.")
    plan = copy(original)
    plan.slots = {key: replace(slot, evidence="") for key, slot in original.slots.items()}
    descriptions = {}
    for sentence in sentences:
        words = GroundedArguments({"request": {"userText": sentence, "context": {}}, "userAnswers": []})
        identifiers = named_values(words)
        if len(identifiers) != 1 or words.quoted:
            continue
        identifier, = identifiers
        consumers = {}
        for key, slot in plan.slots.items():
            entry = dialogue.capabilities[slot.choice.selector["capability"]]
            primary = set(slot.choice.required) | set(entry.get("authoringAliases", {}))
            params = nodes[key]["params"]
            if not any(params.get(role) == identifier for role in primary):
                continue
            consumers[key] = {field for field, value in params.items()
                              if field not in primary and isinstance(value, str) and " " in value
                              and words.contains_phrase(value) and RESULT_MENTION.search(value)}
        if len(consumers) < 2 or not any(consumers.values()):
            continue
        for key in consumers:
            if plan.slots[key].evidence:
                raise ValueError("Ambiguous instruction for a returned value.")
            plan.slots[key].evidence = sentence
            descriptions[key] = consumers[key]
    expected = {key for key, slot in plan.slots.items() if slot.evidence}
    if not expected:
        return
    reviewed = shared_result_inputs(plan, ask)
    if reviewed.keys() != expected:
        raise ValueError("Resolve the returned values as references to their visible producers, not copied phrases.")
    rebuilt = plan.reply(layout["fields"] | reviewed)["normalizedIntent"]
    checked = {node["id"]: node for flow in rebuilt["workflows"]
               for node in walk(flow["body"]) if node["kind"] == "operation" and node["id"] in reviewed}
    # A result decision can replace copied prose. It cannot revoke an
    # independent input, redirect a real edge or revive a stale sketch value.
    # Check every replacement before changing even one consumer.
    for key, replacement in checked.items():
        previous = nodes[key]
        sentence = plan.slots[key].evidence
        identifier, = (value["quote"] for value in reviewed[key].values() if "quote" in value)
        params = replacement["params"]
        for field, value in previous["params"].items():
            if field in descriptions[key]:
                continue
            if field in params:
                if literal_identity(params[field]) != literal_identity(value):
                    raise ValueError("A result review cannot replace an independently bound input.")
                continue
            if (value == identifier and sentence.count(identifier) == 1
                    and not re.search(r"(?<!\w)" + re.escape(field) + r"(?!\w)", sentence, re.I)):
                continue  # An unrequested duplicate of the object is not another input.
            params[field] = value
        if "requires" in previous:
            replacement["requires"] = list(dict.fromkeys([*previous["requires"], *replacement.get("requires", ())]))
    for key in reviewed:
        nodes[key].update(checked[key])


def needs_source_binding(plan, fields, optional):
    if not 2 <= len(plan.slots) <= 8 or any(slot.choice.selector.get("uses") for slot in plan.slots.values()):
        return False
    if any("sourceTerm" in value or "context" in value for args in fields.values() for value in args.values()):
        return False
    if len(RESULT_MENTION.findall(plan.dialogue.inputs["request"]["userText"])) >= 2:
        return True
    roles = {}
    for args in fields.values():
        for field, value in args.items():
            literal = value.get("quote")
            if isinstance(literal, str):
                roles.setdefault(literal, set()).add(field)
    uses_result = any("from" in value for args in fields.values() for value in args.values())
    ambiguous_edges = any(
        field in plan.dialogue.capabilities[slot.choice.selector["capability"]].get("authoringAliases", {})
        and value.get("from") in slot.sources
        and any(other != field and value["from"] in plan.sources(slot, other) for other in slot.choice.fields)
        for key, slot in plan.slots.items() for field, value in fields[key].items())
    return (ambiguous_edges or uses_result and bool(named_values(plan.dialogue.arguments) - roles.keys())
            or any(len(names) > 1 for names in roles.values())
            or any(row.get("quantities") or row.get("unavailableResult") or row.get("incompleteComposition")
                   for row in optional.values()))


def result_inputs(plan, key, ask):
    slot = plan.slots[key]
    names, hint = field_options(slot.choice.fields, "unused")
    options = {ref: [code for code, field in names.items() if ref in plan.sources(slot, field)] for ref in slot.sources}
    options = {ref: fields for ref, fields in options.items() if fields}
    if not options:
        raise ValueError(f"{key} requests a result but has no compatible visible producer.")
    schema = record({ref: {"enum": [*fields, "unused"]} for ref, fields in options.items()})
    producers = {ref: {"operation": plan.slots[ref.partition(".")[0]].choice.selector["capability"],
                       "instruction": plan.slots[ref.partition(".")[0]].evidence} for ref in options}
    prompt = ("Which visible producer supplies the requested data? For each producer choose the receiving input "
              "or unused. Distinguish the object being operated on from an expected state or condition. "
              "A step that merely precedes another does not supply data. "
              "Read the original source instruction. Output names and producing operations: " + json.dumps(producers)
              + "\nReceiving operation: " + slot.choice.row() + hint)
    answers = ask(plan.dialogue.conversation(prompt, goal=slot.evidence), schema, 32 + 12 * len(options), "producer input binding")
    if not isinstance(answers, dict) or answers.keys() != options.keys():
        raise ValueError("Incomplete source decisions about available results.")
    bindings = {}
    for ref, code in answers.items():
        if code == "unused":
            continue
        if code not in options[ref] or names[code] in bindings:
            raise ValueError("Conflicting input bindings for a requested result.")
        bindings[names[code]] = {"from": ref}
    return bindings


def apply_results(slot, key, packet, bindings, *, dialogue, ask):
    """Combine the independently selected result edges with the literal argument response."""
    if not isinstance(packet, dict) or packet.keys() != {key} or not isinstance(packet[key], dict):
        raise ValueError("Invalid source argument response.")
    args = packet[key]
    if slot.optional_only:
        rows = args.get("bindings")
        if not isinstance(rows, list) or any(not isinstance(row, dict) or row.keys() != {"field", "value"}
                                             or not isinstance(row["field"], str) for row in rows):
            raise ValueError("Invalid source argument bindings.")
        args = {row["field"]: row["value"] for row in rows}
        if len(args) != len(rows):
            raise ValueError("Duplicate literal bindings for one input.")
    if any(isinstance(value, dict) and "from" in value and value != bindings.get(field)
           for field, value in args.items()):
        raise ValueError("The candidate added an unrequested data source.")
    combined = dict(args)
    evidence = GroundedArguments({"request": {"userText": slot.evidence, "context": {}}, "userAnswers": []})
    explicit_names = named_values(evidence)
    for field, ref in bindings.items():
        value = args.get(field)
        literal = value.get("quote") if isinstance(value, dict) else value
        if isinstance(literal, str) and literal in explicit_names:
            roles = ["named literal", "value returned during the run", "unclear"]
            question = (f"Sentence: {slot.evidence}\nNamed operand: {literal}\n"
                        "Does this instruction use the named operand itself or data produced by the previous action?")
            answer = ask(dialogue.conversation("Identify the source of the operation input.", goal=question),
                         record({"use": {"enum": roles}}), 40, "competing result and literal")
            if not isinstance(answer, dict) or answer.keys() != {"use"} or answer["use"] not in roles[:2]:
                raise ValueError(f"The request does not resolve the literal and returned value for {key}.{field}.")
            if answer["use"] == roles[0]:
                continue
        combined[field] = ref
    if slot.optional_only:
        return {key: {"bindings": [{"field": field, "value": value} for field, value in combined.items()]}}
    return {key: combined}


def align_clause_ids(dialogue, names, clauses, known, ask):
    """Locate each materialized call without using its generated operands as evidence."""
    remaining = {key: name for key, name in names.items() if key not in known}
    schema = record({key: {"enum": [*clauses, "unresolved"]} for key in remaining})
    anchor_messages = dialogue.conversation(
        "Identify the exact source clause that requests each operation occurrence in this sequence. A later "
        "reference to an action is not its instruction. Use unresolved when there is no such clause. "
        "Operation occurrences: " + json.dumps(remaining) + "; clauses: " + json.dumps(clauses, ensure_ascii=False))
    anchors = ask(anchor_messages, schema, 32 + 12 * len(remaining), "operation source alignment") if remaining else {}
    if (not isinstance(anchors, dict) or anchors.keys() != remaining.keys()
            or any(not isinstance(value, str) or value not in {*clauses, "unresolved"} for value in anchors.values())):
        raise ValueError("Invalid source alignment for workflow operations.")
    if "unresolved" in anchors.values():
        raise ValueError("An operation in the workflow lacks a source instruction.")
    return known | anchors


def complete_missing_arguments(plan, key, packet, ask):
    """Recheck explicit missing markers after resolving all producer roles.

    An omitted key or malformed value is not a request to repair the packet.
    No earlier source decision can be revoked or expanded with another edge.
    """
    slot = plan.slots[key]
    choice = slot.choice
    dialogue = plan.dialogue
    if (not choice.required or not slot.evidence or dialogue.arguments.context or dialogue.inputs["userAnswers"]
            or dialogue.capabilities[choice.selector["capability"]].get("loweringStrategy") == "approval-gate"
            or not isinstance(packet, dict) or packet.keys() != {key} or not isinstance(packet[key], dict)):
        return packet
    fields = packet[key]
    if not set(choice.required) <= fields.keys() <= choice.fields.keys():
        return packet
    missing = {name for name, value in fields.items()
               if isinstance(value, dict) and value.keys() == {"missing"} and value["missing"] is True}
    if not missing or not missing <= set(choice.required):
        return packet
    local = GroundedArguments({"request": {"userText": slot.evidence, "context": {}}, "userAnswers": []})
    assigned = {}
    for name, value in fields.items():
        if name in missing or (value is None and name not in choice.required):
            continue
        if isinstance(value, str):
            value = {"quote": value}
        if isinstance(value, dict) and value.keys() == {"quote"}:
            dialogue.argument_value(choice, name, value)
        elif not (isinstance(value, dict) and value.keys() == {"from"} and value["from"] in plan.sources(slot, name)):
            return packet
        assigned[name] = value
    # Producer review already settled every eligible result. A second offer
    # here could resurrect an output explicitly declined by that review.
    additions = recover_required_inputs(plan, slot, assigned, local, {}, ask)
    return {key: fields | additions} if additions else packet


def bind_source_slots(draft, layout, clauses, ask, *, known_clauses=None):
    names = {key: slot.choice.selector["capability"] for key, slot in layout.slots.items()}
    if all(slot.evidence for slot in layout.slots.values()):
        # A structured outline has already chosen the source clause for every occurrence.
        evidence = {key: slot.evidence for key, slot in layout.slots.items()}
    else:
        known = {key: known_clauses[name] for key, name in names.items()
                 if known_clauses and name in known_clauses and list(names.values()).count(name) == 1}
        anchors = align_clause_ids(draft.dialogue, names, clauses, known, ask)
        evidence = {key: clauses[clause] for key, clause in anchors.items()}
    if len({(names[key], clause) for key, clause in evidence.items()}) != len(names):
        return None  # Multiple occurrences in the same clause need finer source anchors.
    plan = copy(layout)
    choices = {tuple(sorted(choice.selector.items())): choice for choice in draft.choices.values()}
    plan.slots = {key: replace(slot, choice=choices[tuple(sorted(slot.choice.selector.items()))], evidence=evidence[key])
                  for key, slot in layout.slots.items()}
    shared = shared_result_inputs(plan, ask)
    result_roles, result_only, literal_evidence = {}, set(), {}
    for key, slot in plan.slots.items():
        if key in shared:
            continue
        name = slot.choice.selector["capability"]
        entry = plan.dialogue.capabilities[name]
        # An approval's optional prompt is display text. A neighbouring consumer in the
        # same sentence cannot turn the gate into a consumer of a runtime value.
        if entry.get("loweringStrategy") == "approval-gate" and slot.choice.fields.keys() <= {"message"}:
            slot.sources = {}
        if not slot.sources:
            continue
        kinds = ["supplied operands", "runtime result", "both kinds of data"]
        message = draft.dialogue.conversation(
            "Does this operation require the value actually produced by earlier work in this run? A name such "
            "as a resource, destination or object supplied directly is fixed data. After, then, on success and "
            "prerequisites express ordering only. An instruction to use the produced identity, contents or "
            "returned state requires runtime data. Choose the respective kind for this specific source instruction, "
            "independently of other workflow operations in this sentence. Decide only for "
            + name + " (" + entry["description"] + ").", goal=slot.evidence)
        answer = ask(message, record({"source": {"enum": kinds}}), 32, "result source alignment")
        if not isinstance(answer, dict) or answer.keys() != {"source"} or answer["source"] not in kinds:
            raise ValueError("Invalid source decision for a workflow result.")
        if answer["source"] == "supplied operands":
            slot.sources = {}
        else:
            bindings = result_inputs(plan, key, ask)
            if bindings:
                result_roles[key] = bindings
                if answer["source"] == "runtime result":
                    evidence = GroundedArguments({"request": {"userText": slot.evidence, "context": {}}, "userAnswers": []})
                    if not named_values(evidence):
                        result_only.add(key)
            else:
                # The two source decisions disagree. A fixed input is admissible only
                # if independent binding recovers an explicit identifier from THIS instruction.
                evidence = GroundedArguments({"request": {"userText": slot.evidence, "context": {}}, "userAnswers": []})
                identifiers = named_values(evidence)
                if not identifiers:
                    raise ValueError("The source requests output data but no compatible producer was selected.")
                slot.sources = {}
                literal_evidence[key] = identifiers
    binder = SlotArguments(plan)
    sharing = Counter(slot.evidence for slot in plan.slots.values())
    while binder.key is not None:
        key = binder.key
        slot = plan.slots[key]
        if key in shared:
            response = binder.store(shared[key])
            if response is not None:
                return response
            continue
        if key in result_only:
            packet = {key: {"bindings": []} if slot.optional_only else {}}
        else:
            # Result roles are already fixed. Ask only for literal operands, then
            # put back the true source scope before validating the complete plan.
            sources = slot.sources
            try:
                if key in result_roles:
                    slot.sources = {}
                packet = ask(binder.messages(), binder.schema(), 200, "source argument binding")
            finally:
                slot.sources = sources
        if key in result_roles:
            packet = apply_results(slot, key, packet, result_roles[key], dialogue=plan.dialogue, ask=ask)
        if sharing[slot.evidence] == 1 and key not in result_only:
            packet = complete_missing_arguments(plan, key, packet, ask)
        response = binder.accept(packet)
        if key in literal_evidence and key in binder.fields:
            named = {v if isinstance(v, str) else v.get("quote") for v in binder.fields[key].values()
                     if isinstance(v, str) or isinstance(v, dict) and isinstance(v.get("quote"), str)}
            if not named.intersection(literal_evidence[key]):
                raise ValueError("The source supplier was unresolved and the operation selected no explicit source identifier.")
        if response is not None:
            if "normalizedIntent" not in response:
                raise ValueError("The source instruction does not supply a required operation input.")
            return response
    raise ValueError("The source-bound workflow could not be completed.")
