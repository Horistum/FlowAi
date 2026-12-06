"""Author a workflow outline, then bind the arguments of exactly those operations."""
from collections import Counter
from dataclasses import dataclass
import json
import re

from operations_profile import GroundedArguments, OperationDialogue, StepChoice, bound_choices, record


# Bounds enforced by the structured Intent frontend as well as the provider.
MAX_STATEMENTS = 2000
MAX_DEPTH = 64

TEXT = {"type": "string", "minLength": 1}
QUESTION = record({"question": TEXT})
LIMITATION = record({"limitation": TEXT})


def terminal(value, evidence=()):
    if isinstance(value, dict) and len(value) == 1:
        if "question" in value:
            reply = OperationDialogue.clarification([value["question"]])
            spelling = value["question"].strip().rstrip(".?!").casefold()
            if any(spelling == text.strip().rstrip(".?!").casefold() for text in evidence):
                raise ValueError("The model repeated the supplied information instead of identifying a missing decision.")
            return reply
        if isinstance(value.get("limitation"), str) and value["limitation"].strip():
            return {"kind": "cannot-plan", "reason": value["limitation"]}
    return None


def block():
    return {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/statement"}}


class StagedDialogue(OperationDialogue):
    def __init__(self, payload):
        super().__init__(payload)
        self.choices = {choice.selector["capability"]: choice for choice in self.catalog.values()}
        self.actions = {action["uses"]: action for action in self.inputs["moduleBindings"]}
        for choice in bound_choices(self.capabilities, self.actions.values()):
            sel = choice.selector
            action = self.actions[sel["uses"]]
            label = sel["uses"]
            if len(action["capabilities"]) > 1:
                label += "/" + sel["capability"]
            if len(action["requiredSystemConfig"]) > 1:
                label += "@" + sel["systemType"]
            self.choices[label] = choice
        self.predicates = {
            label: [field for field in action.get("requiredOutputs", []) if action["outputs"].get(field) == "boolean"]
            for label, choice in self.choices.items() if (action := self.actions.get(choice.selector.get("uses")))
        }
        if any("outputs" not in a or "literalKinds" not in a for a in self.actions.values()):
            raise ValueError("The staged profile needs the compiler's typed action inventory.")

    def schema(self):
        operation = record({"do": {"enum": list(self.choices)}, "for": TEXT})
        attempt = record({"attempt": block(), "onFailure": block(), "disposition": {"enum": ["propagate", "recover"]}})
        retry = record({"retry": block(), "maxAttempts": {"type": "integer", "minimum": 1, "maximum": 100},
                        "delaySeconds": {"type": "integer", "minimum": 0, "maximum": 3600}})
        body = record({"manual": {"type": "boolean"}, "body": block()})
        statements = [operation, attempt, retry]
        if any(self.predicates.values()):
            statements.append(record({"if": TEXT, "then": block(), "otherwise": {**block(), "minItems": 0}}))
        return {"$defs": {"statement": {"oneOf": statements}},
                "oneOf": [body, QUESTION, LIMITATION]}

    def messages(self):
        rows = [f"{key}: {choice.guide}" for key, choice in self.choices.items()]
        controls = ""
        if any(self.predicates.values()):
            rows.extend(f"{label} required Boolean outputs: {', '.join(names)}"
                        for label, names in self.predicates.items() if names)
            controls = ("Number operations s1, s2, etc. For an explicit decision based on an earlier required "
                        "Boolean output, use if (e.g. s1.flag), then and otherwise. ")
        return self.conversation(
            controls + "Plan only the operations that run inside the requested workflow. Select each do from the inventory. "
            "Prefer an installed action when the user requests that implementation. Uppercase names are portable "
            "semantics, including human approval. Copy a short exact phrase or resource name from the request "
            "into for to identify the purpose of this occurrence. Repeat operations for distinct resources. "
            "Put operations in execution order. An ordinary failure already stops subsequent work. Put actions "
            "that must run only on failure inside onFailure, protecting the whole requested group in attempt. "
            "Use recover only to continue after its handler, propagate to fail the workflow. "
            "Use retry only for requested bounded repeated attempts, with total attempts and fixed seconds. "
            "Set manual true only for an explicitly manual or on-demand trigger. Omit excluded actions. "
            "Implementation arguments and links to earlier results are filled in the next pass. If required "
            "service details are missing, ask a single specific question. If the vocabulary cannot express a "
            "required action or control, state a limitation. Never invent an endpoint or simulate work by "
            "putting a list of instructions into a generic operation. No actions are executed.\n"
            + "\n".join(rows))

    def details(self, outline):
        return OperationFields(self, outline)


@dataclass
class Slot:
    choice: StepChoice
    evidence: str
    previous: str | None
    sources: dict
    anchor: str | None = None


class OperationFields:
    def __init__(self, dialogue, outline):
        if (not isinstance(outline, dict) or set(outline) != {"manual", "body"}
                or type(outline["manual"]) is not bool):
            raise ValueError("Expected a workflow outline and manual trigger decision.")
        self.dialogue = dialogue
        self.manual = outline["manual"]
        self.slots = {}
        self.controls = 0
        self.body = self._walk(outline["body"], {}, None)

    def _walk(self, group, available, previous, *, retrying=False, depth=0):
        if depth > MAX_DEPTH:
            raise ValueError("Workflow outline exceeds the Intent nesting limit.")
        if not isinstance(group, list) or not group:
            raise ValueError("Expected a nonempty operation group.")
        available = dict(available)
        body = []
        for item in group:
            if len(self.slots) + self.controls >= MAX_STATEMENTS:
                raise ValueError("Workflow outline exceeds the Intent statement limit.")
            if not isinstance(item, dict):
                raise ValueError("Expected a statement in the outline.")
            if set(item) in ({"do", "for"}, {"do", "for", "at"}):
                choice = self.dialogue.choices.get(item["do"])
                if choice is None:
                    raise ValueError("Unknown operation in the outline.")
                evidence = self.dialogue.arguments.resolve({"quote": item["for"]})
                anchor = item.get("at")
                if "at" in item and (not isinstance(anchor, str) or anchor not in ClauseSelection.anchors(evidence)):
                    raise ValueError("An operation anchor must name a word occurrence in its source sentence.")
                key = f"s{len(self.slots) + 1}"
                self.slots[key] = Slot(choice, evidence, previous, available.copy(), anchor)
                body.append({"kind": "operation", "id": key, "capability": choice.selector["capability"]})
                if action := choice.selector.get("uses"):
                    for name, kind in self.dialogue.actions[action]["outputs"].items():
                        available[f"{key}.{name}"] = kind
                elif self.dialogue.capabilities[choice.selector["capability"]].get("loweringStrategy") != "approval-gate":
                    available[key] = "any"
                previous = key
                continue
            if retrying and ("retry" in item or "attempt" in item):
                raise ValueError("Nested retry and recovery controls are unsupported inside retry.")
            self.controls += 1
            control = {"id": f"region{self.controls}"}
            if set(item) == {"attempt", "onFailure", "disposition"} and item["disposition"] in ("propagate", "recover"):
                control.update(kind="attempt", disposition=item["disposition"],
                               body=self._walk(item["attempt"], available, previous, depth=depth + 1),
                               onFailure=self._walk(item["onFailure"], available, previous, depth=depth + 1))
            elif set(item) == {"if", "then", "otherwise"}:
                ref = item["if"]
                if not isinstance(ref, str) or available.get(ref) != "boolean":
                    raise ValueError("The condition requires a visible earlier Boolean output.")
                producer, _, field = ref.partition(".")
                action = self.dialogue.actions[self.slots[producer].choice.selector["uses"]]
                if field not in action.get("requiredOutputs", []):
                    raise ValueError("An optional output cannot determine a Boolean branch.")
                control.update(kind="branch", when="ref:" + ref,
                               then=self._walk(item["then"], available, previous, retrying=retrying, depth=depth + 1),
                               otherwise=[] if item["otherwise"] == [] else
                               self._walk(item["otherwise"], available, previous, retrying=retrying, depth=depth + 1))
            elif set(item) == {"retry", "maxAttempts", "delaySeconds"}:
                count, delay = item["maxAttempts"], item["delaySeconds"]
                if type(count) is not int or not 1 <= count <= 100 or type(delay) is not int or not 0 <= delay <= 3600:
                    raise ValueError("Retry requires 1..100 attempts and a delay of 0..3600 seconds.")
                control.update(kind="retry", maxAttempts=count, delaySeconds=delay,
                               body=self._walk(item["retry"], available, previous, retrying=True, depth=depth + 1))
            else:
                raise ValueError("Unknown workflow control.")
            body.append(control)
            # Results local to an attempt arm or an individual retry iteration
            # are not guaranteed to be available outside that region.
        return body

    @staticmethod
    def sources(slot, field):
        kind = slot.choice.fields[field]
        return [name for name, produced in slot.sources.items() if kind in (produced, "any")]

    def schema(self, key=None):
        missing = record({"missing": {"const": True}})
        arguments = self.dialogue.arguments
        if key:
            original = self.dialogue.inputs
            # The current clause gives the decoder a small first-choice vocabulary;
            # exact quoted spans elsewhere in the request are still admissible.
            arguments = GroundedArguments({**original, "request": {**original["request"], "userText": self.slots[key].evidence}})
        definitions = arguments.definitions(missing)
        if key:
            # Boolean decoding admits only grounded literals. Another clause can supply their value.
            definitions["booleanArgument"] = self.dialogue.arguments.boolean_definition(missing)
        steps = {}
        for name, slot in self.slots.items():
            if key and name != key:
                continue
            fields = {}
            for field, kind in slot.choice.fields.items():
                literal = {"$ref": "#/$defs/" + ("booleanArgument" if kind == "boolean" else "argument")}
                forms = [literal]
                if outputs := self.sources(slot, field):
                    forms.append(record({"from": {"enum": outputs}}))
                if field not in slot.choice.required:
                    forms.insert(0, {"type": "null"})
                fields[field] = {"oneOf": forms} if len(forms) > 1 else literal
            steps[name] = record(fields, required=list(slot.choice.required))
        return {"$defs": definitions, **record(steps)}

    def messages(self, key=None):
        rows = []
        for name, slot in self.slots.items():
            if key and name != key:
                continue
            occurrence = f" at source word {slot.anchor!r}" if slot.anchor else ""
            rows.append(f"{name}{occurrence} in {slot.evidence!r}: {slot.choice.row()}. Available earlier results: "
                        + json.dumps({ref: [self.slots[ref.partition(".")[0]].choice.selector, kind]
                                      for ref, kind in slot.sources.items()}))
        return self.dialogue.conversation(
            "Fill the named input fields of these exact operation slots. Read the original request, every "
            "previous answer, and the purpose of each occurrence. Bind every requested detail to its actual "
            "field, including optional fields when requested. Omit unspecified optional fields. Use literal "
            "words from the request, {\"quote\":\"exact multiword phrase\"}, or {\"context\":\"/pointer\"}. "
            "To consume a result from this run, put {\"from\":\"producer or producer.field\"} in the receiving "
            "field. Ordering alone does not pass data. Use the output that contains the requested data, not "
            "a success flag. Reuse the actual producer, even if approval or another operation intervenes. "
            'If the operation needs an unknown value, put {"missing":true} in its specific argument slot. '
            "Never fill missing data with an arbitrary word from the request. Never create a URL, "
            "command, resource or credential. "
            "Operation slots in control context:\n" + json.dumps(self.body, ensure_ascii=False)
            + "\nFields (? optional):\n" + "\n".join(rows))

    def reply(self, fields):
        if outcome := terminal(fields, self.dialogue.arguments.texts):
            return outcome
        if not isinstance(fields, dict) or fields.keys() != self.slots.keys():
            raise ValueError("Expected the arguments of every outlined operation.")
        systems, materialized = [], {}
        for key, slot in self.slots.items():
            choice = slot.choice
            args = fields[key]
            if (not isinstance(args, dict) or not set(choice.required) <= args.keys()
                    or not args.keys() <= choice.fields.keys()):
                raise ValueError(f"Unexpected or missing parameters for {key}.")
            params = {}
            prerequisites = [slot.previous] if slot.previous else []
            for field, value in args.items():
                if value is None and field not in choice.required:
                    continue
                if isinstance(value, dict) and set(value) == {"from"}:
                    ref = value["from"]
                    if ref not in self.sources(slot, field):
                        raise ValueError(f"No compatible earlier result {ref!r} for {key}.{field}.")
                    producer = ref.partition(".")[0]
                    if producer not in prerequisites:
                        prerequisites.append(producer)
                    params[field] = "ref:" + ref
                elif isinstance(value, dict) and set(value) == {"missing"} and value["missing"] is True:
                    operation = choice.selector.get("uses", choice.selector["capability"])
                    return OperationDialogue.clarification([f"What value should {operation} use for '{field}'?"])
                else:
                    params[field] = self.dialogue.argument_value(choice, field, value)
            node = {"kind": "operation", "id": key, "capability": choice.selector["capability"], "params": params}
            if prerequisites:
                node["requires"] = prerequisites
            if "uses" in choice.selector:
                node["uses"] = choice.selector["uses"]
                params["system"] = "system_" + key
                systems.append({"name": params["system"], "type": choice.selector["systemType"]})
            materialized[key] = node

        def populate(group):
            result = []
            for node in group:
                if node["kind"] == "operation":
                    result.append(materialized[node["id"]])
                else:
                    result.append({k: populate(v) if k in ("body", "onFailure", "then", "otherwise") else v for k, v in node.items()})
            return result

        intent = {"intentVersion": "3.1", "kind": "FlowIntentDocument", "name": "goal",
                  "workflows": [{"name": "goal", "kind": "CUSTOM", "body": populate(self.body)}]}
        if systems:
            intent["systems"] = systems
        if self.manual:
            intent["triggers"] = [{"id": "start", "type": "MANUAL", "workflows": ["goal"]}]
        return {"normalizedIntent": intent}


class SlotArguments:
    """Keep each model decision focused on a single operation and its real producers."""

    def __init__(self, plan):
        self.plan = plan
        self.keys = iter(plan.slots)
        self.key = next(self.keys)
        self.fields = {}

    def schema(self):
        return self.plan.schema(self.key)

    def messages(self):
        return self.plan.messages(self.key)

    def accept(self, value):
        if not isinstance(value, dict) or set(value) != {self.key} or not isinstance(value[self.key], dict):
            raise ValueError("Expected the named arguments of the current operation.")
        args = value[self.key]
        slot = self.plan.slots[self.key].choice
        if set(slot.required) - args.keys() or args.keys() - slot.fields.keys():
            raise ValueError("Unexpected or missing catalog parameter.")
        for field, selected in args.items():
            if isinstance(selected, dict) and selected == {"missing": True}:
                operation = slot.selector.get("uses", slot.selector["capability"])
                return OperationDialogue.clarification([f"What value should {operation} use for '{field}'?"])
        self.fields.update(value)
        self.key = next(self.keys, None)
        if self.key is None:
            return self.plan.reply(self.fields)
        return None


class ClauseSelection:
    """Give every sentence an answer slot so a short outline cannot silently skip the rest."""

    def __init__(self, outline):
        self.outline = outline
        self.markers = ("@context", "@manual", "@handler", "@retry", "@order")
        if any(outline.predicates.values()):
            self.markers += ("@branch",)
        text = outline.inputs["request"]["userText"]
        # Split at sentence/paragraph boundaries, retaining punctuation and URLs.
        # A quoted label can itself contain a sentence. Keep it intact as evidence.
        quoted = re.compile(r'''"[^"\n]+"|`[^`\n]+`|«[^»\n]+»|„[^“\n]+“|“[^”\n]+”|‘[^’\n]+’''')
        protected = list(quoted.finditer(text))
        start = 0
        clauses = []
        for boundary in re.finditer(r"(?<=[.!?;])\s+|\n+", text):
            if any(span.start() < boundary.start() < span.end() for span in protected):
                continue
            if clause := text[start:boundary.start()].strip():
                clauses.append(clause)
            start = boundary.end()
        if clause := text[start:].strip():
            clauses.append(clause)
        self.clauses = {f"c{i}": s for i, s in enumerate(clauses, 1)}

    @staticmethod
    def anchors(sentence):
        # Two occurrences of the same word can introduce work on different resources.
        return {f"{i}:{word}": word for i, word in enumerate(sentence.split(), 1)}

    def schema(self):
        simple = {"enum": [*self.outline.choices, *self.markers]}
        fields = {}
        for key, sentence in self.clauses.items():
            anchors = self.anchors(sentence)
            operation = record({"at": {"enum": list(anchors)}, "do": {"$ref": "#/$defs/action"}})
            compound = {"type": "array", "minItems": 2,
                        "items": {"oneOf": [operation, {"enum": list(self.markers[1:])}]}}
            # Each action needs its own source occurrence and each control can appear once.
            # Large native bounded repetitions are expensive. The reader enforces this limit too.
            maximum = len(anchors) + len(self.markers) - 1
            if maximum <= 64:
                compound["maxItems"] = maximum
            fields[key] = {"oneOf": [{"$ref": "#/$defs/simple"}, compound]}
        return {"$defs": {"simple": simple, "action": {"enum": list(self.outline.choices)}},
                "oneOf": [record(fields), QUESTION, LIMITATION]}

    def messages(self):
        inventory = [f"{name}: {self.outline.capabilities[choice.selector['capability']]['description']}"
                     for name, choice in self.outline.choices.items()]
        instructions = (
            "Read the ticket and label each numbered sentence. For one action return a single inventory name as "
            "a JSON string. For a prohibition, background or simple stop on failure return '@context'. "
            "Choose one implementation per occurrence. Prefer a portable action unless the ticket needs a named "
            "implementation. A manual trigger is @manual, repeated attempts @retry, a failure-only action @handler, "
            "a decision based on a Boolean output @branch, and rearrangement for execution order @order. "
            "Only for multiple actions or controls in one sentence use an array. Each action in the array has "
            "an at key (one-based word position, colon, exact word) and a do key naming its operation. "
            'The usual response looks like {"c1":"<action name>","c2":"@context"}. '
            'Use {"at":"2:word","do":"<action name>"} only inside a compound decision. '
            "Anchor distinct actions at distinct verbs or resources. Put ordinary actions first, then @handler, "
            "then just the actions to run on failure. Use a single control string for a control alone. "
            "An instruction that repeats an earlier step adds @retry without a second copy of the action. "
            "Ask one focused question when required information is missing. State a limitation for unsupported work. "
            "Use all previous answers.\nInventory:\n" + "\n".join(inventory))
        messages = self.outline.conversation(instructions)
        messages[1]["content"] += "\n\nSentences to label:\n" + json.dumps(self.clauses, ensure_ascii=False)
        return messages

    def decisions(self, sentence, value):
        if isinstance(value, str) and (value in self.markers or value in self.outline.choices):
            return [(value, None)]
        anchors = self.anchors(sentence)
        if not isinstance(value, list) or not 2 <= len(value) <= len(anchors) + len(self.markers) - 1:
            raise ValueError("Expected one decision or a compound source sentence.")
        selected = []
        seen = set()
        for item in value:
            if isinstance(item, str) and item in self.markers[1:]:
                identity, name, anchor = item, item, None
            elif (isinstance(item, dict) and set(item) == {"at", "do"} and isinstance(item["at"], str)
                  and item["at"] in anchors and isinstance(item["do"], str) and item["do"] in self.outline.choices):
                identity, name, anchor = item["at"], item["do"], item["at"]
            else:
                raise ValueError("Every compound operation needs an anchor in its own sentence and an installed choice.")
            if identity in seen:
                raise ValueError("A source occurrence or control was selected twice in one sentence.")
            seen.add(identity)
            selected.append((name, anchor))
        return selected

    def next(self, selection):
        if not isinstance(selection, dict) or selection.keys() != self.clauses.keys():
            raise ValueError("Expected an operation selection for every source sentence.")
        operations, handlers, markers = {}, {}, Counter()
        for clause, sentence in self.clauses.items():
            selected = []
            handler_start = None
            for name, anchor in self.decisions(sentence, selection[clause]):
                if name in self.markers:
                    markers[name] += 1
                    if name == "@handler":
                        handler_start = len(selected)
                else:
                    if len(operations) >= MAX_STATEMENTS:
                        raise ValueError("Selected workflow exceeds the Intent statement limit.")
                    key = f"s{len(operations) + 1}"
                    operations[key] = {"do": name, "for": sentence}
                    if anchor is not None:
                        operations[key]["at"] = anchor
                    selected.append(key)
            if handler_start is not None:
                # A sole action has unambiguous ownership on either side of the marker.
                failure_actions = selected if len(selected) == 1 else selected[handler_start:]
                if not failure_actions:
                    raise ValueError("A failure handler must select at least one operation.")
                handlers[clause] = failure_actions
        if not operations:
            raise ValueError("No requested operation was identified across the source sentences.")
        manual = "@manual" in markers
        if {"@handler", "@retry", "@branch", "@order"}.isdisjoint(markers):
            return self.outline.details({"manual": manual, "body": list(operations.values())})
        return OutlineLayout(self.outline, operations, handlers, manual, markers)


class OutlineLayout:
    """Compose selected occurrences without asking the model to enumerate their arguments again."""

    def __init__(self, dialogue, operations, handlers, manual, markers):
        self.dialogue = dialogue
        self.operations = operations
        self.handlers = handlers
        self.manual = manual
        self.markers = markers
        handler_ids = {key for group in handlers.values() for key in group}
        self.ordinary = [key for key in operations if key not in handler_ids]
        self.failure_only = bool(handlers and self.ordinary and {"@retry", "@branch", "@order"}.isdisjoint(markers))
        self.retry_with_handler = (markers["@retry"] == len(handlers) == len(self.ordinary) == 1
                                   and {"@branch", "@order"}.isdisjoint(markers))

    def schema(self):
        if self.failure_only:
            slot = {"enum": self.ordinary}
            bounds = record({"first": slot, "last": slot, "disposition": {"enum": ["propagate", "recover"]}})
            return {"oneOf": [record(dict.fromkeys(self.handlers, bounds)), QUESTION, LIMITATION]}
        outline = self.dialogue.schema()
        controls = {"attempt": "@handler", "retry": "@retry", "if": "@branch"}
        statements = [{"enum": list(self.operations)}]
        for form in outline["$defs"]["statement"]["oneOf"][1:]:
            if any(marker in self.markers and field in form["properties"] for field, marker in controls.items()):
                statements.append(form)
        outline["$defs"]["statement"]["oneOf"] = statements
        outline["oneOf"][0] = record({"body": block()})
        if self.retry_with_handler:
            slot = {"enum": self.ordinary}
            bounds = record({"first": slot, "last": slot,
                             "maxAttempts": {"type": "integer", "minimum": 1, "maximum": 100},
                             "delaySeconds": {"type": "integer", "minimum": 0, "maximum": 3600},
                             "disposition": {"enum": ["propagate", "recover"]}})
            outline["oneOf"].insert(0, bounds)
        return outline

    def messages(self):
        instructions = (
            "The operations have been selected from the request. Each s-number is one occurrence. "
            "Use the original request to decide the control flow. "
            + ("Select the inclusive FIRST and LAST ordinary operation to retry. Supply the total number of "
               "attempts and delay in seconds. Use these bounds if the failure actions run after exhausting all attempts. "
               "You may also use body with an attempt around the retry and its exhaustion handler. Handling each failed attempt inside retry is unsupported; report that limitation if requested. "
               if self.retry_with_handler else
               "For each failure handler select the FIRST and LAST ordinary operations it protects. These are "
               "inclusive. Use propagate to stop with the original failure or recover to continue. "
               "Handler operations: " + json.dumps(self.handlers) if self.failure_only else
               "Place every operation number exactly once inside body, using an attempt with onFailure "
               "and disposition (recover or propagate), bounded retry, or a required Boolean if/then/otherwise "
               "when requested. Preserve the intended order. The body is an array of operation numbers or regions. ")
            + " Ask if a required decision is missing.\nSelected operations:\n"
            + json.dumps(self.operations, ensure_ascii=False))
        return self.dialogue.conversation(instructions)

    def next(self, layout):
        if self.retry_with_handler and not (isinstance(layout, dict) and "body" in layout):
            if (not isinstance(layout, dict)
                    or set(layout) != {"first", "last", "maxAttempts", "delaySeconds", "disposition"}
                    or layout["first"] not in self.ordinary or layout["last"] not in self.ordinary):
                raise ValueError("Expected the protected range and bounds of the retry.")
            first, last = self.ordinary.index(layout["first"]), self.ordinary.index(layout["last"])
            if last < first:
                raise ValueError("The selected retry range is reversed.")
            handler = next(iter(self.handlers.values()))
            node = {"attempt": [{"retry": [self.operations[k] for k in self.ordinary[first:last + 1]],
                                 "maxAttempts": layout["maxAttempts"], "delaySeconds": layout["delaySeconds"]}],
                    "onFailure": [self.operations[k] for k in handler], "disposition": layout["disposition"]}
            body = [self.operations[k] for k in self.ordinary[:first]] + [node] + [
                self.operations[k] for k in self.ordinary[last + 1:]]
        elif self.failure_only:
            if not isinstance(layout, dict) or layout.keys() != self.handlers.keys():
                raise ValueError("Expected the protected range of each failure handler.")
            by_start = {}
            covered = set()
            for clause, handler_ids in self.handlers.items():
                region = layout[clause]
                if (not isinstance(region, dict) or set(region) != {"first", "last", "disposition"}
                        or region["disposition"] not in ("recover", "propagate")):
                    raise ValueError("Invalid recovery disposition or protected range.")
                first, last = self.ordinary.index(region["first"]), self.ordinary.index(region["last"])
                protected = self.ordinary[first:last + 1]
                if not protected or covered.intersection(protected):
                    raise ValueError("The selected failure handler ranges overlap or are reversed.")
                covered.update(protected)
                by_start[protected[0]] = {"attempt": [self.operations[k] for k in protected],
                                          "onFailure": [self.operations[k] for k in handler_ids],
                                          "disposition": region["disposition"]}
            body = [by_start.get(k, self.operations[k]) for k in self.ordinary if k in by_start or k not in covered]
        else:
            used, predicates, controls = [], [], Counter()
            handlers = {key for group in self.handlers.values() for key in group}

            handler_groups = []

            def expand(group, handler_members=None, depth=0):
                if depth > MAX_DEPTH:
                    raise ValueError("Workflow layout exceeds the Intent nesting limit.")
                if not isinstance(group, list):
                    raise ValueError("Expected an ordered group of operations.")
                result = []
                for node in group:
                    if isinstance(node, str) and node in self.operations:
                        if handlers and (node in handlers) != (handler_members is not None):
                            raise ValueError("Failure-only work moved outside a failure handler.")
                        if handler_members is not None:
                            handler_members.add(node)
                        used.append(node)
                        result.append(self.operations[node])
                    elif isinstance(node, dict):
                        expanded = dict(node)
                        # JSON object member order has no control-flow meaning.
                        for arm in ("attempt", "retry", "onFailure", "then", "otherwise"):
                            if arm in node:
                                members = handler_members
                                if arm == "onFailure":
                                    members = set()
                                    handler_groups.append(members)
                                expanded[arm] = expand(node[arm], members, depth + 1)
                        if "retry" in expanded:
                            controls["@retry"] += 1
                        if "onFailure" in expanded:
                            controls["@handler"] += 1
                        if "if" in expanded:
                            controls["@branch"] += 1
                            predicates.append(expanded)
                        result.append(expanded)
                    else:
                        raise ValueError("Only selected occurrences can appear in the composed workflow.")
                return result

            if not isinstance(layout, dict) or set(layout) != {"body"}:
                raise ValueError("Expected an operation layout.")
            body = expand(layout["body"])
            if any(controls[k] != self.markers[k] for k in ("@retry", "@handler", "@branch")):
                raise ValueError("The operation layout added or omitted selected controls.")
            if sorted(used) != sorted(self.operations):
                raise ValueError("The operation layout omitted or repeated a selected occurrence.")
            if {frozenset(group) for group in handler_groups} != {frozenset(group) for group in self.handlers.values()}:
                raise ValueError("The operation layout mixed occurrences from distinct failure handlers.")
            ordinal = {key: f"s{i}" for i, key in enumerate(used, 1)}
            for predicate in predicates:
                ref = predicate["if"]
                source, separator, field = ref.partition(".") if isinstance(ref, str) else ("", "", "")
                if not separator or source not in ordinal:
                    raise ValueError("The condition does not name a selected producer field.")
                predicate["if"] = ordinal[source] + "." + field
        return self.dialogue.details({"manual": self.manual, "body": body})
