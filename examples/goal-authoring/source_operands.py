# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Disambiguate competing input sources against a uniquely identified operation instruction."""
from collections import Counter
import json
import re

from operations_profile import GroundedArguments, clause_literal_schema, record
from source_control_review import QUALIFIER, walk
from source_identity import object_fields, standalone, supplied_role
from source_sequence import temporal_order
from operation_graph import Call


def instruction_for(params, clauses):
    values = {v for k, v in params.items() if k != "system" and isinstance(v, str) and not v.startswith("ref:")}
    ranked = [(len(values & words.atoms), source, words) for source, words in clauses]
    best = max((score for score, _, _ in ranked), default=0)
    matches = [(source, words) for score, source, words in ranked if score == best and best]
    return matches[0] if len(matches) == 1 else None


def check_temporal_edges(body, evidence):
    """Recheck straight-line repairs independently of the model's occurrence labels."""
    if len(body) < 2 or any(n["kind"] != "operation" or "uses" in n for n in body):
        return
    unqualified = [(source, words) for source, words in evidence if not QUALIFIER.search(source)]
    anchored = []
    for node in body:
        instruction = instruction_for(node.get("params", {}), unqualified)
        if not instruction:
            return
        anchored.append(Call(node["id"], instruction[0]))
    ordered = temporal_order(anchored)
    if ordered and [call.label for call in ordered] != [call.label for call in anchored]:
        raise ValueError(f"Preserve the explicit source dependencies in order {[call.label for call in ordered]}.")


def review_result(dialogue, node, field, field_type, reference, producer, source, words, ask):
    outputs = dialogue.actions[producer["uses"]].get("outputs", {})
    original = reference.split(".", 1)[-1]
    if original not in outputs:
        return
    named = {v for v in words.atoms if v in words.quoted or re.search(r"[/:@_.-]", v)}
    pattern = r"(?<!\w)" + re.escape(field) + r"(?:\s*[:=]\s*|\s+)"
    literals = {value for value in named if re.search(pattern + re.escape(value) + r"(?!\w)", source, re.I)}
    if len(literals) == 1:
        literal, = literals
        note = (f"Sentence: {source}\nValue: {literal}\n"
                "Is this a requested operand, an excluded alternative, or merely background?")
        options = ["requested operand", "excluded alternative", "background", "unclear"]
        answer = ask(dialogue.conversation("Classify how the specified value is used in the source instruction.", goal=note),
                     record({"role": {"enum": options}}), 32, "explicit operand evidence")
        if answer == {"role": "requested operand"}:
            node["params"][field] = words.resolve({"quote": literal})
            return
        if answer not in ({"role": "excluded alternative"}, {"role": "background"}):
            raise ValueError("The source does not distinguish the supplied operand from a produced value.")
    types = sorted(set(outputs.values()))
    if field_type != "any" or len(types) < 2 or not set(types) <= {"text", "number", "boolean"}:
        return
    hints = ", ".join(f"{name} ({kind})" for name, kind in outputs.items())
    note = (f"Instruction: {source}\nReceiving input: {node['capability']}.{field}\nProducer fields: {hints}. "
            "Which type of value does the operation actually consume? Distinguish the result content from the status of its execution.")
    reply = ask(dialogue.conversation("Identify the type of data consumed by the named operation.", goal=note),
                record({"type": {"enum": [*types, "unclear"]}}), 32, "consumed output type")
    if not isinstance(reply, dict) or reply.keys() != {"type"} or reply["type"] not in [*types, "unclear"]:
        raise ValueError("Invalid source decision about the consumed output.")
    if reply["type"] in ("unclear", outputs[original]):
        return
    matches = [name for name, kind in outputs.items() if kind == reply["type"]]
    if len(matches) != 1:
        raise ValueError("Multiple producer fields have the requested result type.")
    node["params"][field] = f"ref:{producer['id']}.{matches[0]}"


def review_channel(dialogue, params, source, words, ask):
    destination = params["channel"]
    if destination.startswith("#") or destination in dialogue.arguments.context.values():
        return
    question = (f"Destination: {destination}\nSentence: {source}\nWhich source word explicitly says that this "
                "destination is a channel? Copy that word in its original language. If the text just says who to notify, return null.")
    schema = record({"channelWording": {"oneOf": [{"type": "null"}, clause_literal_schema(words)]}})
    answer = ask(dialogue.conversation("Identify an explicitly named delivery channel type. "
                                       "The recipient name itself is not evidence of a channel.", goal=question),
                 schema, 40, "channel evidence")
    if not isinstance(answer, dict) or answer.keys() != {"channelWording"}:
        raise ValueError("Invalid delivery channel evidence.")
    term = answer["channelWording"]
    if term is not None and term != destination:
        words.resolve({"quote": term})
        if term.casefold() == "channel":
            return
        question = term + "\nDoes this word denote a channel, denote an action, or convey something else?"
        meaning = ask(dialogue.conversation("Interpret a word in its original language. Classify the meaning, "
                                           "not the surrounding activity.", goal=question),
                      record({"meaning": {"enum": ["channel", "action", "other"]}}), 32, "channel wording")
        if meaning in ({"meaning": "channel"}, {"meaning": "other"}):
            return
        if meaning != {"meaning": "action"}:
            raise ValueError("Invalid meaning for the channel wording.")
    params["to"] = params.pop("channel")


def review_fixed_operands(dialogue, node, source, words, ask):
    """Check additional optional literals when one input already consumes runtime data."""
    choice = dialogue.choices[node["capability"]]
    params = node["params"]
    protected = {*choice.required, *dialogue.capabilities[node["capability"]].get("authoringAliases", {})}
    uncertain = {}
    for field, value in params.items():
        if (field in protected or not isinstance(value, str) or value.startswith("ref:") or
                value in words.quoted or value in dialogue.arguments.context.values() or
                re.search(r"[0-9_./:@-]", value) or re.search(r"(?<!\w)" + re.escape(field) + r"(?!\w)", source, re.I)):
            continue
        if value in source and not any(value in turn["answer"] for turn in dialogue.inputs["userAnswers"]):
            uncertain[field] = value
    if len(uncertain) < 2:
        return
    note = (f"Operation: {node['capability']}\nSentence: {source}\nWhich additional FIXED values does the user "
            "supply alongside the runtime result? Copy exact values only. Words describing the producing action "
            "or its returned data are not separate fixed inputs. If the result is the entire input, return an empty list.")
    schema = record({"fixed": {"type": "array", "items": clause_literal_schema(words), "maxItems": 8}})
    answer = ask(dialogue.conversation("Extract fixed input values independently of data computed during execution. "
                                      "Return JSON.", goal=note), schema, 80, "fixed inputs alongside returned data")
    if not isinstance(answer, dict) or answer.keys() != {"fixed"} or not isinstance(answer["fixed"], list):
        raise ValueError("Invalid inventory of fixed inputs.")
    for value in answer["fixed"]:
        words.resolve({"quote": value})
    for field, value in uncertain.items():
        if value not in answer["fixed"]:
            del params[field]


def remaining_mentions(dialogue, node, value, nodes, evidence):
    """Count complete source tokens after independent object assignments.

    Each primary use and each predecessor supplying the name already explains
    one occurrence. Repeated appearances inside a longer identifier do not fund
    another input. An explicitly labelled role is handled before this check.
    """
    token = standalone(value)
    count = sum(len(token.findall(text)) for text in evidence.values())
    for other in nodes.values():
        params = other.get("params", {})
        primary = object_fields(dialogue.capabilities[other["capability"]])
        if (any(params.get(field) == value for field in primary) or
                other["id"] in node.get("requires", ()) and value in params.values()):
            count -= 1
    return count


def local_translation(dialogue, entry, params, field, evidence):
    """Find the original spelling of an authorized translated field."""
    value = params[field]
    if (field not in entry.get("localizableParams", ()) or not isinstance(value, str)
            or value.startswith("ref:")):
        return None
    spellings = {term for term, meaning in dialogue.localized_terms.items() if meaning == value and term != value}
    if spellings:
        return source_spelling(entry, params, field, evidence, spellings, value)


def identity_fields(entry):
    return object_fields(entry) | {alias for names in entry.get("authoringAliases", {}).values() for alias in names}


def source_spelling(entry, params, field, evidence, spellings, meaning):
    """Require the same unique object and term evidence for a translation or a proposed role change."""
    primary = identity_fields(entry)
    identities = {v for k, v in params.items() if k in primary and isinstance(v, str) and not v.startswith("ref:")}
    if not identities or field in primary:
        return None
    owners = [(source, words) for source, words in evidence if all(words.contains_phrase(v) for v in identities)]
    if len(owners) != 1:
        return None
    source, words = owners[0]
    matches = [term for term in spellings if words.contains_phrase(term)]
    if len(matches) != 1 or len(standalone(meaning).findall(source)) > int(meaning in identities):
        return None
    term, = matches
    if (len(standalone(term).findall(source)) != 1
            or any(standalone(term).search(text) for text in identities | words.quoted)):
        return None
    return source, words, term


def check_translation_owners(dialogue, nodes, evidence):
    """Reject uniquely evidenced swaps before duplicate removal can erase an operand."""
    if not getattr(dialogue, "localized_terms", None):
        return
    groups = {}
    for node in nodes:
        if "uses" in node:
            continue
        cap, params = node["capability"], node.get("params", {})
        entry = dialogue.capabilities[cap]
        for field in params.keys() & set(entry.get("localizableParams", ())):
            value = params[field]
            if (value in dialogue.localized_terms.values()
                    and not supplied_role(dialogue, field, value)):
                groups.setdefault((cap, field), []).append(params)
    for (cap, field), rows in groups.items():
        values = [row[field] for row in rows]
        choices = set(values)
        if not 2 <= len(rows) <= 16 or len(choices) < 2:
            continue
        entry = dialogue.capabilities[cap]
        assigned = []
        for row in rows:
            # One translation may be requested for several objects. A shared
            # or ambiguous instruction cannot establish an exchange.
            owners = [value for value in choices if local_translation(
                dialogue, entry, {**row, field: value}, field, evidence)]
            if len(owners) != 1:
                break
            assigned.append(owners[0])
        if Counter(assigned) == Counter(values) and assigned != values:
            raise ValueError(f"{cap}.{field} was copied from a different source occurrence.")


def review_additional_inputs(dialogue, node, evidence, nodes, ask, instructions):
    """Check optional duplicate names and references competing with a named object."""
    name, params = node["capability"], node["params"]
    entry = dialogue.capabilities[name]
    primary = object_fields(entry)
    fixed = {params[key] for key in primary if isinstance(params.get(key), str)
             and not params[key].startswith("ref:")}
    if not fixed:
        return
    for field in list(params):
        value = params[field]
        if field in primary or not isinstance(value, str) or supplied_role(dialogue, field, value):
            continue
        # A later operation can own this literal even when the candidate omitted
        # the dependency. Check all named objects before trusting a second role.
        reused = value in fixed or any(
            value == other.get("params", {}).get(key)
            for other in nodes.values() if other is not node
            for key in object_fields(dialogue.capabilities[other["capability"]]))
        reused = reused or any(value in nodes[parent].get("params", {}).values()
                               for parent in node.get("requires", ()) if parent in nodes)
        if reused and not value.startswith("ref:"):
            # A name reused from another role needs separate evidence.
            if local_translation(dialogue, entry, params, field, instructions):
                # This occurrence has its own term. Its meaning is checked in the source language.
                continue
            if field.casefold() != value.casefold() and any(
                    standalone(field, re.I).search(text) for text in evidence.values()):
                continue
            if remaining_mentions(dialogue, node, value, nodes, evidence) <= 0:
                del params[field]
                continue
            prompt = ("Identify the sentence explicitly assigning this name to the additional role in the "
                      "receiving operation. A name used for a different input or an earlier operation is "
                      "insufficient. Return null unless the source independently specifies both roles. ")
            roles = [(other["capability"], key) for other in nodes.values()
                     for key, assigned in other.get("params", {}).items()
                     if assigned == value and (node is not other or key != field)]
            focus = {"operation": name, "additionalRole": field, "object": value,
                     "alreadyAssignedTo": roles}
        elif (value.startswith("ref:") and entry.get("authoringAliases") and
              field not in entry.get("localizableParams", ())):
            producer = nodes.get(value[4:].partition(".")[0])
            if not producer or producer.get("uses"):
                continue
            prompt = ("Identify the sentence requesting the earlier result as this additional input. A temporal "
                      "dependency or a reference to the same object is not a request for returned data. Return "
                      "null when the earlier operation only needs to finish first. ")
            focus = {"operation": name, "additionalRole": field, "producer": producer["capability"]}
        else:
            continue
        # Select a real clause ID. Do not have the model reproduce or translate a substring.
        candidates = {key: text for key, text in evidence.items()
                      if value.startswith("ref:") or standalone(value).search(text)}
        if not candidates:
            raise ValueError("Additional input evidence must occur in the request.")
        schema = record({"clause": {"oneOf": [{"type": "null"}, {"enum": list(candidates)}]}})
        focus["source"] = candidates
        answer = ask(dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                     schema, 32, "additional input evidence")
        if not isinstance(answer, dict) or answer.keys() != {"clause"}:
            raise ValueError("Invalid source evidence for an additional input.")
        clause = answer["clause"]
        if clause is None:
            del params[field]
        elif not isinstance(clause, str) or clause not in candidates:
            raise ValueError("Additional input evidence must occur in the request.")


DURATION = re.compile(r"P(?:\d+W|(?=\d|T\d)(?:\d+Y)?(?:\d+M)?(?:\d+D)?"
                      r"(?:T(?=\d)(?:\d+H)?(?:\d+M)?(?:\d+(?:\.\d+)?S)?)?)")
SHORT_DURATION = re.compile(r"\d+(?:\.\d+)?(?:ms|s|m|h|d|w)")
INTERVALS = {"retention", "duration", "ttl", "window"}


def review_duration(dialogue, node, source, words):
    """Recognize an explicit interval or an interval copied into an optional generic target."""
    name, params = node["capability"], node["params"]
    choice = dialogue.choices[name]
    intervals = choice.fields.keys() & INTERVALS
    if len(intervals) != 1 or dialogue.inputs["userAnswers"]:
        return
    field, = intervals
    amounts = {v for v in words.atoms if DURATION.fullmatch(v) or SHORT_DURATION.fullmatch(v)}
    if (len(amounts) == 1 and not dialogue.arguments.context and not words.quoted
            and not re.search(r"\b(?:not|never|instead|except|unless|if)\b", source, re.I)):
        fixed, = amounts
        label = "retention|retain(?:ing)?" if field == "retention" else field
        if re.search(rf"(?i:\b(?:{label})\b)(?:\s*[:=]\s*|\s+){re.escape(fixed)}[.!;,]?\s*$", source):
            if field in params and params[field] != fixed:
                raise ValueError(f"{name}.{field} requires its explicitly supplied interval.")
            params[field] = dialogue.argument_value(choice, field, {"quote": fixed})
    value = params.get("target")
    if ("target" in choice.required or not isinstance(value, str)
            or not (DURATION.fullmatch(value) or value == params.get(field) and SHORT_DURATION.fullmatch(value))
            or value not in words.atoms or value in words.quoted or value in dialogue.arguments.context.values()
            or re.search(r"\btarget\b", source, re.I)):
        return
    if field in params and params[field] != value:
        raise ValueError(f"Conflicting source durations for {name}.{field}.")
    params[field] = dialogue.argument_value(choice, field, {"quote": value})
    del params["target"]


def review_source_operands(dialogue, intent, sentences, ask):
    evidence = [(s, GroundedArguments({"request": {"userText": s, "context": {}}, "userAnswers": []}))
                for s in [*sentences.values(), *(t["answer"] for t in dialogue.inputs["userAnswers"])]]
    for workflow in intent["workflows"]:
        check_temporal_edges(workflow["body"], evidence)
        nodes = {node["id"]: node for node in walk(workflow["body"]) if node["kind"] == "operation"}
        check_translation_owners(dialogue, nodes.values(), evidence[:len(sentences)])
        for node in nodes.values():
            params = node.get("params", {})
            if params and "uses" not in node:
                if (dialogue.choices[node["capability"]].fields.keys() & INTERVALS
                        and (instruction := instruction_for(params, evidence))):
                    review_duration(dialogue, node, *instruction)
                review_additional_inputs(dialogue, node, sentences, nodes, ask, evidence)
            references = {key: value[4:] for key, value in params.items() if isinstance(value, str) and value.startswith("ref:")}
            name = node["capability"]
            channel = ("uses" not in node and dialogue.capabilities[name].get("category") == "communication"
                       and "to" in dialogue.choices[name].fields and "to" not in params and isinstance(params.get("channel"), str)
                       and "channel" not in references)
            if not (references or channel) or not (instruction := instruction_for(params, evidence)):
                continue
            if channel:
                review_channel(dialogue, params, *instruction, ask)
            if references and "uses" not in node:
                review_fixed_operands(dialogue, node, *instruction, ask)
            for field, ref in references.items():
                producer = nodes.get(ref.partition(".")[0], {})
                fields = (dialogue.actions[node["uses"]]["inputs"] if "uses" in node else dialogue.choices[node["capability"]].fields)
                if producer.get("uses") in dialogue.actions and fields.get(field) in ("text", "any"):
                    review_result(dialogue, node, field, fields[field], ref, producer, *instruction, ask)
