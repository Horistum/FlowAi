# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Author a workflow outline, then bind the arguments of exactly those operations."""
from collections import Counter
from dataclasses import dataclass
import json
import re

from operations_profile import (GroundedArguments, JoinedOutput, OperationDialogue, StepChoice,
                                bound_choices, literal_value, record)


# Bounds enforced by the structured Intent frontend as well as the provider.
MAX_STATEMENTS = 2000
MAX_DEPTH = 64
CONCRETE_OUTPUTS = frozenset(("text", "number", "boolean", "list", "map", "duration", "artifact", "json", "yaml"))

# Recognize only clause-local total invocations. "Retry twice" and an
# arbitrary bound elsewhere can mean different things; do not infer them.
ATTEMPT_WORDS = dict(zip("zero one two three four five six seven eight nine ten".split(), range(11)))
LOCAL_ATTEMPTS = re.compile(
    r"(?P<verb>[\w-]+) [\w./:-]+ (?:(?P<adverb>once|twice)|"
    r"(?:up to |at most )?(?P<count>[1-9][0-9]?|100|"
    + "|".join(list(ATTEMPT_WORDS)[1:])
    + r") times)[.!?;]?", re.IGNORECASE)
# An explicit total and fixed interval at the end of the same clause.
NUMBER = r"(?:[0-9]+|" + "|".join(ATTEMPT_WORDS) + ")"
FIXED_RETRY = re.compile(
    r"\S.+?\s+(?:up to|at most) (?P<count>" + NUMBER + r") attempts? with "
    r"(?P<delay>" + NUMBER + r") seconds? between attempts[.!?;]?", re.IGNORECASE)
POSTFIX_HANDLER = re.compile(r"^on failure,?\s+(?=\S)(?!of\b|in\b|during\b|if\b|while\b|to\b|after\b|before\b)",
                             re.IGNORECASE)
EXHAUSTION_HANDLER = re.compile(r"^(?:only )?(?:on|after) exhaustion,?\s+(?=\S)(?!of\b)", re.IGNORECASE)


def attempt_number(value):
    value = value.casefold()
    return int(value) if value.isascii() and value.isdigit() else ATTEMPT_WORDS[value]


def local_attempt_bound(sentence):
    match = LOCAL_ATTEMPTS.fullmatch(sentence)
    if not match or match["verb"].casefold() in {"retry", "repeat", "redo", "rerun"}:
        return None
    if adverb := match["adverb"]:
        return 1 if adverb.casefold() == "once" else 2
    return attempt_number(match["count"])


def local_retry_policy(sentence):
    if match := FIXED_RETRY.fullmatch(sentence):
        return attempt_number(match["count"]), attempt_number(match["delay"])
    if (maximum := local_attempt_bound(sentence)) is not None:
        return maximum, None
    return None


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


@dataclass(frozen=True)
class SourceLiteral:
    """A value decoded locally from a complete instruction. No model JSON can construct this type."""
    value: str


class StagedDialogue(OperationDialogue):
    def __init__(self, payload):
        super().__init__(payload)
        self.localized_terms = {}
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

    def argument_value(self, choice, key, ref):
        if isinstance(ref, SourceLiteral):
            return self.validate_value(choice, key, literal_value(ref.value))
        if isinstance(ref, dict) and ref.keys() == {"sourceTerm"}:
            entry = self.capabilities[choice.selector["capability"]]
            if key not in entry.get("localizableParams", ()) or choice.selector.get("uses"):
                raise ValueError("A normalized semantic term cannot identify an external operand.")
            source = self.arguments.resolve({"quote": ref["sourceTerm"]})
            if source not in self.localized_terms:
                raise ValueError("The semantic term has no independent source interpretation.")
            return self.validate_value(choice, key, self.localized_terms[source])
        return super().argument_value(choice, key, ref)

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

    @property
    def optional_only(self):
        return bool(self.choice.fields) and not self.choice.required


@dataclass(frozen=True)
class JoinBinding:
    symbol: str
    kind: str
    guaranteed: bool


def reserve_name(used, name):
    """Reserve the compiler's result spelling as well as the external ID."""
    candidate = name
    suffix = 0
    while candidate.replace("-", "_") in used:
        suffix += 1
        candidate = f"{name}-{suffix}"
    used.add(candidate.replace("-", "_"))
    return candidate


class OperationFields:
    def __init__(self, dialogue, outline, *, bound=False, inputs=None):
        if (not isinstance(outline, dict) or set(outline) != {"manual", "body"}
                or type(outline["manual"]) is not bool):
            raise ValueError("Expected a workflow outline and manual trigger decision.")
        self.dialogue = dialogue
        self.bound = bound
        self.manual = outline["manual"]
        self.inputs = inputs
        self.predicates = set()
        for field in inputs or ():
            name = field["name"]
            if (not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)
                    or field != {"name": name, "type": "boolean", "required": True} or field["required"] is not True
                    or name in self.predicates or name in ("true", "false", "null", "not")):
                raise ValueError("Invalid or duplicate Boolean input.")
            self.predicates.add(name)
        self.slots = {}
        self.joins = {}
        self.controls = 0
        self.control_names = set(self.predicates)
        self.body = self._walk(outline["body"], {}, None)

    def _check_budget(self, additional):
        # A join adds two value statements and one merge, never operation slots.
        if len(self.slots) + self.controls + 3 * len(self.joins) + additional > MAX_STATEMENTS:
            raise ValueError("Workflow outline exceeds the Intent statement limit.")

    def _branch_joins(self, control, pairs, available):
        """Only direct arm-local producers may escape, and only through their declared pair."""
        if self.inputs is None or not self.bound:
            raise ValueError("Joins require a fully declared operation inventory.")
        self._check_budget(3 * len(pairs))
        arms = ("then", "otherwise")
        producers = {arm: {node["id"] for node in control[arm] if node["kind"] == "operation"} for arm in arms}
        merges = []
        for pair in pairs:
            if not isinstance(pair, JoinedOutput) or pair in self.joins:
                raise ValueError("Expected one declaration per joined output.")
            index = len(self.joins) + 1
            sources = []
            kind = None
            guaranteed = True
            for arm, (step, output) in zip(arms, (pair.then, pair.otherwise), strict=True):
                key = f"s{step}"
                if key not in producers[arm]:
                    raise ValueError("A joined output must come directly from its declared branch arm.")
                selector = self.slots[key].choice.selector
                action = self.dialogue.actions.get(selector.get("uses"), {})
                produced = action.get("outputs", {}).get(output)
                if (not isinstance(produced, str) or produced not in CONCRETE_OUTPUTS
                        or output in action.get("sensitiveOutputs", ()) or kind is not None and kind != produced):
                    raise ValueError("Both join sources must declare the same public concrete output type.")
                kind = produced
                required = action.get("requiredOutputs", [])
                guaranteed &= isinstance(required, list) and output in required
                alias = reserve_name(self.control_names, f"alias-{index}-{arm}")
                # Resolve the projection after allocation of collision-free operation IDs.
                control[arm].append(dict(kind="value", id=alias, value=(key, output)))
                sources.append("ref:" + alias.replace("-", "_"))
            merge = reserve_name(self.control_names, f"merge-{index}")
            merges.append(dict(kind="merge", id=merge, sources=sources))
            symbol = merge.replace("-", "_")
            self.joins[pair] = JoinBinding(symbol, kind, guaranteed)
            available[symbol] = kind
        return merges

    def _walk(self, group, available, previous, *, retrying=False, depth=0):
        if depth > MAX_DEPTH:
            raise ValueError("Workflow outline exceeds the Intent nesting limit.")
        if not isinstance(group, list) or not group:
            raise ValueError("Expected a nonempty operation group.")
        available = dict(available)
        body = []
        for item in group:
            self._check_budget(1)
            if not isinstance(item, dict):
                raise ValueError("Expected a statement in the outline.")
            if set(item) in ({"do", "for"}, {"do", "for", "at"}) or self.bound and set(item) == {"do"}:
                choice = self.dialogue.choices.get(item["do"])
                if choice is None:
                    raise ValueError("Unknown operation in the outline.")
                evidence = self.dialogue.arguments.resolve({"quote": item["for"]}) if "for" in item else ""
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
            control = {"id": reserve_name(self.control_names, f"region{self.controls}")}
            if self.inputs is not None:
                # Only a declared data reference may cross a control boundary.
                previous = None
            if set(item) == {"attempt", "onFailure", "disposition"} and item["disposition"] in ("propagate", "recover"):
                control.update(kind="attempt", disposition=item["disposition"],
                               body=self._walk(item["attempt"], available, previous, depth=depth + 1),
                               onFailure=self._walk(item["onFailure"], available, previous, depth=depth + 1))
            elif set(item) in ({"if", "then", "otherwise"}, {"if", "then", "otherwise", "joins"}):
                ref = item["if"]
                if self.inputs is not None:
                    if not isinstance(ref, str) or ref not in self.predicates:
                        raise ValueError("The condition requires a declared Boolean input.")
                else:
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
            if "joins" in item:
                body.extend(self._branch_joins(control, item["joins"], available))
            # Results local to an attempt arm or an individual retry iteration
            # are not guaranteed to be available outside that region.
        return body

    @staticmethod
    def sources(slot, field):
        kind = slot.choice.fields[field]
        return [name for name, produced in slot.sources.items() if kind in (produced, "any")]

    def schema(self, key):
        slot = self.slots[key]
        missing = record({"missing": {"const": True}})
        original = self.dialogue.inputs
        arguments = GroundedArguments({**original, "request": {**original["request"], "userText": slot.evidence}})
        definitions = arguments.definitions(missing)
        # A later sentence or a typed context pointer can supply a Boolean.
        definitions["booleanArgument"] = self.dialogue.arguments.boolean_definition(missing)
        if not slot.optional_only:
            # A fixed signature can ask for a missing required field by name.
            properties = {}
            for field, kind in slot.choice.fields.items():
                shape = "booleanArgument" if kind == "boolean" else "argument"
                properties[field] = self.value_schema(shape, self.sources(slot, field), field not in slot.choice.required)
            fields = record(properties, required=slot.choice.required)
        else:
            # An all-optional signature has no required input to guide decoding.
            # Select a value first, then choose one of its compatible roles.
            groups = {}
            for field, kind in slot.choice.fields.items():
                shape = "booleanArgument" if kind == "boolean" else "argument"
                groups.setdefault((shape, tuple(self.sources(slot, field))), []).append(field)
            rows = [record({"value": self.value_schema(shape, outputs), "field": {"enum": names}})
                    for (shape, outputs), names in groups.items()]
            bindings = {"type": "array", "items": rows[0] if len(rows) == 1 else {"oneOf": rows}}
            if len(slot.choice.fields) <= 64:
                bindings["maxItems"] = len(slot.choice.fields)
            fields = record({"bindings": bindings})
        return {"$defs": definitions, **record({key: fields})}

    @staticmethod
    def value_schema(shape, outputs, nullable=False):
        forms = [{"type": "null"}] if nullable else []
        forms.append({"$ref": "#/$defs/" + shape})
        if outputs:
            forms.append(record({"from": {"enum": list(outputs)}}))
        return {"oneOf": forms} if len(forms) > 1 else forms[0]

    def messages(self, key):
        slot = self.slots[key]
        if not slot.optional_only:
            occurrence = f" at source word {slot.anchor!r}" if slot.anchor else ""
            outputs = {ref: [self.slots[ref.partition(".")[0]].choice.selector, kind] for ref, kind in slot.sources.items()}
            row = f"{key}{occurrence} in {slot.evidence!r}: {slot.choice.row()}. Available earlier results: " + json.dumps(outputs)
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
                + "\nFields (? optional):\n" + row)

        instructions = (
            "Extract only the data values the sentence explicitly supplies for the selected operation. "
            "Fill its required fields. For optional bindings first copy the value, then assign its single "
            "most appropriate field. Stop after the last requested value. Grammar, negation and ordering "
            "words are not data. Do not treat the operation name as an input. "
            'Use {"quote":"exact phrase"} or {"context":"/pointer"} for supplied values. '
            'Use {"from":"earlier output"} when the request requires the data returned by that operation. '
            'Use {"missing":true} for a necessary unknown. Omit unused optional fields.')
        messages = self.dialogue.conversation(instructions)
        focus = {"slot": key, "operation": slot.choice.selector, "required": slot.choice.required,
                 "fields": list(slot.choice.fields), "sentence": slot.evidence, "occurrence": slot.anchor,
                 "previousOutputs": {ref: {"operation": self.slots[ref.partition(".")[0]].choice.selector, "type": kind}
                                     for ref, kind in slot.sources.items()}}
        if self.controls:
            focus["workflow"] = self.body
        messages[-1]["content"] += "\nOperation to bind:\n" + json.dumps(focus, ensure_ascii=False)
        return messages

    def reply(self, fields, *, system_config=None):
        if outcome := terminal(fields, self.dialogue.arguments.texts):
            return outcome
        if not isinstance(fields, dict) or fields.keys() != self.slots.keys():
            raise ValueError("Expected the arguments of every outlined operation.")
        systems, materialized = [], {}
        # Slots stay stable across binding decisions. Flow replaces '-' with '_' in result symbols.
        used = set(self.control_names)
        ids = {key: reserve_name(used, key if self.inputs is None else f"step-{n}")
               for n, key in enumerate(self.slots, 1)}
        consumed = set()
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
                if isinstance(value, JoinedOutput):
                    binding = self.joins.get(value)
                    if binding is None or binding.symbol not in slot.sources:
                        raise ValueError("A joined argument must follow its branch in the same scope or a descendant.")
                    action = self.dialogue.actions.get(choice.selector.get("uses"), {})
                    if (field in ("system", "executionEnvironment", "workloadEnvironment")
                            or field in action.get("sensitiveInputs", ())
                            or action.get("inputs", {}).get(field) not in (binding.kind, "any")):
                        raise ValueError("A joined argument requires a declared compatible public input.")
                    if field in choice.required and not binding.guaranteed:
                        raise ValueError("A required joined argument needs required outputs from both arms.")
                    params[field] = "ref:" + binding.symbol
                    consumed.add(value)
                elif isinstance(value, dict) and set(value) == {"from"}:
                    ref = value["from"]
                    if ref not in self.sources(slot, field) or ref.partition(".")[0] not in ids:
                        eligible = self.sources(slot, field)
                        raise ValueError(f"No compatible earlier result {ref!r} for {key}.{field}. "
                                         f"Visible compatible results: {', '.join(eligible) or 'none'}. "
                                         "Portable results are whole values without a field suffix.")
                    producer = ref.partition(".")[0]
                    if producer not in prerequisites:
                        prerequisites.append(producer)
                    params[field] = "ref:" + ids[producer].replace("-", "_") + ref[len(producer):]
                elif isinstance(value, dict) and set(value) == {"missing"} and value["missing"] is True:
                    operation = choice.selector.get("uses", choice.selector["capability"])
                    return OperationDialogue.clarification([f"What value should {operation} use for '{field}'?"])
                else:
                    params[field] = self.dialogue.argument_value(choice, field, value)
            node = {"kind": "operation", "id": ids[key], "capability": choice.selector["capability"], "params": params}
            if prerequisites or self.inputs is not None:
                node["requires"] = [ids[source] for source in prerequisites]
            if "uses" in choice.selector:
                node["uses"] = choice.selector["uses"]
                params["system"] = reserve_name(used, "system_" + key)
                system = {"name": params["system"], "type": choice.selector["systemType"]}
                if system_config and key in system_config:
                    system["config"] = system_config[key]
                systems.append(system)
            materialized[key] = node
        if consumed != self.joins.keys():
            raise ValueError("The reviewed layout contains an unrequested join.")

        def populate(group):
            result = []
            for node in group:
                if node["kind"] == "operation":
                    result.append(materialized[node["id"]])
                elif node["kind"] == "value":
                    producer, output = node["value"]
                    result.append(dict(node, value="ref:" + ids[producer].replace("-", "_") + "." + output))
                else:
                    result.append({k: populate(v) if k in ("body", "onFailure", "then", "otherwise") else v for k, v in node.items()})
            return result

        # Built-in targets bind explicit manual triggers to the main workflow.
        workflow = "main" if self.manual else "goal"
        intent = {"intentVersion": "3.1", "kind": "FlowIntentDocument", "name": "goal",
                  "workflows": [{"name": workflow, "kind": "CUSTOM", "body": populate(self.body)}]}
        if systems:
            intent["systems"] = systems
        if self.inputs is not None:
            intent["inputs"] = self.inputs
        if self.manual:
            intent["triggers"] = [{"id": "start", "type": "MANUAL", "workflows": [workflow]}]
        return {"normalizedIntent": intent}


class SlotArguments:
    """Keep each model decision focused on a single operation and its real producers."""

    def __init__(self, plan):
        self.plan = plan
        self.keys = iter(plan.slots)
        self.key = next(self.keys)
        self.fields = {}
        inputs = plan.dialogue.inputs
        gates = [key for key, slot in plan.slots.items()
                 if plan.dialogue.capabilities[slot.choice.selector["capability"]].get("loweringStrategy") == "approval-gate"]
        self.display_gate = None
        self.check_message_required = False
        if len(gates) == 1:
            key, = gates
            gate = plan.slots[key]
            if (gate.optional_only and gate.choice.fields.keys() == {"message"} and "uses" not in gate.choice.selector
                    and not gate.sources and not inputs["request"]["context"] and not inputs["userAnswers"]
                    and not inputs.get("previousResponse") and not inputs.get("compilerFeedback")):
                self.display_gate = key

    def schema(self):
        if self.key == self.display_gate:
            if self.check_message_required:
                return record({"requiresCustomMessage": {"type": "boolean"}})
            return record({"message": {"oneOf": [{"type": "null"}, TEXT]}})
        return self.plan.schema(self.key)

    def messages(self):
        if self.key == self.display_gate:
            instructions = ("Does the request explicitly require custom wording for the approval prompt? Asking "
                            "for approval alone does not require a custom message." if self.check_message_required else
                            "Copy the exact wording explicitly supplied for the approval prompt. Return null when "
                            "the request only asks for approval and supplies no display text. Never create or summarize a message.")
            return self.plan.dialogue.conversation(instructions)
        return self.plan.messages(self.key)

    def gate_message(self, value):
        if self.check_message_required:
            if (not isinstance(value, dict) or set(value) != {"requiresCustomMessage"}
                    or type(value["requiresCustomMessage"]) is not bool):
                raise ValueError("Expected a decision about custom approval wording.")
            if value["requiresCustomMessage"]:
                return OperationDialogue.clarification(["What exact message should the approval prompt display?"])
            return self.store({})
        if not isinstance(value, dict) or set(value) != {"message"}:
            raise ValueError("Expected the requested approval wording.")
        text = value["message"]
        request = self.plan.dialogue.inputs["request"]["userText"]
        if text is None or text == request:
            # Repeating the entire request supplies no distinct display text.
            self.check_message_required = True
            return None
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Expected nonempty approval wording.")
        quote = {"quote": text}
        self.plan.dialogue.arguments.resolve(quote)
        return self.store({"message": quote})

    def accept(self, value):
        if self.key == self.display_gate:
            return self.gate_message(value)
        if not isinstance(value, dict) or set(value) != {self.key} or not isinstance(value[self.key], dict):
            raise ValueError("Expected the named arguments of the current operation.")
        args = value[self.key]
        slot = self.plan.slots[self.key]
        choice = slot.choice
        if slot.optional_only:
            if args.keys() != {"bindings"} or not isinstance(args["bindings"], list):
                raise ValueError("Expected a list of optional bindings.")
            bound = {}
            for binding in args["bindings"]:
                if not isinstance(binding, dict) or set(binding) != {"value", "field"}:
                    raise ValueError("Expected an optional value and its field.")
                field = binding["field"]
                if not isinstance(field, str) or field not in choice.fields or field in bound or binding["value"] is None:
                    raise ValueError("Unknown or repeated field, or empty optional value.")
                bound[field] = binding["value"]
            args = bound
        if set(choice.required) - args.keys() or args.keys() - choice.fields.keys():
            raise ValueError("Unexpected or missing catalog parameter.")
        for field, selected in args.items():
            if isinstance(selected, dict) and selected == {"missing": True}:
                operation = choice.selector.get("uses", choice.selector["capability"])
                return OperationDialogue.clarification([f"What value should {operation} use for '{field}'?"])
        return self.store(args)

    def store(self, args):
        self.fields[self.key] = args
        self.key = next(self.keys, None)
        if self.key is None:
            return self.plan.reply(self.fields)
        return None


class InvalidClauseDecision(ValueError):
    def __init__(self, clause, message):
        self.clause = clause
        super().__init__(f"{clause}: {message}")


class ClauseSelection:
    """Give every sentence an answer slot so a short outline cannot silently skip the rest."""

    def __init__(self, outline):
        self.outline = outline
        self.markers = ("@manual", "@retry", "@order")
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

    def row_schema(self, sentence):
        action = {"$ref": "#/$defs/action"}
        anchors = self.anchors(sentence)
        occurrence = record({"at": {"enum": list(anchors)}, "do": action})
        actions = {"type": "array", "items": {"oneOf": [action, occurrence]}}
        # Large bounded repetitions are expensive in the native grammar.
        if len(anchors) <= 64:
            actions["maxItems"] = len(anchors)
        controls = {"type": "array", "items": {"enum": list(self.markers)}, "maxItems": len(self.markers)}
        return record({"actions": actions, "onFailure": actions, "controls": controls})

    def schema(self, clause=None):
        form = self.row_schema(self.clauses[clause]) if clause else record({
            key: self.row_schema(sentence) for key, sentence in self.clauses.items()})
        return {"$defs": {"action": {"enum": list(self.outline.choices)}}, "oneOf": [form, QUESTION, LIMITATION]}

    def messages(self):
        inventory = {name: self.outline.capabilities[choice.selector["capability"]]["description"]
                     for name, choice in self.outline.choices.items()}
        instructions = (
            "Translate each numbered sentence into the requested workflow. actions lists normal work, onFailure "
            "lists only work to run on error. controls lists a manual trigger (@manual), repeat attempts (@retry), "
            "changed execution order (@order) or Boolean decision (@branch) when supported. "
            "An error handler is an action too. Use empty arrays for absent work or policy. Do not add prohibited "
            "operations. Select the best matching catalog action for each verb; a resource name can be unrelated "
            "to the action on it. For multiple actions in a sentence give each a distinct indexed source word "
            "as at and choose its do. For a single action its catalog name suffices. "
            "Use a clarification for missing decisions or a limitation for unsupported work. Catalog: "
            + json.dumps(inventory, ensure_ascii=False))
        messages = self.outline.conversation(instructions)
        messages[1]["content"] += "\nNumbered sentences: " + json.dumps(self.clauses, ensure_ascii=False)
        return messages

    def occurrences(self, clause, row):
        sentence = self.clauses[clause]
        if (not isinstance(row, dict) or set(row) != {"actions", "onFailure", "controls"}
                or not all(isinstance(v, list) for v in row.values())):
            raise InvalidClauseDecision(clause, "Expected ordinary actions, failure actions and controls for every sentence.")
        controls = row["controls"]
        if any(not isinstance(v, str) or v not in self.markers for v in controls) or len(controls) != len(set(controls)):
            raise InvalidClauseDecision(clause, "Unknown or repeated workflow control.")
        total = len(row["actions"]) + len(row["onFailure"])
        anchors = self.anchors(sentence)
        if total > len(anchors):
            raise InvalidClauseDecision(clause, "Too many operations for the source sentence.")
        seen = set()
        for arm in ("actions", "onFailure"):
            for item in row[arm]:
                anchor = None
                if total == 1 and isinstance(item, str):
                    name = item
                elif isinstance(item, dict) and set(item) == {"at", "do"}:
                    name, anchor = item["do"], item["at"]
                    if not isinstance(anchor, str) or anchor not in anchors or anchor in seen:
                        raise InvalidClauseDecision(clause, "Each compound operation needs its own word occurrence in the source sentence.")
                    seen.add(anchor)
                else:
                    raise InvalidClauseDecision(clause, "Each compound operation needs a distinct source anchor.")
                if not isinstance(name, str) or name not in self.outline.choices:
                    raise InvalidClauseDecision(clause, "Unknown operation in the source sentence.")
                step = {"do": name, "for": sentence}
                if anchor is not None:
                    step["at"] = anchor
                yield arm, step

    def next(self, selection):
        plan = self.plan(selection)
        repeated = []
        for clause in self.clauses:
            row = selection[clause]
            for arm in ("actions", "onFailure"):
                if len(row[arm]) > 1:
                    counts = Counter(item["do"] for item in row[arm])
                    repeated.extend((clause, arm, action) for action, count in counts.items() if count > 1)
        return OccurrenceReview(self, selection, repeated) if repeated else plan

    def repair(self, decisions, error):
        # An unanchored action on both paths makes the retry/handler assignment
        # ambiguous across sentences. Keep anchored or more complex drafts on
        # the existing single-sentence correction path.
        candidate = decisions[error.clause]
        if (isinstance(candidate, dict) and candidate.get("actions") and candidate.get("onFailure")
                and all(self.simple_retry_row(row) for row in decisions.values())
                and any("@retry" in row["controls"] for row in decisions.values())):
            return RetryPathReview(self, decisions, error)
        return ClauseCorrection(self, decisions, error)

    def simple_retry_row(self, row):
        if (not isinstance(row, dict) or set(row) != {"actions", "onFailure", "controls"}
                or not all(isinstance(items, list) for items in row.values())):
            return False
        controls = row["controls"]
        if any(m not in ("@retry", "@manual") for m in controls) or len(controls) != len(set(controls)):
            return False
        for arm in ("actions", "onFailure"):
            if len(row[arm]) > 1 or any(not isinstance(op, str) or op not in self.outline.choices for op in row[arm]):
                return False
        return True

    def plan(self, selection, *, reviewed_paths=False):
        if not isinstance(selection, dict) or selection.keys() != self.clauses.keys():
            raise ValueError("Expected an operation selection for every source sentence.")
        operations, handlers, markers, retry_policies = {}, {}, Counter(), {}
        for clause in self.clauses:
            row = selection[clause]
            ordinary = []
            for arm, operation in self.occurrences(clause, row):
                if len(operations) >= MAX_STATEMENTS:
                    raise ValueError("Selected workflow exceeds the Intent statement limit.")
                key = f"s{len(operations) + 1}"
                operations[key] = operation
                if arm == "onFailure":
                    handlers.setdefault(clause, []).append(key)
                else:
                    ordinary.append(key)
            if "@retry" in row["controls"] and len(ordinary) == 1 and not row["onFailure"]:
                if (policy := local_retry_policy(self.clauses[clause])) is not None:
                    retry_policies[ordinary[0]] = (clause, *policy)
            markers.update(row["controls"])
        if handlers:
            markers["@handler"] = len(handlers)
        if not operations:
            raise ValueError("No requested operation was identified across the source sentences.")
        manual = "@manual" in markers
        if {"@handler", "@retry", "@branch", "@order"}.isdisjoint(markers):
            return self.outline.details({"manual": manual, "body": list(operations.values())})
        return OutlineLayout(self.outline, operations, handlers, manual, markers, self.clauses, retry_policies,
                             reviewed_paths=reviewed_paths)


class OccurrenceReview:
    """Count each repeated action independently within its source sentence and execution path."""

    def __init__(self, selection, decisions, repeated):
        self.selection = selection
        self.decisions = dict(decisions)
        self.pending = iter(repeated)
        self.current = next(self.pending)

    def schema(self):
        return record({"occurrences": {"type": "integer", "minimum": 0, "maximum": MAX_STATEMENTS}})

    def messages(self):
        clause, arm, action = self.current
        instructions = ("Count the distinct invocations of the selected operation that the supplied sentence "
                        "instructs the workflow to perform. An operation applied separately to two resources "
                        "counts twice. Reference to an earlier action, an exclusion, a condition, or a general "
                        "description alone contributes zero. Return only the requested count.")
        focus = {"sentence": self.selection.clauses[clause], "operation": action}
        row = self.decisions[clause]
        if any(item["do"] != action for item in row[arm]) or (row["actions"] and row["onFailure"]):
            instructions = ("How many invocations of this operation does the workflow need in the sentence? Count "
                            "prerequisites the workflow must obtain before doing another action, even if phrased as a "
                            "noun. Exclude work explicitly completed already, excluded work and descriptions only. "
                            "Count the requested operation separately from all others.")
            capability = self.selection.outline.choices[action].selector["capability"]
            focus["meaning"] = self.selection.outline.capabilities[capability]["description"]
        if row["actions"] and row["onFailure"]:
            focus["path"] = arm
            instructions += " Count only invocations on the specified path (actions or onFailure)."
        if "@retry" in row["controls"]:
            instructions += " Count operation declarations before retries."
        return self.selection.outline.conversation(instructions, goal=json.dumps(focus, ensure_ascii=False))

    def next(self, value):
        clause, arm, action = self.current
        row = self.decisions[clause]
        if not isinstance(value, dict) or set(value) != {"occurrences"} or type(value["occurrences"]) is not int:
            raise ValueError("Expected a count of explicitly requested operation occurrences.")
        count = value["occurrences"]
        if count == 0 and (arm == "onFailure" or set(row["controls"]) - {"@manual"}):
            raise ValueError(f"{clause}: The occurrence check could not confirm the action owning this control.")
        items = row[arm]
        matches = [item for item in items if item["do"] == action]
        if count == 0:
            self.decisions[clause] = {**row, arm: [item for item in items if item["do"] != action]}
        elif count == 1:
            if len(matches) == len(row["actions"]) + len(row["onFailure"]):
                self.decisions[clause] = {**row, arm: [action]}
            else:
                # A bare name would lose its position among the other operations.
                return RetainedOccurrence(self, [item["at"] for item in matches])
        elif count != len(matches):
            raise ValueError(f"{clause}: The requested {action} count does not identify which occurrences to keep.")
        return self.advance()

    def advance(self):
        self.current = next(self.pending, None)
        return self if self.current else self.selection.plan(self.decisions)


class RetainedOccurrence:
    """Disambiguate the surviving occurrence without moving it across a neighbouring action."""

    def __init__(self, review, anchors):
        self.review = review
        self.anchors = anchors

    def schema(self):
        return record({"at": {"enum": self.anchors}})

    def messages(self):
        clause, arm, action = self.review.current
        focus = {"sentence": self.review.selection.clauses[clause], "path": arm,
                 "operation": action, "candidateWords": self.anchors}
        return self.review.selection.outline.conversation(
            "The sentence requests this operation once on this path. Select the indexed source word "
            "that identifies this invocation or its operand.", goal=json.dumps(focus, ensure_ascii=False))

    def next(self, value):
        if not isinstance(value, dict) or set(value) != {"at"} or value["at"] not in self.anchors:
            raise ValueError("Expected one of the selected source occurrences for this operation.")
        clause, arm, action = self.review.current
        row = self.review.decisions[clause]
        self.review.decisions[clause] = {**row, arm: [item for item in row[arm]
                                                     if item["do"] != action or item["at"] == value["at"]]}
        return self.review.advance()


class RetryPathReview:
    """Resolve path ambiguity against the source before localizing retry and failure regions."""

    def __init__(self, selection, decisions, error):
        self.selection = selection
        self.fallback = ClauseCorrection(selection, decisions, error)
        self.rows = dict(decisions)
        self.pending = iter(k for k in selection.clauses if decisions[k]["actions"] or decisions[k]["onFailure"])
        self.clause = next(self.pending)
        self.requested = {op for row in decisions.values() for op in row["actions"] + row["onFailure"]}
        self.retry_clauses = [k for k, row in decisions.items() if "@retry" in row["controls"]]

    def schema(self):
        fields = {"path": {"enum": ["normal", "failure only", "both paths", "no action"]}}
        controls = self.rows[self.clause]["controls"]
        if len(self.retry_clauses) > 1 and "@retry" in controls:
            fields["retry"] = {"type": "boolean"}
        if "@manual" in controls:
            fields["manualLaunch"] = {"type": "boolean"}
        return record(fields)

    def messages(self):
        row = self.rows[self.clause]
        candidates = list(dict.fromkeys(row["actions"] + row["onFailure"]))
        focus = {"sentence": self.selection.clauses[self.clause], "proposedOperations": candidates}
        return self.selection.outline.conversation(
            "Decide where the proposed work belongs according to this sentence alone. normal runs on the ordinary "
            "path; failure only runs exclusively after an error; both paths requires two explicitly different phases "
            "in this sentence. Return no action for background, exclusions or a retry policy on earlier work. "
            "Retry and manualLaunch must be explicitly requested here.", goal=json.dumps(focus, ensure_ascii=False))

    def next(self, value):
        expected = self.schema()["properties"]
        if (not isinstance(value, dict) or value.keys() != expected.keys()
                or any(type(value[key]) is not bool for key in expected if key != "path")
                or value["path"] not in expected["path"]["enum"]):
            raise ValueError("Expected a source-local execution path and control decisions.")
        row = self.rows[self.clause]
        if value["path"] == "both paths":
            return self.fallback
        if value["path"] == "no action":
            raise ValueError(f"{self.clause}: The source did not confirm the proposed work.")
        arm, other = ("actions", "onFailure") if value["path"] == "normal" else ("onFailure", "actions")
        controls = list(row["controls"])
        if value.get("retry") is False:
            controls.remove("@retry")
        if value.get("manualLaunch") is False:
            controls.remove("@manual")
        if arm == "onFailure" and "@retry" in controls:
            # Moving the owner to the handler would change what is retried.
            return self.fallback
        self.rows[self.clause] = {arm: row[arm] or row[other], other: [], "controls": controls}
        self.clause = next(self.pending, None)
        if self.clause:
            return self
        retained = {op for row in self.rows.values() for op in row["actions"] + row["onFailure"]}
        if (retained != self.requested or not any(row["onFailure"] for row in self.rows.values())
                or not any("@retry" in row["controls"] for row in self.rows.values())):
            raise ValueError("Resolving the execution paths lost a selected operation, retry or failure handler.")
        return self.selection.plan(self.rows, reviewed_paths=True)


class ClauseCorrection:
    """Re-decode one malformed sentence while retaining every other selection."""
    def __init__(self, selection, decisions, error, corrected=frozenset()):
        self.selection = selection
        self.decisions = decisions
        self.clause = error.clause
        self.issue = str(error)
        self.corrected = corrected | {self.clause}

    def schema(self):
        anchors = self.selection.anchors(self.selection.clauses[self.clause])
        action = {"enum": list(self.selection.outline.choices)}
        path = {"enum": ["normal", "failure"]}
        if len(anchors) <= 64:
            occurrence = record({"do": action, "path": path})
            selected = record(dict.fromkeys(anchors, {"$ref": "#/$defs/occurrence"}), required=[])
        else:
            occurrence = record({"at": {"enum": list(anchors)}, "do": action, "path": path})
            selected = {"type": "array", "items": occurrence}
        controls = self.selection.row_schema(self.selection.clauses[self.clause])["properties"]["controls"]
        return {"$defs": {"occurrence": occurrence}, "oneOf": [record({"occurrences": selected, "controls": controls})]}

    def messages(self):
        sentence = self.selection.clauses[self.clause]
        anchors = list(self.selection.anchors(sentence))
        context = {"sentence": sentence, "sourceWords": anchors, "issue": self.issue}
        directions = ("Choose only the indexed source words that introduce actual work in the selected "
                      "sentence. Assign one catalog operation and its normal or failure path to each selected "
                      "word. Do not assign work to the other words. Stopping automatically on error requires "
                      "no separate operation. Preserve the control decisions that this sentence requests. ")
        if len(anchors) > 64:
            directions += "Return occurrences in source order, each with its own at. "
        return self.selection.outline.conversation(
            directions + "Catalog: " + ", ".join(self.selection.outline.choices) + "\n" +
            json.dumps(context, ensure_ascii=False))

    def next(self, answer):
        if not isinstance(answer, dict) or set(answer) != {"occurrences", "controls"}:
            raise ValueError("Expected source-word occurrences and controls for the corrected sentence.")
        anchors = self.selection.anchors(self.selection.clauses[self.clause])
        selected = answer["occurrences"]
        if len(anchors) <= 64:
            if not isinstance(selected, dict) or not selected.keys() <= anchors.keys():
                raise ValueError("A corrected operation must have an original source word.")
            entries = [(at, selected[at]) for at in anchors if at in selected]
        else:
            if not isinstance(selected, list) or any(not isinstance(item, dict) or set(item) != {"at", "do", "path"}
                                                     for item in selected):
                raise ValueError("Expected anchored operation records.")
            indexed = {}
            for item in selected:
                at = item["at"]
                if not isinstance(at, str) or at not in anchors or at in indexed:
                    raise ValueError("A corrected occurrence needs its own original source word.")
                indexed[at] = {"do": item["do"], "path": item["path"]}
            entries = [(at, indexed[at]) for at in anchors if at in indexed]
        row = {"actions": [], "onFailure": [], "controls": answer["controls"]}
        for at, entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"do", "path"} or entry["path"] not in ("normal", "failure"):
                raise ValueError("Each corrected occurrence needs a catalog action and an execution path.")
            arm = "actions" if entry["path"] == "normal" else "onFailure"
            row[arm].append({"at": at, "do": entry["do"]})
        decisions = {**self.decisions, self.clause: row}
        try:
            return self.selection.next(decisions)
        except InvalidClauseDecision as error:
            if error.clause in self.corrected:
                raise
            return ClauseCorrection(self.selection, decisions, error, self.corrected)


class RetryHandlerPolicy:
    """Resolve timing and the final outcome from the handler, consulting the full request when needed."""

    def __init__(self, layout, bounds, *, whole_request=False):
        self.layout = layout
        self.bounds = bounds
        self.whole_request = whole_request
        self.field = "afterHandler" if "handlerTiming" in bounds else "timing"

    def schema(self):
        choices = (["after exhaustion", "after each failed attempt", "retry the handler"] if self.field == "timing"
                   else ["failed", "continue"])
        return record({self.field: {"enum": [*choices, "unspecified"]}})

    def messages(self):
        handler = next(iter(self.layout.handlers.values()))
        sentence = self.layout.operations[handler[0]]["for"]
        instructions = ("When does the requested handler run relative to the attempts? after exhaustion means "
                        "all tries failed. after each failed attempt means one notice on every failed try. "
                        "retry the handler means the handler itself is repeated. Use unspecified if this "
                        "sentence supplies no timing." if self.field == "timing" else
                        "Choose what happens once the error handler finishes. failed preserves the original failure. "
                        "continue consumes it and resumes the workflow. unspecified means the request does not say.")
        if self.whole_request:
            return self.layout.dialogue.conversation(instructions + " The selected handler comes from this sentence: " + sentence)
        return self.layout.dialogue.conversation(instructions, goal=sentence)

    def next(self, value):
        if (not isinstance(value, dict) or set(value) != {self.field}
                or value[self.field] not in self.schema()["properties"][self.field]["enum"]):
            raise ValueError("Expected the requested retry handler policy.")
        decision = value[self.field]
        if decision == "unspecified":
            if not self.whole_request:
                return RetryHandlerPolicy(self.layout, self.bounds, whole_request=True)
            question = ("When should the failure handler run relative to retry attempts?" if self.field == "timing" else
                        "After the failure handler completes, should the workflow remain failed or continue?")
            return OperationDialogue.clarification([question])
        if self.field == "timing":
            if decision != "after exhaustion":
                raise ValueError("Only an exhaustion handler is supported around retry.")
            return RetryHandlerPolicy(self.layout, {**self.bounds, "handlerTiming": decision})
        return self.layout.compose({**self.bounds, **value})


class OutlineLayout:
    """Compose selected occurrences without asking the model to enumerate their arguments again."""

    def __init__(self, dialogue, operations, handlers, manual, markers, clauses, retry_policies, *, reviewed_paths=False):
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

        self.fixed_retry_paths = reviewed_paths and self.retry_with_handler
        self.retry_policies = retry_policies
        self.position = {key: i for i, key in enumerate(operations)}
        self.postfix_handlers = {
            frozenset(group): clause for clause, group in handlers.items()
            if POSTFIX_HANDLER.match(clauses[clause]) and self.ordinary
            and self.position[self.ordinary[0]] < self.position[group[0]]
        }

        # Only a plain follow-up about exhaustion immediately after a clause
        # with one grounded local retry has a deterministic antecedent.
        previous = {clause: prior for prior, clause in zip(clauses, list(clauses)[1:])}
        retry_slots = {clause: slot for slot, (clause, _, _) in retry_policies.items()}
        self.exhaustion_handlers = {
            frozenset(group): (clause, retry_slots[previous[clause]])
            for clause, group in handlers.items()
            if EXHAUSTION_HANDLER.match(clauses[clause]) and previous.get(clause) in retry_slots
        }

    def check_retry_policies(self, retries):
        for slot, (clause, expected, interval) in self.retry_policies.items():
            if not any(protected == [slot] and type(maximum) is int and maximum == expected
                       and (interval is None or type(delay) is int and delay == interval)
                       for protected, maximum, delay in retries):
                detail = f"{expected} total attempts"
                if interval is not None:
                    detail += f" with {interval}s between attempts"
                raise ValueError(f"Retry must protect {slot} with {detail} from source {clause}.")

    def check_handler_scope(self, members, protected):
        members = frozenset(members)
        if evidence := self.exhaustion_handlers.get(members):
            clause, slot = evidence
            if protected != [slot]:
                raise ValueError(f"Failure handler in source {clause} must protect the exhausted retry of {slot}.")
        clause = self.postfix_handlers.get(members)
        if clause is not None:
            start = min(self.position[slot] for slot in members)
            if any(self.position[slot] >= start for slot in protected):
                raise ValueError(f"Failure handler in source {clause} cannot protect a later operation.")

    def schema(self):
        if self.failure_only:
            slot = {"enum": self.ordinary}
            bounds = record({"first": slot, "last": slot, "disposition": {"enum": ["propagate", "recover"]}})
            return {"oneOf": [record(dict.fromkeys(self.handlers, bounds)), QUESTION, LIMITATION]}
        bounds = None
        if self.retry_with_handler:
            fields = {"maxAttempts": {"type": "integer", "minimum": 1, "maximum": 100},
                      "delaySeconds": {"type": "integer", "minimum": 0, "maximum": 3600},
                      "handlerTiming": {"enum": ["after exhaustion", "after each failed attempt", "retry the handler"]}}
            if self.fixed_retry_paths:
                return record({key: {"oneOf": [fields[key], {"type": "null"}]}
                               for key in ("maxAttempts", "delaySeconds")})
            bounds = record({**fields, "afterHandler": {"enum": ["failed", "continue"]}})
        outline = self.dialogue.schema()
        controls = {"attempt": "@handler", "retry": "@retry", "if": "@branch"}
        statements = [{"enum": list(self.operations)}]
        for form in outline["$defs"]["statement"]["oneOf"][1:]:
            if any(marker in self.markers and field in form["properties"] for field, marker in controls.items()):
                statements.append(form)
        outline["$defs"]["statement"]["oneOf"] = statements
        outline["oneOf"][0] = record({"body": block()})
        if bounds is not None:
            outline["oneOf"].insert(0, bounds)
        return outline

    def messages(self):
        if self.fixed_retry_paths:
            return self.dialogue.conversation(
                "Extract the retry policy from the original request. Give the total number of attempts and the "
                "delay in seconds. Use zero for no delay. Use null for a required number that was not supplied.")
        instructions = (
            "The operations have been selected from the request. Each s-number is one occurrence. "
            "Use the original request to decide the control flow. "
            + ("There is one ordinary operation. Give its total attempts and delay in seconds. Decide whether "
               "the handler runs after exhaustion, after each failed attempt, or is itself the retried action. "
               "Choose failed to remain failed after the handler or continue to resume. Use body for other layouts. "
               if self.retry_with_handler else
               "For each failure handler select the FIRST and LAST ordinary operations it protects. These are "
               "inclusive. Use propagate to stop with the original failure or recover to continue. "
               "Handler operations: " + json.dumps(self.handlers) if self.failure_only else
               "Place every operation number exactly once inside body, using an attempt with onFailure "
               "and disposition (recover or propagate), bounded retry, or a required Boolean if/then/otherwise "
               "when requested. Preserve the intended order. The body is an array of operation numbers or regions. ")
            + " Ask if a required decision is missing.\nSelected operations:\n"
            + json.dumps(self.operations, ensure_ascii=False))
        if self.retry_policies:
            instructions += "\nClause-local retry policies: " + json.dumps({
                slot: {"maxAttempts": maximum, **({"delaySeconds": delay} if delay is not None else {})}
                for slot, (_, maximum, delay) in self.retry_policies.items()})
        if self.exhaustion_handlers:
            instructions += "\nExhaustion handlers belong to these retried operations: " + json.dumps({
                clause: slot for clause, slot in self.exhaustion_handlers.values()})
        return self.dialogue.conversation(instructions)

    def next(self, layout):
        if self.fixed_retry_paths:
            if not isinstance(layout, dict) or set(layout) != {"maxAttempts", "delaySeconds"}:
                raise ValueError("Expected retry bounds.")
            if layout["maxAttempts"] is None:
                return OperationDialogue.clarification(["How many total attempts should the workflow allow?"])
            if layout["delaySeconds"] is None:
                return OperationDialogue.clarification(["How many seconds should elapse between attempts?"])
            return RetryHandlerPolicy(self, layout)
        return self.compose(layout)

    def compose(self, layout):
        retries = []
        if self.fixed_retry_paths or (self.retry_with_handler and not (isinstance(layout, dict) and "body" in layout)):
            if (not isinstance(layout, dict) or set(layout) != {"maxAttempts", "delaySeconds", "handlerTiming", "afterHandler"}
                    or layout["afterHandler"] not in ("failed", "continue")):
                raise ValueError("Expected retry bounds, handler timing and the workflow outcome.")
            if layout["handlerTiming"] != "after exhaustion":
                raise ValueError("Only an exhaustion handler is supported around retry.")
            handler = next(iter(self.handlers.values()))
            self.check_handler_scope(handler, self.ordinary)
            retries.append((self.ordinary, layout["maxAttempts"], layout["delaySeconds"]))
            body = [{"attempt": [{"retry": [self.operations[self.ordinary[0]]],
                                  "maxAttempts": layout["maxAttempts"], "delaySeconds": layout["delaySeconds"]}],
                     "onFailure": [self.operations[key] for key in handler],
                     "disposition": "propagate" if layout["afterHandler"] == "failed" else "recover"}]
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
                self.check_handler_scope(handler_ids, protected)
                covered.update(protected)
                by_start[protected[0]] = {"attempt": [self.operations[k] for k in protected],
                                          "onFailure": [self.operations[k] for k in handler_ids],
                                          "disposition": region["disposition"]}
            body = [by_start.get(k, self.operations[k]) for k in self.ordinary if k in by_start or k not in covered]
        else:
            used, predicates, controls = [], [], Counter()
            handlers = {key for group in self.handlers.values() for key in group}

            handler_groups, protected_groups = [], []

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
                        arm_slots = {}
                        members_of_handler = None
                        for arm in ("attempt", "retry", "onFailure", "then", "otherwise"):
                            if arm in node:
                                members = handler_members
                                if arm == "onFailure":
                                    members = set()
                                    handler_groups.append(members)
                                    members_of_handler = members
                                offset = len(used)
                                expanded[arm] = expand(node[arm], members, depth + 1)
                                if arm in ("attempt", "retry"):
                                    arm_slots[arm] = [slot for slot in used[offset:] if slot not in handlers]
                        if "retry" in expanded:
                            controls["@retry"] += 1
                            retries.append((arm_slots["retry"], node.get("maxAttempts"), node.get("delaySeconds")))
                        if "onFailure" in expanded:
                            controls["@handler"] += 1
                            protected_groups.append((members_of_handler, arm_slots.get("attempt", [])))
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
            for members, protected in protected_groups:
                self.check_handler_scope(members, protected)
            ordinal = {key: f"s{i}" for i, key in enumerate(used, 1)}
            for predicate in predicates:
                ref = predicate["if"]
                source, separator, field = ref.partition(".") if isinstance(ref, str) else ("", "", "")
                if not separator or source not in ordinal:
                    raise ValueError("The condition does not name a selected producer field.")
                predicate["if"] = ordinal[source] + "." + field
        self.check_retry_policies(retries)
        return self.dialogue.details({"manual": self.manual, "body": body})
