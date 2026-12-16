# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Plan from source obligations and an installed catalog, with independent argument and scope checks."""
import json
import re
from dataclasses import replace

from operations_profile import record
from staged_profile import ClauseSelection, StagedDialogue
from workflow_draft import WorkflowDraft
from workflow_source_review import confirm_optional_text, review_failure_scope

TEXT = {"type": "string", "minLength": 1}


def items(schema, maximum=32):
    return {"type": "array", "items": schema, "maxItems": maximum}


class RequestInventory:
    def __init__(self, dialogue):
        self.dialogue = dialogue
        self.bindings = {name: choice for name, choice in dialogue.choices.items() if choice.selector.get("uses")}

    def source_span(self, value):
        arguments = self.dialogue.arguments
        try:
            return arguments.resolve({"quote": value})
        except ValueError:
            if not isinstance(value, str) or not value.strip() or len(value) > 4096:
                raise
            # A natural-language inventory can change capitalization. Preserve the
            # exact source bytes and decline when two identifiers differ only in case.
            variants = {match[0] for text in arguments.texts
                        for match in re.finditer(re.escape(value), text, flags=re.IGNORECASE)}
            valid = []
            for variant in variants:
                try:
                    valid.append(arguments.resolve({"quote": variant}))
                except ValueError:
                    continue
            if len(valid) != 1:
                raise ValueError(f"No unique supplied span for {value!r}.")
            return valid[0]

    def schema(self):
        names = list(self.dialogue.capabilities)
        capability = {"enum": names}
        fields = {
            "instructions": TEXT, "operations": items(capability),
            "forbidden": items(record({"operation": {"enum": ["*", *names]}, "resource": TEXT})),
            "terms": items(record({"source": TEXT, "state": TEXT}), 8),
            "records": {"type": "boolean"},
            "repeat": {"type": "boolean"}, "manualLaunch": {"type": "boolean"}, "dataBranch": {"type": "boolean"},
            "handlers": items({"enum": ["recover", "propagate"]}),
            "approvalWording": {"type": "boolean"}, "notificationSubject": {"type": "boolean"},
            "notificationBody": {"type": "boolean"},
        }
        if self.bindings:
            fields["bindings"] = items(record({"name": {"enum": list(self.bindings)}, "source": TEXT}))
        roles = sorted({field for choice in self.dialogue.choices.values() for field in choice.fields})
        if roles:
            number = {"type": "integer", "minimum": 1, "maximum": 32}
            reference = record({"producer": capability, "occurrence": number, "output": {"type": "string"}})
            fields["operands"] = items(record({"operation": capability,
                "occurrence": number, "field": {"enum": roles},
                "value": {"oneOf": [record({"source": TEXT}), reference]}}), 48)
        return record(fields)

    def messages(self):
        catalog = [f"{name}({', '.join(k for k in cap['requiredParams'] + cap['optionalParams'] if k != 'system')}): {cap['description']}" for name, cap in self.dialogue.capabilities.items()]
        bindings = [f"{name} implements {choice.selector['capability']}" for name, choice in self.bindings.items()]
        return self.dialogue.conversation(
            "Read the original request in its own language. Inventory the affirmative work, exclusions and control "
            "flow. List distinct catalog operations actually requested. A prohibition never introduces an operation. "
            "Recovering from an error and continuing are control flow, not resource restoration. Reverting a change "
            "and recovering data from a named point are different operations. List explicitly requested additional "
            "error handlers in source order. recover resumes ordinary execution after handling; propagate leaves "
            "the workflow failed. Merely stopping on an error or declined approval is the default, with no handler. "
            "records means a common procedure is repeated for an explicit list of items. repeat means explicit retries. manualLaunch is an explicit manual launch of the entire workflow. "
            "dataBranch means branching on returned data, not conditional failure handling. "
            "For a forbidden resource copy the exact resource name and the operation it is excluded from; '*' means "
            "all operations on it are forbidden. A backup source may still be excluded as a restore destination. "
            "Bind installed module actions only when their mechanism was requested or its protocol was specified. "
            "Copy a short exact source phrase identifying the mechanism/protocol. A recipient or a deployment target "
            "alone does not request a messaging or orchestration implementation. terms is empty for English or if "
            "no expected state needs translation. For a state expressed in another language, copy the exact source "
            "term and give the plain English adjective describing the expected state. Never translate identifiers "
            "or display text. Specify approvalWording, notificationSubject or notificationBody only when the "
            "request explicitly supplies that message component. "
            "Write concise English operational instructions retaining all exact operands, data dependencies, retry "
            "limits, timing, and outcomes. Identify each object by its original identifier, including when a later "
            "operation acts on that same object. Treat the object and an output describing its state as separate "
            "operands. operands assigns source evidence or a producer output to each explicit operation input. "
            "Use the declared catalog fields. occurrence counts calls of that operation from one, in execution "
            "order (the failure handler follows its protected body). Copy only the exact operative identifier, "
            "value or text. Do not assign exclusions, timing for control blocks, historical background, a "
            "computed template, or a description of a previous operation's output as a fixed literal. For a "
            "returned value choose the producer and its occurrence. Set output to the empty string for a portable "
            "operation, or to the actual output field of a bound action. For translated criteria "
            "copy the source term. An approval gives permission, never a resource value. Omit fields for "
            "which the user supplied no value. A retention duration, recipient, source object and expected "
            "state each have their own distinct role.\nCatalog:\n" + "\n".join(catalog + bindings))

    def prepare(self, packet):
        if not isinstance(packet, dict) or packet.keys() != self.schema()["properties"].keys():
            raise ValueError("Incomplete source inventory.")
        selected = set(packet["operations"])
        if not selected or not selected <= self.dialogue.capabilities.keys():
            raise ValueError("No supported operation inventory.")
        bound = set()
        for binding in packet.get("bindings", []):
            self.source_span(binding["source"])
            label = binding["name"]
            if self.bindings[label].selector["capability"] not in selected:
                raise ValueError("The chosen binding implements an operation outside the request inventory.")
            bound.add(label)
        self.dialogue.localized_terms.clear()
        draft = WorkflowDraft(self.dialogue, selected_bindings=bound, composed=True)
        draft.iterate = packet["records"]
        for label, choice in list(draft.choices.items()):
            name = choice.selector["capability"]
            if name not in selected or choice.selector.get("uses") and label not in bound:
                del draft.choices[label]
                continue
            if label == name:
                aliases = self.dialogue.capabilities[name].get("authoringAliases", {})
                redundant = {key for field, names in aliases.items() if field in choice.fields for key in names}
                draft.choices[label] = replace(choice, fields={k: v for k, v in choice.fields.items() if k not in redundant})
        # Scope flags depend only on this request; the public catalog defines which display roles exist.
        scope = {k: packet[k] for k in draft.scope_schema()["properties"] if k != "failureHandler"}
        scope["failureHandler"] = bool(packet["handlers"])
        draft.select_scope(scope)
        for term in packet["terms"]:
            source = self.source_span(term["source"])
            state = term["state"]
            if not isinstance(state, str) or not re.fullmatch(r"[a-zA-Z]+(?:[ -][a-zA-Z]+){0,4}", state):
                raise ValueError("Invalid localized semantic state.")
            if source in draft.terms and draft.terms[source] != state:
                raise ValueError("Conflicting translations of the same state.")
            draft.terms[source] = state
        excluded = {(x["operation"], self.source_span(x["resource"])) for x in packet["forbidden"]}
        for fact in packet.get("operands", []):
            name, number, field = fact["operation"], fact["occurrence"], fact["field"]
            if name not in selected or type(number) is not int or not 1 <= number <= 32:
                raise ValueError("A literal requires a selected operation and a positive occurrence.")
            entry = self.dialogue.capabilities[name]
            canonical = next((k for k, aliases in entry.get("authoringAliases", {}).items() if field in aliases), field)
            choices = [(label, c) for label, c in draft.choices.items() if c.selector["capability"] == name]
            if any(label in bound for label, _ in choices):
                choices = [(label, c) for label, c in choices if label in bound]
            choices = [(label, c) for label, c in choices if canonical in c.fields]
            if len(choices) != 1:
                # A shared capability can have multiple explicitly selected mechanisms.
                # The actual invocation must disambiguate their individual inputs.
                if choices:
                    continue
                raise ValueError(f"{name} has no requested operand {canonical!r} in the selected signature.")
            label, choice = choices[0]
            supplied = fact["value"]
            if "producer" in supplied:
                producer, index, output = supplied["producer"], supplied["occurrence"], supplied["output"]
                if producer not in selected or type(index) is not int or not 1 <= index <= 32:
                    raise ValueError("A result needs a selected producer and positive occurrence.")
                if output and not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", output):
                    raise ValueError("A result field must be a declared output name.")
                value = {"producer": producer, "occurrence": index, "output": output}
            else:
                source = self.source_span(supplied["source"])
                if (name, source) in excluded or ("*", source) in excluded:
                    raise ValueError(f"{name}.{field} names an expressly excluded operand {source!r}.")
                key = "sourceTerm" if source in draft.terms and canonical in entry.get("localizableParams", ()) else "quote"
                # An unquoted explanatory clause is not evidence that the whole phrase
                # is literal data. The sketch can still bind explicit multiword text.
                if (key == "quote" and len(source.split()) > 1 and source not in self.dialogue.arguments.quoted
                        and source not in self.dialogue.arguments.context.values()):
                    continue
                value = {key: source}
                self.dialogue.argument_value(choice, canonical, value)
            operands = draft.source_operands.setdefault((label, number), {})
            if canonical in operands and operands[canonical] != value:
                raise ValueError(f"Conflicting source values for {label} occurrence {number}.{canonical}.")
            operands[canonical] = value
        return draft, selected, excluded


def check_inventory(result, selected, excluded, dispositions, bindings=(), handler_template=None):
    intent = result.get("normalizedIntent")
    if not intent:
        return
    seen, handlers, used = set(), [], set()

    def walk(group):
        for node in group:
            name = node.get("capability")
            if name:
                seen.add(name)
                if node.get("uses"):
                    used.add(node["uses"])
                for value in node["params"].values():
                    if isinstance(value, str) and ((name, value) in excluded or ("*", value) in excluded):
                        raise ValueError(f"{name} uses the expressly excluded operand {value!r}.")
            if node["kind"] == "attempt":
                handlers.append(node["disposition"])
            for arm in ("body", "onFailure", "then", "otherwise"):
                walk(node.get(arm, []))

    for flow in intent["workflows"]:
        walk(flow["body"])
    if seen != selected:
        raise ValueError("The workflow must include each requested operation. Missing: " + ", ".join(sorted(selected - seen)))
    if set(bindings) - used:
        raise ValueError("Use the requested implementation: " + ", ".join(sorted(set(bindings) - used)))
    if handlers != dispositions and dispositions != handler_template:
        raise ValueError("The requested error handler outcomes, in source order, are: " + ", ".join(dispositions))


def composed_completion(llm, payload, output_tokens=4096):
    from llama_cpp import LlamaGrammar
    from local_gguf import complete_full_proposal

    dialogue = StagedDialogue(payload)
    inventory = RequestInventory(dialogue)
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    request_id = "source-inventory"

    def ask(messages, grammar, limit):
        nonlocal request_id
        remaining = min(limit, output_tokens - usage["completion_tokens"])
        if remaining < 32:
            raise ValueError("The output budget is exhausted.")
        response = llm.create_chat_completion(messages=messages, grammar=grammar, temperature=0, seed=42, max_tokens=remaining)
        request_id = response["id"]
        for key in usage:
            usage[key] += response["usage"][key]
        selection = response["choices"][0]
        if selection["finish_reason"] != "stop":
            raise ValueError("Incomplete model response.")
        return selection["message"]["content"]

    schema = LlamaGrammar.from_json_schema(json.dumps(inventory.schema()), verbose=False)
    try:
        inventory_messages = inventory.messages()
        for attempt in range(2):
            inventory_reply = ask(inventory_messages, schema, 1300)
            try:
                packet = json.loads(inventory_reply)
                if packet.get("handlers"):
                    additional, _ = review_failure_scope(llm, ClauseSelection(dialogue), usage, output_tokens)
                    if not additional:
                        packet["handlers"] = []
                draft, selected, excluded = inventory.prepare(packet)
                break
            except (ValueError, KeyError) as error:
                if attempt:
                    raise
                inventory_messages += [{"role": "assistant", "content": inventory_reply}, {"role": "user", "content":
                    f"Correct the source inventory using the original request. The reader reported: {error}"}]
        messages = draft.messages()
        configured = {label: sorted(dialogue.actions[c.selector["uses"]].get("publicSystemInputs", {}).get(c.selector["systemType"], {}))
                      for label, c in draft.choices.items() if "uses" in c.selector}
        messages[0]["content"] += (
            "\nUse each operand once. Fixed source operands listed below are already bound on that particular "
            "occurrence; omit those keywords in the sketch. Supply any remaining evidence and dependencies. Omit "
            "unspecified fields. A portable operation returns the value itself (result1); only bound actions have "
            "named outputs. Use the same variable whenever the user refers to the result of that operation. "
            "A distinct resource has its own operands and its own control region. A failure handler with outcome "
            "recover needs no raise. To instantiate a template explicitly supplied by the user, use "
            'fill("exact source template", placeholder="exact source value"). To assemble explicitly requested '
            'text from several source values use words("part", "part"). For a service address on a bound action '
            'set system=using(field="exact value") using only declared public system inputs. Available fields: '
            + json.dumps(configured) + ". A localized expected state may be written as term(source) using only these approved source terms: "
            + json.dumps(draft.terms, ensure_ascii=False))
        if draft.iterate:
            messages[0]["content"] += (" For a common operation sequence on supplied records, use a finite loop, e.g. "
                'for item1, item2 in [("first-name", "first-value"), ("second-name", "second-value")]: '
                "followed by the body on new indented lines. Copy actual row values from this request. "
                "Columns can supply arguments or substitutions inside fill and words. Keep each item's "
                "failure handler inside the loop when the next item must proceed independently.")
        messages[-1] = {**messages[-1], "content": messages[-1]["content"] + "\nOperational interpretation: " + packet["instructions"]
                        + "\nHandler outcomes (in order): " + json.dumps(packet["handlers"])
                        + "\nFixed source operands: " + json.dumps([
                            [label, occurrence, params] for (label, occurrence), params in draft.source_operands.items()
                        ], ensure_ascii=False)}
        grammar = LlamaGrammar.from_string(draft.grammar(), verbose=False)
        for attempt in range(3):
            program = ask(messages, grammar, 1100)
            try:
                result = complete_full_proposal(draft.read(program), payload["input"]["request"])
                check_inventory(result, selected, excluded, packet["handlers"],
                                [inventory.bindings[x["name"]].selector["uses"] for x in packet.get("bindings", [])],
                                draft.handler_template)
                return confirm_optional_text(llm, draft, ClauseSelection(dialogue), result, usage, request_id,
                                             output_tokens, clause_bound=True)
            except ValueError as exc:
                if attempt == 2:
                    raise
                messages = [*messages, {"role": "assistant", "content": program},
                            {"role": "user", "content": "Correct the whole workflow against the original request: " + str(exc)}]
    except (ValueError, KeyError) as exc:
        return {"kind": "cannot-plan", "reason": str(exc)}, usage, request_id
