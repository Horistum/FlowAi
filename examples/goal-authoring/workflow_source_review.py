# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check source meaning independently of the proposed runnable workflow."""
import json
import re

from operations_profile import GroundedArguments
from source_operands import identity_fields, local_translation, source_spelling
from staged_profile import ClauseSelection, TEXT, record


def request_fields(llm, usage, budget, messages, fields, limit):
    from llama_cpp import LlamaGrammar

    remaining = min(limit, budget - usage["completion_tokens"])
    if remaining < 16:
        raise ValueError("Insufficient output budget to complete source review.")
    grammar = LlamaGrammar.from_json_schema(json.dumps(record(fields)), verbose=False)
    answer = llm.create_chat_completion(messages, grammar=grammar, temperature=0, seed=42, max_tokens=remaining)
    for key in usage:
        usage[key] += answer["usage"][key]
    reply = answer["choices"][0]
    if reply["finish_reason"] != "stop":
        raise ValueError("Incomplete source review.")
    packet = json.loads(reply["message"]["content"])
    if not isinstance(packet, dict) or packet.keys() != fields.keys():
        raise ValueError("Missing or unexpected source review fields.")
    return packet, answer["id"]


def review_failure_scope(llm, clauses, usage, budget):
    """Disambiguate additional handler work from a request to stop on ordinary failure."""
    source = clauses.clauses
    if len(source) > 64:
        return True, set()
    dialogue = clauses.outline
    prompt = ("Classify each numbered sentence separately by its role on failure. ordinary means ordinary work, "
              "background, a success condition, or a retry limit. stop means it only says to stop, fail or skip "
              "later normal work after an error or decline. handle means it requests an additional action "
              "exclusively after failure. Do not turn default stop-on-failure into extra work. Use handle "
              "only for an explicit action in that sentence that executes on error.")
    roles, _ = request_fields(llm, usage, budget, dialogue.conversation(prompt, goal=json.dumps(source, ensure_ascii=False)),
                dict.fromkeys(source, {"enum": ["ordinary", "stop", "handle"]}), 16 + 12 * len(source))
    if any(role not in ("ordinary", "stop", "handle") for role in roles.values()):
        raise ValueError("Unknown failure scope decision.")
    stopped = {key for key, role in roles.items() if role == "stop"}
    if "handle" in roles.values():
        return True, stopped
    prompt = ("Copy the exact phrase stating what additional work the workflow must perform after an error. "
              "Merely failing, stopping or skipping later steps is the default and requires no extra work; "
              "in that case return null. Never return normal-path work. Do not repeat the request.")
    evidence, _ = request_fields(llm, usage, budget, dialogue.conversation(prompt),
                                 {"extraWork": {"oneOf": [{"type": "null"}, TEXT]}}, 192)
    phrase = evidence["extraWork"]
    if phrase is None:
        return False, stopped
    if not isinstance(phrase, str) or not phrase.strip():
        raise ValueError("Invalid failure evidence.")
    matched = {key for key, text in source.items() if phrase in text}
    if not matched:
        # The review did not localize the work. Preserve the original scope.
        return True, set()
    return bool(matched & stopped), stopped - matched


def check_state_operand(dialogue, clause, value, other_operands, ask):
    """Distinguish an optional expected state from an ordering or object expression."""
    roles = ["which object", "expected condition", "order of work", "other"]
    question = (f"Sentence: {clause}\nWord: {value}\nDoes this word tell us which object, "
                "its expected condition, the order of work, or something else?")
    messages = dialogue.conversation("Identify the role of the specified word in its sentence.", goal=question)
    answer = ask(messages, record({"meaning": {"enum": roles}}), 40, "expected state evidence")
    if not isinstance(answer, dict) or answer.keys() != {"meaning"} or answer["meaning"] not in roles:
        raise ValueError("Missing or invalid source role for an expected state.")
    if answer["meaning"] in ("order of work", "other"):
        return False
    # Some languages express the property as the grammatical object of the check.
    # An object verdict alone does not establish that the property is redundant.
    return not (answer["meaning"] == "which object" and value in other_operands and clause.count(value) == 1)


def remove_unstated_duplicates(evidence, args, required):
    """One literal explicitly assigned to one field cannot silently populate unrelated optional fields."""
    groups = {}
    for key, value in args.items():
        if isinstance(value, str) and not value.startswith("ref:"):
            groups.setdefault(value, []).append(key)
    for literal, keys in groups.items():
        if len(keys) < 2 or evidence.count(literal) != 1:
            continue
        named = [key for key in keys if re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", evidence, re.I)]
        if len(named) != 1:
            continue
        assigned = re.escape(named[0]) + r"\s*(?:[:=]\s*|\s+)" + re.escape(literal)
        if re.search(r"(?<!\w)" + assigned + r"(?!\w)", evidence, re.I):
            for key in keys:
                if key != named[0] and key not in required:
                    del args[key]


def clause_evidence(clauses):
    return {clause: GroundedArguments({"request": {"userText": clause, "context": {}}, "userAnswers": []})
            for clause in clauses}


def review_literal_assignments(dialogue, intent):
    """Apply the same literal rule to compact, repaired and freely drafted portable operations."""
    from source_control_review import walk

    request = dialogue.inputs["request"]
    evidence = "\n".join([request["userText"], json.dumps(request["context"], ensure_ascii=False),
                          *(turn["answer"] for turn in dialogue.inputs["userAnswers"])])
    instructions = None
    for workflow in intent["workflows"]:
        for node in walk(workflow["body"]):
            if node["kind"] != "operation" or "uses" in node or not node.get("params"):
                continue
            cap, params = node["capability"], node["params"]
            protected = set(dialogue.choices[cap].required)
            if dialogue.localized_terms:
                entry = dialogue.capabilities[cap]
                for field in params.keys() & set(entry.get("localizableParams", ())):
                    if list(params.values()).count(params[field]) < 2:
                        continue
                    if instructions is None:
                        instructions = clause_evidence(ClauseSelection(dialogue).clauses.values())
                    if local_translation(dialogue, entry, params, field, instructions.items()):
                        protected.add(field)
            remove_unstated_duplicates(evidence, params, protected)


def review_repeated_roles(draft, proposal, evidence, supplied, ask):
    """Resolve a repeated literal assigned to competing optional roles without moving it between rows."""
    from source_control_review import walk

    for workflow in proposal.get("normalizedIntent", {}).get("workflows", ()):
        grouped = {}
        for node in walk(workflow["body"]):
            if node["kind"] != "operation" or "uses" in node:
                continue
            cap, params = node["capability"], node.get("params", {})
            choice = draft.dialogue.choices.get(cap)
            entry = draft.dialogue.capabilities.get(cap, {})
            if not choice or not draft.translatable_fields(choice):
                continue
            primary = set(choice.required) | identity_fields(entry)
            identities = {v for k, v in params.items() if k in primary and isinstance(v, str)}
            for name, value in params.items():
                if (name in primary or name not in choice.fields or (cap, name) in draft.display_roles
                        or not isinstance(value, str) or value.startswith("ref:") or value in supplied
                        or value in identities or list(params.values()).count(value) != 1):
                    continue
                translated = local_translation(draft.dialogue, entry, params, name, evidence.items())
                if translated:
                    clause, _, term = translated
                    if term not in supplied and term not in params.values():
                        grouped.setdefault((cap, term), []).append((clause, params, name))
                    continue
                if value in draft.terms and draft.terms[value] != value:
                    source = source_spelling(entry, params, name, evidence.items(), {value}, draft.terms[value])
                    if source:
                        grouped.setdefault((cap, value), []).append((source[0], params, name))
                    continue
                matches = [clause for clause, words in evidence.items() if identities & words.atoms
                           and value in words.atoms and value not in words.quoted and clause.count(value) == 1]
                if len(matches) == 1:
                    grouped.setdefault((cap, value), []).append((matches[0], params, name))
        for (cap, value), rows in grouped.items():
            fields = sorted({name for _, _, name in rows})
            sources = sorted({s for s, _, _ in rows})
            choice = draft.dialogue.choices[cap]
            entry = draft.dialogue.capabilities[cap]
            if (len(fields) < 2 or len(sources) != len(rows) or not set(fields).intersection(entry["localizableParams"])
                    or len({choice.fields[k] for k in fields}) != 1
                    or any(sum(k in params for k in fields) != 1 for _, params, _ in rows)
                    or any(re.search(r"(?<!\w)" + re.escape(k) + r"(?!\w)", s, re.I) for k in fields for s in sources)):
                continue
            # Do not expose the candidate assignments or let the answer introduce a new field.
            prompt = ("Which single input does the marked phrase supply in every instruction? Read the operation "
                      "definition. If the role differs or is unclear, choose separate. Ignore timing and order.")
            goal = json.dumps({"definition": entry["description"], "phrase": value, "instructions": sources},
                              ensure_ascii=False)
            options = [*fields, "separate"]
            answer = ask(draft.dialogue.conversation(prompt, goal=goal), record({"field": {"enum": options}}),
                         32, "repeated operand role")
            if not isinstance(answer, dict) or answer.keys() != {"field"} or answer["field"] not in options:
                raise ValueError("Invalid source decision about the repeated operand.")
            # Only move to a declared localizable input that will still receive its own source review.
            target = answer["field"]
            if target in draft.translatable_fields(choice) and target in fields:
                meanings = {params[name] for _, params, name in rows if name == target}
                if len(meanings) != 1:
                    continue
                resolved = value
                if value not in meanings:
                    resolved = draft.dialogue.argument_value(choice, target, {"sourceTerm": value})
                for _, params, name in rows:
                    if name != target:
                        del params[name]
                        params[target] = resolved


def check_translation_owners(draft, proposal, evidence):
    """Reject a proven permutation without guessing the owners of shared or implicit states."""
    from source_control_review import walk

    if not draft.terms or draft.dialogue.arguments.context or draft.dialogue.inputs["userAnswers"]:
        return
    for workflow in proposal.get("normalizedIntent", {}).get("workflows", ()):
        groups = {}
        for node in walk(workflow["body"]):
            if node["kind"] != "operation" or "uses" in node:
                continue
            cap, params = node["capability"], node["params"]
            for field in draft.translatable_fields(draft.dialogue.choices[cap]) & params.keys():
                if params[field] in draft.terms.values():
                    groups.setdefault((cap, field), []).append(params)
        for (cap, field), rows in groups.items():
            values = [row[field] for row in rows]
            if not 2 <= len(rows) <= 16 or len(set(values)) != len(rows):
                continue
            entry = draft.dialogue.capabilities[cap]
            assigned = []
            for row in rows:
                # Test all supplied meanings against this object's own clause.
                # A shared or ambiguous reading cannot establish an exchange.
                owners = [value for value in values if local_translation(
                    draft.dialogue, entry, {**row, field: value}, field, evidence.items())]
                if len(owners) != 1:
                    break
                assigned.append(owners[0])
            if set(assigned) == set(values) and assigned != values:
                raise ValueError(f"{cap}.{field} was copied from a different source occurrence.")


def review_expected_states(draft, clauses, proposal, ask):
    """Review proposed check conditions and approval wording against the user's instructions."""
    evidence = clause_evidence(clauses.values())
    supplied = {turn["answer"] for turn in draft.dialogue.inputs["userAnswers"]}
    supplied.update(x for x in draft.dialogue.arguments.context.values() if isinstance(x, str))
    review_repeated_roles(draft, proposal, evidence, supplied, ask)
    check_translation_owners(draft, proposal, evidence)
    for params, field, choice, _, _ in draft.optional_text(proposal):
        cap = choice.selector["capability"]
        if draft.display_roles.get((cap, field)) == "approvalWording":
            message = params[field]
            if (message not in draft.dialogue.arguments.quoted and message not in supplied and
                    any(message.rstrip(".!?").casefold() == text.rstrip(".!?").casefold() for text in evidence)):
                prompt = "Does the request explicitly require custom wording for the approval prompt? Asking for approval alone does not require a custom message."
                decision = ask(draft.dialogue.conversation(prompt), record({"requiresCustomMessage": {"type": "boolean"}}),
                               32, "approval wording evidence")
                if decision == {"requiresCustomMessage": False}:
                    del params[field]
                elif decision != {"requiresCustomMessage": True}:
                    raise ValueError("Invalid approval wording evidence.")
            continue
        if field != "criteria" or field not in draft.translatable_fields(choice):
            continue
        value = params[field]
        spellings = {value, *(term for term, meaning in draft.terms.items() if meaning == value)}
        matches = [(clause, words, term) for clause, words in evidence.items()
                   for term in spellings if words.contains_phrase(term)]
        others = {v for k, v in params.items() if k != field and isinstance(v, str)}
        translated = local_translation(draft.dialogue, draft.dialogue.capabilities[cap], params, field, evidence.items())
        if translated:
            matches = [translated]
        elif len(matches) > 1:
            matches = [match for match in matches if others & match[1].atoms]
        if len(matches) == 1:
            clause, words, term = matches[0]
            if term not in words.quoted and not check_state_operand(draft.dialogue, clause, term, others, ask):
                del params[field]
            elif clause.count(term) == 1 and not {term, value}.intersection(supplied):
                primary = set(choice.required) | identity_fields(draft.dialogue.capabilities[cap])
                for other in list(params):
                    if (other != field and other not in primary and (cap, other) not in draft.display_roles
                            and params[other] in (term, value)
                            and not re.search(r"(?<!\w)" + re.escape(other) + r"(?!\w)", clause, re.I)):
                        del params[other]


def confirm_optional_text(llm, draft, clauses, result, usage, request_id, budget, *, clause_bound=False):
    """Independently extract audience wording and check criteria without showing the proposed value."""
    def normalize(text):
        return text.strip().rstrip(".!?;").strip().casefold()

    source = draft.dialogue.inputs["request"]["userText"]
    echoes = {normalize(text) for text in [source, *clauses.clauses.values()]}
    supplied = {x["answer"] for x in draft.dialogue.inputs["userAnswers"]}
    supplied.update(x for x in draft.dialogue.arguments.context.values() if isinstance(x, str))
    for params, field, choice, instructions, focus in draft.optional_text(result):
        # The sentence decoder has already bound this operand against the selected
        # occurrence. A wider whole-request extraction can broaden its meaning.
        if clause_bound and field == "criteria":
            continue
        try:
            packet, request_id = request_fields(llm, usage, budget, draft.dialogue.conversation(instructions + focus),
                                                {field: {"oneOf": [{"type": "null"}, TEXT]}}, 256)
            value = packet[field]
            echoed = isinstance(value, str) and normalize(value) in echoes and value not in supplied
            if value is None or echoed:
                if draft.display_roles.get((choice.selector["capability"], field)) == "approvalWording":
                    question = draft.dialogue.conversation("Does the request explicitly require custom wording for "
                        "the approval prompt? Asking for approval alone does not require a custom message.")
                    decision, request_id = request_fields(llm, usage, budget, question,
                                                          {"requiresCustomMessage": {"type": "boolean"}}, 32)
                    if decision == {"requiresCustomMessage": True}:
                        return draft.dialogue.clarification(["What exact message should the approval prompt display?"]), usage, request_id
                    if decision != {"requiresCustomMessage": False}:
                        raise ValueError("Incomplete approval wording decision.")
                params.pop(field, None)
            else:
                params[field] = draft.dialogue.argument_value(choice, field, {"quote": value})
        except ValueError as error:
            return {"kind": "cannot-plan", "reason": str(error)}, usage, request_id
    return result, usage, request_id
