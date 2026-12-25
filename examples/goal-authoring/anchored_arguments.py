# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bind a source-aligned outline using the installed input and output contracts."""
from collections import Counter
from dataclasses import replace
import json
import re

from operations_profile import GroundedArguments, clause_literal_schema, record
from source_slots import shared_result_inputs
from source_result_roles import review_literal_roles, review_result_roles
from source_identity import argument_signature, direct_operand, identifiers, review_object


def operand_instructions(plan, ask):
    """Bind separate comma-delimited instructions only when each supplies identifiable data."""
    def wording(text):
        return GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []})

    def names_data(text):
        words = wording(text)
        return bool(words.quoted) or any(re.search(r"\d|\w[-_./:@]\w", word) for word in words.atoms)

    groups = {}
    for key, slot in plan.slots.items():
        groups.setdefault(slot.evidence, {})[key] = slot
    scoped = {}
    for sentence, slots in groups.items():
        if not 2 <= len(slots) <= 8 or not all(slot.choice.fields for slot in slots.values()):
            continue
        parts = re.split(r",\s+", sentence)
        if len(parts) != len(slots):
            continue
        if any(re.search(r",\s+", value) for value in wording(sentence).quoted):
            continue
        # A coordinated instruction with a shared operand needs the complete
        # sentence. Only separate fragments that each name their own data.
        fragments = {f"part{i}": part for i, part in enumerate(parts, 1)}
        if not all(names_data(part) for part in parts):
            continue
        focus = {"original": sentence, "parts": fragments,
                 "operations": {key: slot.choice.selector for key, slot in slots.items()}}
        prompt = ("Which complete source instruction supplies the inputs to each operation? Assign each part "
                  "once only if it is a separate command with its own inputs. Use shared if one part just "
                  "modifies another, a condition applies to both, or operands are shared across the parts.")
        options = {"enum": [*fragments, "shared"]}
        reply = ask(plan.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                    record(dict.fromkeys(slots, options)), 32 + 12 * len(slots), "compound argument scope")
        if (isinstance(reply, dict) and reply.keys() == slots.keys()
                and all(isinstance(x, str) for x in reply.values()) and set(reply.values()) == fragments.keys()):
            scoped.update({key: fragments[part] for key, part in reply.items()})
    return scoped


def unassigned_terms(local, args):
    """Keep quoted compounds intact and distinct identifiers independent."""
    occupied = {value.get("quote", value.get("sourceTerm")) for value in args.values()} - {None}
    for phrase in occupied - local.quoted:
        if len(phrase.split()) > 1:
            parts = GroundedArguments({"request": {"userText": phrase, "context": {}}, "userAnswers": []})
            occupied.update(parts.atoms - {phrase})
    return sorted(word for word in identifiers(local) - occupied if len(word) <= 2048 and local.independent_literal(word))


def recover_empty_inputs(draft, slot, local, localizable, ask):
    """Reverse the extraction question when a model discarded every field of a named operation."""
    choice = slot.choice
    capability = choice.selector["capability"]
    entry = draft.dialogue.capabilities[capability]
    if entry.get("loweringStrategy") == "approval-gate":
        return {}
    operation = ("notification" if entry.get("category") == "communication" else
                 "verification" if "criteria" in localizable else "operation")
    terms = [word for word in unassigned_terms(local, {}) if word in slot.evidence]
    if not 1 <= len(terms) <= 8:
        return {}
    args = {}
    options = [*choice.fields, "unused"]
    for term in terms:
        question = (f"Sentence: {slot.evidence}\nTerm: {term}\n"
                    f"Which {operation} field does this term supply?")
        answer = ask(draft.dialogue.conversation("Identify the argument supplied by the specified term.", goal=question),
                     record({"field": {"enum": options}}), 32, "named input role")
        if not isinstance(answer, dict) or answer.keys() != {"field"} or answer["field"] not in options:
            raise ValueError("Invalid source role for a named input.")
        field = answer["field"]
        if field != "unused":
            if field in args:
                raise ValueError(f"Distinct operands compete for {capability}.{field}.")
            args[field] = {"quote": term}
    return args


def recover_required_inputs(plan, slot, args, local, outputs, ask):
    """Review an incomplete multi-input signature once, preserving existing assignments."""
    choice = slot.choice
    if any("quote" in value and not local.independent_literal(value["quote"]) for value in args.values()):
        raise ValueError("A quoted operand cannot supply another input from only part of its wording.")
    required = set(choice.required) - args.keys()
    if not required:
        return {}
    # Keep names out of the decision vocabulary. An installed field can itself
    # be called "unused". Each candidate can supply at most one missing field.
    dialogue = plan.dialogue
    inputs = {f"i{i}": name for i, name in enumerate(choice.fields, 1) if name not in args}
    candidates = {}
    values = {}

    def offer(value, eligible, **details):
        if eligible and value not in args.values():
            key = f"v{len(values) + 1}"
            values[key] = value
            candidates[key] = {**value, **details, "eligible": eligible}

    for term in unassigned_terms(local, args):
        literal = {"quote": term}
        eligible = []
        for key, name in inputs.items():
            try:
                dialogue.argument_value(choice, name, literal)
            except ValueError:
                continue
            eligible.append(key)
        offer(literal, eligible)
    sources = {key: set(plan.sources(slot, name)) for key, name in inputs.items() if name in required}
    for ref, details in outputs.items():
        offer({"from": ref}, [key for key in sources if ref in sources[key]], **details)
    # Keep recovery bounded like empty-input review. Larger or incomplete
    # inventories fall back to ordinary drafting without an inference call.
    if (not len(required) <= len(candidates) <= 8
            or not required <= {inputs[key] for row in candidates.values() for key in row["eligible"]}):
        return {}
    focus = {"instruction": slot.evidence, "operation": choice.selector, "alreadyAssigned": args,
             "definition": dialogue.capabilities[choice.selector["capability"]]["description"],
             "inputs": {key: {"name": name, "type": choice.fields[name], "required": name in required}
                        for key, name in inputs.items()},
             "candidates": candidates}
    prompt = ("Which missing input does each candidate supply in this instruction? Return each candidate ID "
              "mapped to its eligible input ID only if the instruction explicitly supplies that literal or "
              "requests that producer's data. Ordering and references to prior work alone do not consume data. "
              "Use unused for exclusions, timing, background and unrelated values. Use unclear for ambiguous "
              "roles or competing alternatives. Do not assign by elimination or reuse already assigned values.")
    schema = record({key: {"enum": [*row["eligible"], "unused", "unclear"]} for key, row in candidates.items()})
    reply = ask(dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                schema, 32 + 12 * len(candidates), "omitted input evidence")
    if not isinstance(reply, dict) or reply.keys() != candidates.keys():
        raise ValueError("Incomplete source decisions about omitted inputs.")
    additions = {}
    for key, role in reply.items():
        if role == "unused":
            continue
        if not isinstance(role, str) or role not in candidates[key]["eligible"] or inputs[role] in additions:
            raise ValueError("An omitted input has no unambiguous source.")
        additions[inputs[role]] = values[key]
    if not required <= additions.keys():
        raise ValueError("An omitted input has no source-supported assignment.")
    return additions


def recover_condition(draft, slot, args, local, ask):
    """Bind the independently extracted expected state even when initial extraction mislabelled it."""
    question = ("Sentence: " + json.dumps(slot.evidence, ensure_ascii=False) +
                "\nWhat particular condition or expected state should the check establish? "
                "Copy the exact word or phrase in its original language. If no expected state is given, "
                "return null. Do not copy timing or the name of the object.")
    # An optional property can be absent. Enumerating every possible phrase on
    # the first pass can turn an ordering instruction into a proposed state.
    schema = record({"expectedState": {"oneOf": [{"type": "null"}, {"type": "string", "minLength": 1}]}})
    messages = draft.dialogue.conversation("Answer the extraction question about the quoted sentence. Return JSON.",
                                           goal=question)
    answer = ask(messages, schema, 56, "omitted condition evidence")
    if not isinstance(answer, dict) or answer.keys() != {"expectedState"}:
        raise ValueError("Invalid evidence for an omitted condition.")
    state = answer["expectedState"]
    if state is None:
        return
    if not isinstance(state, str) or not 1 <= len(state) <= 2048:
        raise ValueError("Invalid source term for the expected condition.")
    if not local.contains_phrase(state):
        spans = clause_literal_schema(local)
        if "enum" not in spans:
            raise ValueError("The expected condition is absent from this source instruction.")
        constrained = record({"expectedState": {"oneOf": [{"type": "null"}, spans]}})
        copy = ask(messages, constrained, 56, "expected condition source span")
        if copy == {"expectedState": None}:
            return
        if (not isinstance(copy, dict) or copy.keys() != {"expectedState"} or
                copy["expectedState"] not in spans["enum"] or len(copy["expectedState"]) > 2048):
            raise ValueError("Invalid source span for the expected condition.")
        state = copy["expectedState"]
    local.resolve({"quote": state})
    choice = slot.choice
    entry = draft.dialogue.capabilities[choice.selector["capability"]]
    identity = {*choice.required, *entry.get("authoringAliases", {})}
    if any(args.get(field, {}).get("quote") == state for field in identity):
        return
    matches = [field for field, value in args.items() if value == {"quote": state}]
    if matches and (len(matches) != 1 or len(args) == 1 or slot.evidence.count(state) != 1):
        return
    if not matches:
        objects = [value["quote"] for key, value in args.items() if "quote" in value and (not identity or key in identity)]
        if not objects:
            return
        question = (f"Object of the check: {', '.join(objects)}\nSource: {slot.evidence}\n"
                    "What property does the check establish about this object itself? Copy the exact words "
                    "explicitly describing this property. If the request only says to inspect the object, "
                    "return null. Ignore when to act and observations about other objects.")
        messages = draft.dialogue.conversation("Extract a stated test condition for the named object in its source language. Return JSON.",
                                               goal=question)
        if ask(messages, schema, 56, "condition on the named object") != {"expectedState": state}:
            return
    # The request may explicitly use equal literals in distinct roles. Only a
    # single grounded occurrence can be moved out of a competing optional role.
    messages = draft.dialogue.conversation("Translate this expected condition to a short English state. "
        "Preserve English terms exactly.", goal=state)
    meaning = ask(messages, record({"state": {"type": "string"}}), 32, "expected condition translation")
    translated = meaning.get("state") if isinstance(meaning, dict) else None
    if not isinstance(translated, str) or not re.fullmatch(r"[A-Za-z]+(?:[ -][A-Za-z]+){0,4}", translated):
        raise ValueError("Invalid translation of the source condition.")
    if draft.terms.setdefault(state, translated) != translated:
        raise ValueError("Conflicting translations of the source condition.")
    if matches:
        del args[matches[0]]
    args["criteria"] = {"sourceTerm": state}


def bind_anchored_arguments(draft, plan, ask):
    fields = {}
    choices = {tuple(sorted(choice.selector.items())): choice for choice in draft.choices.values()}
    inputs = draft.dialogue.inputs
    context = draft.dialogue.arguments.context
    focused = operand_instructions(plan, ask)
    sharing = Counter(slot.evidence for slot in plan.slots.values())
    for slot in plan.slots.values():
        slot.choice = choices[tuple(sorted(slot.choice.selector.items()))]
    fields.update(shared_result_inputs(plan, ask))
    for key, slot in plan.slots.items():
        if key in fields:
            continue
        choice = slot.choice
        if key in focused:
            slot = replace(slot, evidence=focused[key])
        # The schema for this occurrence contains its own literals and visible results only.
        # Full-request drafting remains available for anaphora or cross-clause literals.
        local = GroundedArguments({"request": {"userText": slot.evidence, "context": {}},
                                   "userAnswers": inputs["userAnswers"]})
        if not choice.fields:
            fields[key] = {}
            continue
        capability = choice.selector["capability"]
        localizable = (set() if choice.selector.get("uses") else
                       draft.dialogue.capabilities[capability].get("localizableParams", ()))
        outputs, signature = argument_signature(plan, slot, local, context=context, localizable=localizable)
        prompt = (
            "Extract the keyword arguments of ONE operation from its source sentence. For each declared field "
            "return null unless the sentence supplies that input. Use a string copied verbatim for a fixed "
            "operand, or an object with from for a value actually produced in this run. An object named in "
            "the sentence is a literal even when a previous operation worked on it. Ordering, triggering, "
            "error handling, and workspace continuity are not data arguments. Distinguish the resource from "
            "its expected state. Use to for a recipient, channel for an explicitly named channel, and "
            "message, subject or body only for explicitly prescribed wording. Never copy an instruction as "
            "display text. For an implementation output, select the field containing the requested data. "
            "An exit status describes success, not the output contents. For a translatable condition, copy the exact sourceTerm and give its short English state as meaning. Never translate identifiers.")
        if context or inputs["userAnswers"]:
            prompt += (" Use submitted answers for the decision they resolve. Select a context pointer for a "
                       "requested value supplied in session context.")
        focus = {"operation": choice.selector, "definition": draft.dialogue.capabilities[capability]["description"],
                 "required": choice.required, "optional": [field for field in choice.fields if field not in choice.required],
                 "visibleResults": outputs,
                 "instruction": slot.evidence}
        types = {field: kind for field, kind in choice.fields.items() if kind != "any"}
        if types:
            focus["inputTypes"] = types
        messages = draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False))
        packet = ask(messages, signature, 80 + 25 * len(choice.fields), "source operation inputs")
        if not isinstance(packet, dict) or packet.keys() != choice.fields.keys():
            raise ValueError(f"Incomplete source inputs for {key}.")
        args = {}
        for field, value in packet.items():
            if value is None:
                continue
            if isinstance(value, dict) and value.keys() == {"from"} and value["from"] in plan.sources(slot, field):
                args[field] = value
                continue
            if isinstance(value, dict) and value.keys() == {"context"} and isinstance(value["context"], str) and value["context"] in context:
                args[field] = value
                continue
            if field in localizable and isinstance(value, dict) and value.keys() == {"sourceTerm", "meaning"}:
                if not isinstance(value["sourceTerm"], str) or len(value["sourceTerm"]) > 2048:
                    raise ValueError(f"Invalid source term for {key}.{field}.")
                source = local.resolve({"quote": value["sourceTerm"]})
                meaning = value["meaning"]
                if not isinstance(meaning, str) or not re.fullmatch(r"[A-Za-z]+(?:[ -][A-Za-z]+){0,4}", meaning):
                    raise ValueError(f"Invalid translation for {key}.{field}.")
                if draft.terms.setdefault(source, meaning) != meaning:
                    raise ValueError("The workflow assigns conflicting meanings to one source term.")
                args[field] = {"sourceTerm": source}
                continue
            if not isinstance(value, str) or len(value) > 2048:
                raise ValueError(f"Unknown source or output for {key}.{field}.")
            local.resolve({"quote": value})
            echoes_clause = value.rstrip(".!?").casefold() == slot.evidence.rstrip(".!?").casefold()
            if (capability, field) in draft.display_roles and echoes_clause and value not in local.quoted:
                raise ValueError(f"{key}.{field} repeats the instruction as display text.")
            args[field] = {"quote": value}
        # A null extraction is provisional. Use the same evidence as the final
        # source check, without borrowing an identifier from a sibling command.
        separate = sharing[slot.evidence] == 1 or key in focused
        if not args and choice.required and separate and not context and not inputs["userAnswers"]:
            direct = direct_operand(draft, capability, slot.evidence) if not choice.selector.get("uses") else None
            if direct and set(choice.required) == {direct[0]}:
                args[direct[0]] = {"quote": direct[1]}
        if (len(choice.required) > 1 and separate and not context and not inputs["userAnswers"]
                and draft.dialogue.capabilities[capability].get("loweringStrategy") != "approval-gate"):
            args.update(recover_required_inputs(plan, slot, args, local, outputs, ask))
        elif not args and len(choice.required) <= 1 and (separate or not choice.required):
            args = recover_empty_inputs(draft, slot, local, localizable, ask)
        if (args or draft.source_retries) and separate:
            review_object(draft.dialogue, choice, slot.evidence, local, args, ask)
        if args and "criteria" in localizable and "criteria" not in args and any("quote" in v for v in args.values()):
            recover_condition(draft, slot, args, local, ask)
        bind_described_results(draft, plan, slot, args, local, ask, slot_key=key)
        review_result_roles(draft.dialogue, plan, slot, args, ask)
        review_literal_roles(draft.dialogue, slot, args, ask)
        for field in choice.required:
            if field not in args:
                raise ValueError(f"The source clause does not supply {key}.{field}.")
        fields[key] = args
    return plan.reply(fields)


def described_consumers(dialogue, instruction, peers, value, ask):
    """Separate direct data consumers from controls and indirect dependencies."""
    if len(peers) == 1:
        prompt = ('Classify the quoted phrase in the instruction. Timing, ordering, approval and failure '
                  'conditions are control. An instruction to perform work is an action. Only for a data '
                  'value, list the operations that consume it as an input; list every consumer of shared '
                  'data. A producer is not necessarily the consumer. Return JSON.')
        focus = ('Instruction: ' + instruction + '\nOperations: ' +
                 ', '.join(key + '=' + cap for key, cap in peers.items()) + '\nPhrase: ' + value)
        schema = {'oneOf': [record({'role': {'enum': ['control', 'action']}}),
                            record({'role': {'const': 'data'}, 'consumers': {'type': 'array', 'minItems': 1,
                                'maxItems': len(peers), 'items': {'enum': list(peers)}}})]}
        answer = ask(dialogue.conversation(prompt, goal=focus), schema,
                     32 + 8 * len(peers), 'source input ownership')
        if answer in ({'role': 'control'}, {'role': 'action'}):
            consumers = []
        elif (isinstance(answer, dict) and answer.keys() == {'role', 'consumers'} and answer['role'] == 'data' and
                isinstance(answer['consumers'], list) and 1 <= len(answer['consumers']) <= len(peers) and
                all(isinstance(owner, str) and owner in peers for owner in answer['consumers']) and
                len(set(answer['consumers'])) == len(answer['consumers'])):
            consumers = answer['consumers']
        else:
            raise ValueError('Invalid source consumer for a described input.')
    else:
        prompt = ('Which operation directly consumes the quoted phrase as a data input? Read the instruction. '
                  'Choose control for timing or approval conditions, action for an instruction to perform '
                  'work, and none for unrelated text. A producer is not necessarily the consumer. Choose '
                  'shared only when the source explicitly passes this same data value to multiple operations.')
        focus = ('Instruction: ' + instruction + '\nOperations: ' +
                 ', '.join(key + '=' + cap for key, cap in peers.items()) + '\nPhrase: ' + value)
        options = [*peers, 'control', 'action', 'none', 'shared']
        answer = ask(dialogue.conversation(prompt, goal=focus),
                     record({'consumer': {'enum': options}}), 32, 'source input owner')
        if (not isinstance(answer, dict) or answer.keys() != {'consumer'} or
                not isinstance(answer['consumer'], str) or answer['consumer'] not in options):
            raise ValueError('Invalid source consumer for a described input.')
        owner = answer['consumer']
        consumers = [owner] if owner in peers else []
        if owner == 'shared':
            prompt = ('List the operations explicitly receiving this same data input. Include direct '
                      'consumers only, not operations affected indirectly by a later result.')
            schema = record({'consumers': {'type': 'array', 'minItems': 2, 'maxItems': len(peers),
                                           'items': {'enum': list(peers)}}})
            answer = ask(dialogue.conversation(prompt, goal=focus), schema,
                         32 + 8 * len(peers), 'shared source input owners')
            if (not isinstance(answer, dict) or answer.keys() != {'consumers'} or
                    not isinstance(answer['consumers'], list) or not 2 <= len(answer['consumers']) <= len(peers) or
                    any(not isinstance(key, str) or key not in peers for key in answer['consumers']) or
                    len(set(answer['consumers'])) != len(answer['consumers'])):
                raise ValueError('Invalid shared source consumers.')
            consumers = answer['consumers']
    return consumers


def bind_described_results(draft, plan, slot, arguments, source, ask, *, slot_key):
    """Resolve descriptions of runtime values without replacing explicit names or quoted text."""
    candidates = {}
    entry = draft.dialogue.capabilities[slot.choice.selector["capability"]]
    identities = {*slot.choice.required, *entry.get("authoringAliases", {})}
    for field, argument in arguments.items():
        value = argument.get("quote")
        outputs = plan.sources(slot, field)
        if (outputs and isinstance(value, str) and (len(value.split()) > 1 or field not in identities)
                and value not in source.quoted and value not in draft.dialogue.arguments.context.values()
                and not re.search(r"[0-9_./:@-]", value)):
            candidates[field] = (value, outputs)
    if not candidates:
        return
    accepted = {}
    peers = {key: other.choice.selector['capability'] for key, other in plan.slots.items()
             if other.evidence == plan.slots[slot_key].evidence}
    for field, (value, outputs) in candidates.items():
        consumers = described_consumers(draft.dialogue, slot.evidence, peers, value, ask)
        if slot_key not in consumers:
            if field in slot.choice.required:
                raise ValueError('A required source input belongs to another operation or control.')
            continue
        prompt = ('Identify what the quoted phrase means in the instruction. Choose the field that receives '
                  'this value for the requested operation. Choose absent if it is a control condition, refers '
                  'to another operation, or duplicates an already assigned input. Return JSON.')
        others = {key: argument for key, argument in arguments.items() if key != field}
        producers = {ref: plan.slots[ref.partition('.')[0]].choice.selector['capability'] for ref in slot.sources}
        focus = ('Instruction: ' + slot.evidence + '\nOperation: ' + slot.choice.selector['capability'] +
                 ' — ' + entry.get('description', '') + '\nAlready assigned: ' + json.dumps(others, ensure_ascii=False) +
                 '\nVisible results: ' + json.dumps(producers, ensure_ascii=False) +
                 '\nPhrase: ' + value + '\nFields: ' + ', '.join(slot.choice.fields))
        answer = ask(draft.dialogue.conversation(prompt, goal=focus),
                     record({'field': {'enum': [*slot.choice.fields, 'absent']}}), 32, 'source input role')
        if (not isinstance(answer, dict) or answer.keys() != {'field'} or
                not isinstance(answer['field'], str) or answer['field'] not in [*slot.choice.fields, 'absent']):
            raise ValueError('Invalid source role for a described input.')
        if answer['field'] == field:
            accepted[field] = (value, outputs)
        elif field in slot.choice.required or answer['field'] not in ['absent', *others]:
            raise ValueError('A source input has no unambiguous binding.')
    changes = {}
    if accepted:
        schema = record({field: {'enum': [*outputs, 'literal']}
                         for field, (_, outputs) in accepted.items()})
        visible = {ref: {'operation': plan.slots[ref.partition('.')[0]].choice.selector,
                         'instruction': plan.slots[ref.partition('.')[0]].evidence}
                   for _, outputs in accepted.values() for ref in outputs}
        focus = {"operation": slot.choice.selector["capability"], "instruction": slot.evidence,
                 "requestedInputs": {field: value for field, (value, _) in accepted.items()},
                 "availableResults": visible}
        prompt = ("For each input choose the producing result when its phrase designates data returned in "
                  "this run. Use literal only when the source prescribes the phrase as a fixed name or "
                  "constant. Descriptions of returned identities, contents or states designate their "
                  "producing operation; they are not strings containing the description.")
        reply = ask(draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                    schema, 32 + 20 * len(accepted), "described result bindings")
        if not isinstance(reply, dict) or reply.keys() != accepted.keys():
            raise ValueError("Incomplete source decisions about described results.")
        for field, decision in reply.items():
            value, outputs = accepted[field]
            if decision == 'literal':
                changes[field] = {"quote": value}
            elif isinstance(decision, str) and decision in outputs:
                changes[field] = {"from": decision}
            else:
                raise ValueError("Invalid source decision about a described result.")
    # Apply the complete decision atomically; failed reviews never partially erase source inputs.
    for field in candidates:
        arguments.pop(field)
    arguments.update(changes)
