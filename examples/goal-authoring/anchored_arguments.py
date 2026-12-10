"""Bind a source-aligned outline using the installed input and output contracts."""
import json
import re

from operations_profile import GroundedArguments, record


def check_state_operand(dialogue, clause, value, other_operands, ask):
    """Distinguish an optional expected state from an ordering or object expression."""
    roles = ["which object", "expected condition", "order of work", "other"]
    question = (f"Sentence: {clause}\nWord: {value}\nDoes this word tell us which object, "
                "its expected condition, the order of work, or something else?")
    messages = dialogue.conversation("Identify the role of the specified word in its sentence.", goal=question)
    answer = ask(messages, record({"meaning": {"enum": roles}}), 40, "expected state evidence")
    if not isinstance(answer, dict) or answer.keys() != {"meaning"} or answer["meaning"] not in roles:
        raise ValueError("Missing or invalid source role for an expected state.")
    if answer["meaning"] == "order of work":
        return False
    # Some languages express the property as the grammatical object of the check.
    # An object verdict alone does not establish that the property is redundant.
    return not (answer["meaning"] == "which object" and value in other_operands and clause.count(value) == 1)


def bind_anchored_arguments(draft, plan, ask):
    fields = {}
    choices = {tuple(sorted(choice.selector.items())): choice for choice in draft.choices.values()}
    inputs = draft.dialogue.inputs
    context = draft.dialogue.arguments.context
    for key, slot in plan.slots.items():
        choice = choices[tuple(sorted(slot.choice.selector.items()))]
        slot.choice = choice
        # The schema for this occurrence contains its own literals and visible results only.
        # Full-request drafting remains available for anaphora or cross-clause literals.
        local = GroundedArguments({"request": {"userText": slot.evidence, "context": {}},
                                   "userAnswers": inputs["userAnswers"]})
        if not choice.fields:
            fields[key] = {}
            continue
        capability = choice.selector["capability"]
        outputs = {ref: {"operation": plan.slots[ref.partition(".")[0]].choice.selector,
                         "type": kind} for ref, kind in slot.sources.items()}
        localizable = (set() if choice.selector.get("uses") else
                       draft.dialogue.capabilities[capability].get("localizableParams", ()))
        schema = {}
        for field in choice.fields:
            forms = [{"type": "null"}, {"type": "string", "minLength": 1}]
            if visible := plan.sources(slot, field):
                forms.append(record({"from": {"enum": visible}}))
            if context:
                forms.append(record({"context": {"enum": sorted(context)}}))
            if field in localizable:
                forms.append(record({"sourceTerm": {"type": "string"}, "meaning": {"type": "string"}}))
            schema[field] = {"oneOf": forms}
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
                 "required": choice.required, "inputs": choice.fields, "visibleResults": outputs,
                 "instruction": slot.evidence}
        messages = draft.dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False))
        packet = ask(messages, record(schema), 80 + 25 * len(schema), "source operation inputs")
        if not isinstance(packet, dict) or packet.keys() != schema.keys():
            raise ValueError(f"Incomplete source inputs for {key}.")
        args = {}
        for field, value in packet.items():
            if value is None:
                if field in choice.required:
                    raise ValueError(f"The source clause does not supply {key}.{field}.")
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
        state = args.get("criteria")
        if "criteria" in localizable and "criteria" not in choice.required and state:
            word = state.get("quote", state.get("sourceTerm"))
            if word and word in slot.evidence and word not in local.quoted:
                others = {arg["quote"] for name, arg in args.items() if name != "criteria" and "quote" in arg}
                if not check_state_operand(draft.dialogue, slot.evidence, word, others, ask):
                    del args["criteria"]
        fields[key] = args
    return plan.reply(fields)
