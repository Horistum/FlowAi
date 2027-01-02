# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Author operation graphs using compiler declarations and user-supplied literals."""
from dataclasses import dataclass
from decimal import Decimal
import json
import math
import re


CONCRETE_OUTPUTS = frozenset(("text", "number", "boolean", "list", "map", "duration", "artifact", "json", "yaml"))


def public_outputs(action, *, required=False):
    """Public projected fields only. An absent guarantee never proves a required input."""
    outputs = action.get("outputs", {})
    sensitive = action.get("sensitiveOutputs", [])
    guaranteed = action.get("requiredOutputs")
    if not isinstance(outputs, dict) or not isinstance(sensitive, list) or required and not isinstance(guaranteed, list):
        return {}
    return {name: kind for name, kind in outputs.items()
            if isinstance(name, str) and name and name not in sensitive and isinstance(kind, str)
            and kind in CONCRETE_OUTPUTS and (not required or name in guaranteed)}


def reference_input(action, field):
    """Only explicit public input fields receive a projected operation output."""
    if field in ("system", "executionEnvironment", "workloadEnvironment") or field in action.get("sensitiveInputs", ()):
        return None
    return action.get("inputs", {}).get(field)


def validate_direct_output(producer, consumer, field, output, *, required):
    """Named source and operator declarations share the same installed transfer contract."""
    kind = public_outputs(producer, required=required).get(output)
    if kind is None or reference_input(consumer, field) not in (kind, "any"):
        raise ValueError("A direct input needs a compatible public output, guaranteed for a required field.")
    for requirement in consumer.get("resourceEffects", ()):
        role = requirement["resourceBinding"]
        if role["parameter"] != field:
            continue
        if "output" in role:
            raise ValueError("An allocation request must supply a literal scope and type.")
        for effect in producer.get("resourceEffects", ()):
            source = effect["resourceBinding"]
            if source.get("output", source.get("preservesAs")) == output and effect["resource"] != requirement["resource"]:
                raise ValueError("The address output has a different resource type.")


def record(fields, required=None):
    return {"type": "object", "properties": fields, "additionalProperties": False,
            "required": list(fields) if required is None else required}


def literal_value(value):
    """Keep literals free of both whole-value references and interpolated bindings."""
    if isinstance(value, str):
        if (value.startswith(("ref:", "expr:", "secret:")) or "${" in value
                or re.fullmatch(r"\$[A-Za-z_][\w.-]*", value, re.ASCII)):
            raise ValueError("The full profile is required for an Intent expression or reference.")
    elif isinstance(value, (dict, list)):
        for part in value.values() if isinstance(value, dict) else value:
            literal_value(part)
    return value


_CLOSER = {'"': '"', "'": "'", "`": "`", "«": "»", "‹": "›", "„": "“", "“": "”",
           "‚": "‘", "‘": "’", "「": "」", "『": "』"}


def quoted_spans(text):
    """Scan once. An unfinished quote can hide controls but cannot supply a literal."""
    i = 0
    while i < len(text):
        closing = _CLOSER.get(text[i])
        # Paired quotation marks can touch surrounding words. Reserve the
        # word boundary check for symmetric marks such as apostrophes.
        paired = closing != text[i]
        if closing is None or not paired and i and (text[i - 1].isalnum() or text[i - 1] == "_"):
            i += 1
            continue
        start = i
        i += 1
        while i < len(text):
            char = text[i]
            i += 1
            if char == "\\" and i < len(text):
                i += 1
            elif char == closing and (paired and char != "’" or i == len(text)
                                      or not (text[i].isalnum() or text[i] == "_")):
                yield start, i, True
                break
        else:
            yield start, i, False


def quoted_ranges(text):
    """Only complete nonempty source literals can be bound to an argument."""
    return {(a + 1, b - 1) for a, b, closed in quoted_spans(text)
            if closed and b > a + 2 and "\n" not in text[a:b]}


class GroundedArguments:
    """Only the original request, its context and submitted answers can supply a value."""

    def __init__(self, inputs):
        self.texts = [inputs["request"]["userText"], *(a["answer"] for a in inputs["userAnswers"])]
        self.context = {}
        self._index(inputs["request"]["context"], "")
        self.atoms = set()
        self.templates = set()
        self.quoted = set()
        self.spans = []
        self.quoted_ranges = []
        for text in self.texts:
            starts, ends = set(), set()
            for match in re.finditer(r"\S+", text):
                word = match.group()
                if "{" in word:
                    # Preserve URI query strings, separators and trailing template braces.
                    self.templates.add(word.strip("()[]<>\"'`«»„“”‘’.,;!"))
                    self.templates.add(word)
                bare = word.lstrip("([{\"'`«‹„“‘‚「『").rstrip(".,:;!?)]}\"'`»›“”‘’」』")
                if bare:
                    start = match.start() + word.index(bare)
                    starts.update((match.start(), start))
                    ends.update((match.end(), start + len(bare)))
                    self.atoms.add(bare)
            self.spans.append((text, starts, ends))
            ranges = quoted_ranges(text)
            self.quoted_ranges.append(ranges)
            for left, right in ranges:
                phrase = text[left:right]
                self.atoms.add(phrase)
                self.quoted.add(phrase)
                if "{" in phrase:
                    self.templates.add(phrase)
        self.atoms.discard("")

    def _index(self, value, path):
        if path:
            self.context[path] = value
        if isinstance(value, str):
            self.texts.append(value)
        elif isinstance(value, (dict, list)):
            items = value.items() if isinstance(value, dict) else enumerate(value)
            for key, item in items:
                segment = str(key).replace("~", "~0").replace("/", "~1")
                self._index(item, path + "/" + segment)

    def schema(self, missing=None):
        text = {"type": "string", "minLength": 1}
        # Exact phrases can always be copied, including when a long source makes
        # an enumeration too expensive for the native decoder.
        forms = []
        if self.atoms and sum(len(s) + 1 for s in self.atoms) <= 12000:
            forms.append({"enum": sorted(self.atoms)})
        forms.extend([record({"quote": text}), missing if missing is not None else record({"ask": text})])
        if self.context:
            forms.append(record({"context": text}))
        return {"oneOf": forms}

    def definitions(self, missing=None):
        # Constrain the decoder before asking the model for a value. A word
        # such as "local" can be a text argument but cannot be a Boolean.
        missing = missing or record({"ask": {"type": "string", "minLength": 1}})
        return {"argument": self.schema(missing), "booleanArgument": self.boolean_definition(missing)}

    def boolean_definition(self, missing):
        forms = []
        values = sorted(self.atoms & {"true", "false"})
        if values:
            forms.extend([{"enum": values}, record({"quote": {"enum": values}})])
        pointers = sorted(key for key, value in self.context.items()
                          if type(value) is bool or isinstance(value, str) and value in ("true", "false"))
        if pointers:
            forms.append(record({"context": {"enum": pointers}}))
        forms.append(missing)
        return {"oneOf": forms}

    def formatted(self, template, bindings):
        """Substitute only named slots of a literal template present in the original inputs."""
        if not isinstance(template, str) or not 1 <= len(template) <= 4096:
            raise ValueError("Invalid source template.")
        if template not in self.templates and template not in self.context.values():
            raise ValueError("The complete template must occur in the supplied text.")
        pattern = r"\{([A-Za-z][A-Za-z0-9_]*)\}"
        slots = set(re.findall(pattern, template))
        remainder = re.sub(pattern, "", template)
        if not slots or slots != bindings.keys() or "{" in remainder or "}" in remainder:
            raise ValueError("Bind every template slot exactly once using simple names.")
        values = {name: self.resolve(value) for name, value in bindings.items()}
        if len(remainder) + sum(len(values[name]) for name in re.findall(pattern, template)) > 8192:
            raise ValueError("Expanded source template exceeds the text limit.")
        return literal_value(re.sub(pattern, lambda match: values[match[1]], template))

    def interpolated(self, parts, cells):
        """Match literal separators against a complete, explicitly supplied template."""
        if (not isinstance(parts, list) or not isinstance(cells, list) or not 1 <= len(cells) <= 8
                or len(parts) != len(cells) + 1 or not all(isinstance(part, str) for part in parts)
                or not all(isinstance(cell, str) for cell in cells)):
            raise ValueError("Invalid source interpolation.")
        values = [self.resolve({"quote": cell}) for cell in cells]
        slot = re.compile(r"\{([A-Za-z][A-Za-z0-9_]*)\}")
        templates = self.templates | {v for v in self.context.values() if isinstance(v, str) and "{" in v}
        matches = set()
        for template in templates:
            segments = slot.split(template)
            if segments[::2] != parts:
                continue
            names = segments[1::2]
            bindings = dict(zip(names, values))
            if all(bindings[name] == value for name, value in zip(names, values)):
                matches.add(self.formatted(template, {name: {"quote": value} for name, value in bindings.items()}))
        if len(matches) != 1:
            raise ValueError("Interpolation requires the literal separators of a complete supplied template.")
        return matches.pop()

    def contains_phrase(self, quote):
        """Match complete source spans, including phrases crossing word boundaries."""
        return isinstance(quote, str) and bool(quote.strip()) and (
            quote in self.atoms or any(i + len(quote) in ends and text.startswith(quote, i)
                                       for text, starts, ends in self.spans for i in starts))

    def independent_literal(self, value):
        """A quoted span supplies one whole operand. Its words need their own occurrence."""
        if not self.contains_phrase(value):
            return False
        if not self.quoted:
            return True
        for (text, starts, ends), ranges in zip(self.spans, self.quoted_ranges, strict=True):
            for start in starts | {left for left, _ in ranges}:
                end = start + len(value)
                if (end not in ends and (start, end) not in ranges) or not text.startswith(value, start):
                    continue
                if all(end <= left or start >= right or (start, end) in ranges and start <= left and right <= end
                       for left, right in ranges):
                    return True
        return False

    def resolve(self, ref):
        if isinstance(ref, dict) and ref.keys() == {"parts", "cells"}:
            return self.interpolated(ref["parts"], ref["cells"])
        if isinstance(ref, dict) and set(ref) == {"template", "bindings"}:
            values = ref["bindings"]
            if not isinstance(values, dict) or not all(isinstance(v, dict) and v.keys() == {"quote"}
                                                      and isinstance(v["quote"], str) for v in values.values()):
                raise ValueError("Template substitutions require supplied text literals.")
            return self.formatted(ref["template"], values)
        if isinstance(ref, dict) and set(ref) == {"words"}:
            words = ref["words"]
            if not isinstance(words, list) or not 2 <= len(words) <= 16 or not all(
                    isinstance(word, dict) and word.keys() == {"quote"} for word in words):
                raise ValueError("Expected two to sixteen supplied text spans.")
            return literal_value(" ".join(self.resolve(word) for word in words))
        if isinstance(ref, str) and ref in self.atoms:
            return literal_value(ref)
        if isinstance(ref, dict) and set(ref) == {"quote"}:
            quote = ref["quote"]
            if self.contains_phrase(quote):
                return literal_value(quote)
        if isinstance(ref, dict) and set(ref) == {"context"} and isinstance(ref["context"], str):
            if ref["context"] in self.context:
                return literal_value(self.context[ref["context"]])
        raise ValueError("The generated argument does not reference a supplied literal.")


def clause_literal_schema(arguments):
    """Use exact source spans for a small clause, retaining open extraction for long or compound inputs."""
    spans = set(arguments.atoms)
    size = sum(len(span) for span in spans)
    for sentence, starts, ends in arguments.spans:
        if len(starts) * len(ends) > 512 or size > 8192:
            return {"type": "string", "minLength": 1}
        for start in starts:
            for end in ends:
                if end <= start:
                    continue
                span = sentence[start:end]
                if span not in spans:
                    spans.add(span)
                    size += len(span)
                    if size > 8192:
                        return {"type": "string", "minLength": 1}
    return {"enum": sorted(spans)} if spans else {"type": "string", "minLength": 1}


@dataclass
class StepChoice:
    selector: dict
    required: list
    fields: dict
    guide: str

    def schema(self):
        props = {k: {"const": v} for k, v in self.selector.items()}
        if "uses" in props:
            props["after"] = {"type": "array", "items": {"type": "integer", "minimum": 1}}
        params = record({name: {"$ref": "#/$defs/booleanArgument" if kind == "boolean" else "#/$defs/argument"}
                         for name, kind in self.fields.items()}, self.required)
        return record({**props, "params": params})

    def row(self):
        params = [f"{k}{'' if k in self.required else '?'}:{t}" for k, t in self.fields.items()]
        return " | ".join([*self.selector.values(), ", ".join(params), self.guide])


def matches_binding(entry, binding):
    """A module meaning travels with one exact action and has no unbound interpretation."""
    name = entry["capability"]
    if ":" not in name:
        return True
    return (binding["uses"].partition(".")[0] == name.partition(":")[0]
            and binding["capabilities"] == [name] and binding.get("operations") == [entry])


def bound_choices(catalog, bindings):
    for binding in bindings:
        for name in binding["capabilities"]:
            if name not in catalog:
                continue
            entry = catalog[name]
            if not matches_binding(entry, binding):
                continue
            fields = dict(binding["inputs"])
            if binding["additionalParams"]:
                for key in entry["requiredParams"] + entry["optionalParams"]:
                    fields.setdefault(key, "any")
            for key in binding["sensitiveInputs"] + entry["bindingOnlyParams"]:
                fields.pop(key, None)
            required = sorted(set(binding["requiredInputs"]) | (set(entry["requiredParams"]) - {"system"}))
            if not set(required) <= fields.keys():
                continue
            details = [entry["description"]]
            for effect in binding.get("resourceEffects", []):
                role = effect["resourceBinding"]
                scope = role.get("scopeParameter")
                if "output" in role:
                    address = role["parameter"] + " {scope, type} returns " + role["output"] + " {scope, type, key}"
                elif "preservesAs" in role:
                    address = role["parameter"] + " {scope, type, key} preserves identity in " + role["preservesAs"]
                elif scope is None:
                    address = role["parameter"] + " {scope, type, key}"
                else:
                    address = f"{role['parameter']} in {scope}"
                details.append(f"{effect['operation']} {effect['resource']} via {address}")
            for relation in ("requires", "provides"):
                channels = binding["continuity"][relation]
                if channels:
                    labels = [f"{c['kind'].lower()}:{c['name']}" for c in channels]
                    details.append(relation + " " + ", ".join(labels))
            for system, required_config in binding["requiredSystemConfig"].items():
                if not required_config:
                    yield StepChoice({"capability": name, "uses": binding["uses"], "systemType": system},
                                     required, fields, " | ".join(details))


def typed_literal(value, field_type):
    # The wire reader distinguishes strings from numbers and booleans. Only
    # parse a scalar already copied from the request for a field of that type.
    if field_type == "boolean":
        if type(value) is bool:
            return value
        if isinstance(value, str) and value in ("true", "false"):
            return value == "true"
        raise ValueError("Expected a supplied boolean")
    if field_type == "number":
        if isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", value):
            value = json.loads(value)
        if type(value) is int or type(value) is float and math.isfinite(value):
            return value
        raise ValueError("Expected a supplied number")
    return value


def literal_kind(value):
    return {str: "text", bool: "boolean", int: "number", float: "number", list: "list",
            dict: "map", type(None): "null"}[type(value)]


def check_numeric_representation(value):
    # Intent 2.0 stores numbers as doubles and renders integral values as longs.
    if type(value) is int:
        if not -(2**63) <= value < 2**63 or int(float(value)) != value:
            raise ValueError("Integer cannot be represented exactly in Intent 2.0")
    elif type(value) is float:
        if not math.isfinite(value) or value.is_integer() and not -(2**63) <= value < 2**63:
            raise ValueError("Number cannot be represented in Intent 2.0")
    elif isinstance(value, (dict, list)):
        for child in value.values() if isinstance(value, dict) else value:
            check_numeric_representation(child)


def link_prerequisite(steps, before, after):
    if type(before) is not int or type(after) is not int or not 1 <= before < after <= len(steps):
        raise ValueError("Expected an explicit dependency on a distinct earlier operation.")
    source = steps[before - 1]["id"]
    required = steps[after - 1]["requires"]
    if source in required:
        raise ValueError("Duplicate prerequisite.")
    required.append(source)


class OperationDialogue:
    def __init__(self, payload, *, bindings=False):
        self.inputs = payload["input"]
        dialogue = any(option.get("properties", {}).get("kind", {}).get("const") == "clarify"
                       for option in payload["output_schema"].get("oneOf", []))
        if not dialogue or self.inputs["request"]["mode"] != "DRAFT":
            raise ValueError("The operations profile requires a draft goal dialogue.")
        self.arguments = GroundedArguments(self.inputs)
        self.bindings = bindings
        catalog = {entry["capability"]: entry for entry in self.inputs["capabilityCatalog"]}
        scope = self.inputs.get("infrastructureScope")
        if scope:
            scoped_steps = scope.get("operations", [scope])
            selected_capabilities = {step["requiredCapability"] for step in scoped_steps}
            catalog = {key: entry for key, entry in catalog.items() if key in selected_capabilities}
        self.capabilities = catalog
        if bindings:
            self.actions = {action["uses"]: action for action in self.inputs["moduleBindings"]}
            if scope:
                selected_actions = {step["selectedBinding"] for step in scoped_steps}
                self.actions = {k: v for k, v in self.actions.items() if k in selected_actions}
            choices = list(bound_choices(catalog, self.actions.values()))
        else:
            choices = []
            for name, entry in catalog.items():
                if ":" in name:
                    continue
                bound = set(entry["bindingOnlyParams"])
                required = entry["requiredParams"]
                if not bound.intersection(required):
                    fields = {k: "any" for k in required + entry["optionalParams"] if k not in bound}
                    details = [entry["description"]]
                    if required:
                        details.append("required: " + ", ".join(required))
                    optional = [k for k in entry["optionalParams"] if k not in bound]
                    if optional:
                        details.append("optional: " + ", ".join(optional))
                    if entry["requiredDesignQuestions"]:
                        details.append("design decisions: " + " ".join(entry["requiredDesignQuestions"]))
                    choices.append(StepChoice({"capability": name}, required, fields, " | ".join(details)))
        self.catalog = {tuple(choice.selector.items()): choice for choice in choices}

    def schema(self):
        steps = [choice.schema() for choice in self.catalog.values()]
        text = {"type": "string", "minLength": 1}
        step = {"$ref": "#/$defs/step"}
        index = {"type": "integer", "minimum": 1}
        edge = record({"from": index, "to": index})
        answered = {"summary": text, "questions": {"const": []}}
        forms = [record({"summary": text, "questions": {"type": "array", "minItems": 1, "maxItems": 1, "items": text}})]
        definitions = {}
        if steps:
            definitions = {**self.arguments.definitions(), "step": {"oneOf": steps}}
            if self.bindings:
                forms.append(record({**answered, "steps": {"type": "array", "minItems": 1, "items": step}}))
            else:
                forms.extend([record({**answered, "steps": {"type": "array", "minItems": 1, "maxItems": 1, "items": step},
                                      "dependencies": {"const": []}}),
                              record({**answered, "steps": {"type": "array", "minItems": 2, "items": step},
                                      "dependencies": {"type": "array", "items": edge}})])
        forms.append(record({**answered, "limitation": text}))
        return {"$defs": definitions, "oneOf": forms}

    def messages(self):
        rows = [choice.row() if self.bindings else choice.selector["capability"] + " | " + choice.guide
                for choice in self.catalog.values()]
        if self.bindings:
            directions = (
                "Design exactly the requested job using the supplied module actions. Each row lists the capability, "
                "uses, systemType, parameters (? means optional), and any required or provided resources. "
                "If a requested operation is unavailable, reply with an empty questions array and a limitation "
                "identifying the unavailable operation. Asking the user to name or implement a missing action "
                "cannot make it available. Ask one meaningful question only if an answer could complete this plan. "
                "For a plan, number the steps from 1. On each step, list the numbers of the earlier steps it "
                "depends on in after. Read the requires/provides channels when selecting steps. "
                "If the user names the source of a workspace, include the requested source operation "
                "and make it a prerequisite of its consumer. "
                "Use [] for an independent step. Copy capability, uses and systemType from one row. A system "
                "has no configuration. Credentials, system configuration, conditions and schedules require a "
                "richer profile. Copy arguments from the request or previous answers. A quote copies an exact "
                "phrase and a context pointer supplies a typed value. Use an optional argument only when the "
                "supplied value has the right meaning for that field. Leave optional actions disabled when the user excludes them. Do not ask whether to enable work the user already ruled out. Pipeline export "
                "follows independent review. Never execute work."
            )
            examples = (' A step has this shape: {"capability":"<operation>","uses":"<module.action>",'
                        '"systemType":"<type>","after":[],"params":{"<field>":"<user value>"}}. '
                        'For a second step depending on the first, write "after":[1].')
        else:
            directions = (
                "You are planning automation for the person who wrote the last request. "
                "Identify the deliverable the user requested. If this portable draft cannot supply it, state what is missing. "
                "Ask one short question in the user's language only when a missing decision would change the plan. "
                "Use answers already supplied. For a complete request, leave questions empty and provide every requested operation. "
                "Choose capabilities and named parameters from the catalog. For each argument copy the exact user value. "
                "String arguments can be copied directly, quote copies an exact phrase, and context is a JSON pointer "
                "to a typed value in the supplied context. An ask argument requests a missing value. "
                "Number steps from 1. A dependency points from the earlier prerequisite number to the dependent step number. "
                "Express every requested ordering as a dependency between the relevant steps. Use an empty array for independent work. Copy each resource name exactly. Omit unspecified optional "
                "parameters. Conditions, failure paths, produced values, schedules and module bindings need a richer "
                "document. Describe the limitation for such a request. Never execute work."
            )
            # Examples describe the wire format. Keep them outside user history and
            # outside the compiler's capability vocabulary and argument evidence.
            examples = (
                '\nFormat examples only. A pending date can be represented by '
                '{"summary":"A date needs to be selected.","questions":["Which date should be used?"]}. '
                'A two-step graph has this form: '
                '{"summary":"Perform the two requested operations in order.","questions":[],'
                '"steps":[{"capability":"<operation>","params":{"<parameter>":"<first value>"}},'
                '{"capability":"<operation>","params":{"<parameter>":"<second value>"}}],'
                '"dependencies":[{"from":1,"to":2}]}. Choose actual operations from the catalog below.'
            )
        return self.conversation(directions + examples + "\nAvailable operations:\n" + "\n".join(rows))

    def conversation(self, instructions, *, goal=None):
        request = self.inputs["request"]
        focused_goal = goal if self.inputs["userAnswers"] else None
        context = {"context": request["context"], "previousResponse": self.inputs["previousResponse"],
                   "compilerFeedback": self.inputs["compilerFeedback"]}
        if "infrastructureScope" in self.inputs:
            context["infrastructureScope"] = self.inputs["infrastructureScope"]
        background = {k: v for k, v in context.items() if v}
        if goal is None or focused_goal is not None:
            goal = request["userText"]
        if background:
            goal = "Session data: " + json.dumps(background, ensure_ascii=False) + "\n\n" + goal
        messages = [{"role": "system", "content": instructions},
                    {"role": "user", "content": goal}]
        for answer in self.inputs["userAnswers"]:
            messages.extend([{"role": "assistant", "content": answer.get("question") or "Additional input for this goal?"},
                             {"role": "user", "content": answer["answer"]}])
        if focused_goal is not None:
            messages.append({"role": "user", "content": focused_goal})
        return messages

    @staticmethod
    def clarification(questions):
        if (not isinstance(questions, list) or len(questions) != 1
                or not all(isinstance(q, str) and q.strip() for q in questions)):
            raise ValueError("Expected one clarification question.")
        return {"kind": "clarify", "questions": [
            {"id": f"decision-{i}", "question": q} for i, q in enumerate(questions, 1)]}

    def argument_value(self, choice, key, ref):
        return self.validate_value(choice, key, self.arguments.resolve(ref))

    def validate_value(self, choice, key, raw):
        field_type = choice.fields[key]
        value = typed_literal(raw, field_type)
        if "uses" in choice.selector:
            # Older saved v2 inventories predate literalKinds. Their compiler
            # still reviews the candidate with the contracts pinned to the run.
            action = self.actions[choice.selector["uses"]]
            kinds = action.get("literalKinds")
            if kinds is not None and literal_kind(value) not in kinds[field_type]:
                raise ValueError(f"Expected one of the compiler's literal kinds {kinds[field_type]}")
            check_numeric_representation(value)
            for effect in action.get("resourceEffects", ()):
                role = effect["resourceBinding"]
                if key not in (role["parameter"], role.get("scopeParameter")):
                    continue
                if role.get("scopeParameter") is None:
                    expected = {"scope", "type"} if "output" in role else {"scope", "type", "key"}
                    if not isinstance(value, dict) or value.keys() != expected or value["type"] != effect["resource"]:
                        raise ValueError("A resource operand needs its exact fields and declared type.")
                    parts = value.values()
                else:
                    parts = (value,)
                if not all(isinstance(part, str) and part.strip() and len(part) <= 1000 for part in parts):
                    raise ValueError("Resource addresses require non-blank text.")
            if field_type == "number" and isinstance(raw, str) and Decimal(raw) != Decimal(str(value)):
                raise ValueError("Numeric conversion would change the supplied value")
        return value

    def reply(self, result):
        if not isinstance(result, dict):
            raise ValueError("Expected an operation dialogue reply.")
        summary = result.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Expected a goal summary.")
        if set(result) == {"summary", "questions"}:
            return self.clarification(result["questions"])
        if result.get("questions") != []:
            raise ValueError("A partial plan cannot accompany questions.")
        if set(result) == {"summary", "questions", "limitation"} and isinstance(result["limitation"], str) and result["limitation"].strip():
            return {"kind": "cannot-plan", "reason": result["limitation"]}
        graph_fields = {"summary", "questions", "steps"} if self.bindings else {"summary", "questions", "steps", "dependencies"}
        if set(result) != graph_fields or not isinstance(result["steps"], list) or not result["steps"]:
            raise ValueError("Expected questions, a limitation or a nonempty operation graph.")
        questions, steps, systems = [], [], []
        selectors = ("capability", "uses", "systemType") if self.bindings else ("capability",)
        step_fields = {*selectors, "params", "after"} if self.bindings else {*selectors, "params"}
        for step in result["steps"]:
            if (not isinstance(step, dict) or set(step) != step_fields
                    or not all(isinstance(step[k], str) for k in selectors)):
                raise ValueError("Expected a catalog operation.")
            choice = self.catalog.get(tuple((k, step[k]) for k in selectors))
            if choice is None:
                raise ValueError("Unknown operation or module binding.")
            params = step["params"]
            if not isinstance(params, dict) or set(choice.required) - params.keys() or params.keys() - choice.fields.keys():
                raise ValueError("Unexpected or missing catalog parameter.")
            values = {}
            for key, ref in params.items():
                if isinstance(ref, dict) and set(ref) == {"ask"}:
                    questions.append(ref["ask"])
                else:
                    try:
                        values[key] = self.argument_value(choice, key, ref)
                    except ValueError as error:
                        return {"kind": "cannot-plan", "reason": f"Cannot use the supplied argument for {step['capability']}.{key}: {error}."}
            node = {"id": f"step-{len(steps) + 1}", "capability": step["capability"], "params": values, "requires": []}
            if self.bindings:
                system = {"name": f"binding-{len(systems) + 1}", "type": step["systemType"]}
                systems.append(system)
                values["system"] = system["name"]
                node["uses"] = step["uses"]
            steps.append(node)
            if self.bindings:
                if not isinstance(step["after"], list):
                    raise ValueError("Expected an explicit list of prerequisite step numbers.")
                for before in step["after"]:
                    link_prerequisite(steps, before, len(steps))
        if questions:
            return self.clarification(questions[:1])
        if not self.bindings:
            if not isinstance(result["dependencies"], list):
                raise ValueError("Expected a dependency list.")
            for edge in result["dependencies"]:
                if not isinstance(edge, dict) or set(edge) != {"from", "to"}:
                    raise ValueError("Expected a prerequisite and dependent step number.")
                link_prerequisite(steps, edge["from"], edge["to"])
        return {"normalizedIntent": {"intentVersion": "2.0", "kind": "FlowIntentDocument", "name": "goal", "description": summary,
                                     **({"systems": systems} if systems else {}),
                                     "workflows": [{"name": "goal", "kind": "CUSTOM", "steps": steps}]},
                "report": operation_report()}


def projection(source):
    if (not isinstance(source, dict) or set(source) != {"step", "output"}
            or type(source["step"]) is not int or source["step"] < 1
            or not isinstance(source["output"], str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", source["output"])):
        raise ValueError("Expected an operation position and output name.")
    return source["step"], source["output"]


@dataclass(frozen=True, order=True)
class JoinedOutput:
    """Two declared projections in arm order. No generated symbol is an operator input."""
    then: tuple[int, str]
    otherwise: tuple[int, str]

    @classmethod
    def read(cls, pair):
        if not isinstance(pair, dict) or set(pair) != {"then", "otherwise"}:
            raise ValueError("A join needs exactly one source per branch arm.")

        return cls(projection(pair["then"]), projection(pair["otherwise"]))


def operation_report():
    return {"mode": "DRAFT", "classification": {"type": "operation-graph", "confidence": 0},
            "confidence": {k: 0 for k in ("overall", "intentType", "entities", "dependencies", "safety")},
            "explanation": ["The model selected catalog operations, supplied literals and dependency edges. "
                            "The local profile supplies the proposal envelope. Confidence is unmeasured."]}


class SourceOperationDialogue(OperationDialogue):
    """Bind the complete source-defined sequence without letting the provider replace arguments or edges."""

    def __init__(self, payload):
        super().__init__(payload, bindings=True)
        self.sequence = "sourceSequence" in self.inputs
        self.layout = None
        self.needs_regions = False
        if scope := self.inputs.get("infrastructureScope"):
            self.sequence = "operations" in scope
            self.layout = scope.get("controlLayout")
            self.needs_regions = not self.layout and any(step.get("regionPath") for step in scope.get("operations", [scope]))
            operations = [{"capability": step["requiredCapability"], "parameters": step["parameters"],
                           "uses": step["selectedBinding"], "valueFrom": step.get("valueFrom", {})} for step in scope.get("operations", [scope])]
        else:
            operations = self.inputs["sourceSequence"] if self.sequence else [self.inputs["sourceOperation"]]
        self.pinned = any("uses" in operation for operation in operations)
        if self.pinned and not all(operation.get("uses") for operation in operations):
            raise ValueError("A named sequence must select every installed action.")
        if not self.pinned and any(":" in operation["capability"] for operation in operations):
            raise ValueError("A module operation requires its exact installed action.")
        self.steps = {}
        for index, operation in enumerate(operations, 1):
            params = operation["parameters"].keys() | operation.get("valueFrom", {}).keys()
            choices = {(c.selector["uses"], c.selector["systemType"]): c for c in self.catalog.values()
                       if c.selector["capability"] == operation["capability"] and
                       (not self.pinned or c.selector["uses"] == operation["uses"]) and set(c.required) <= params <= c.fields.keys()}
            self.steps[f"step{index}"] = (operation, choices)

    def argument_value(self, choice, key, ref):
        if self.pinned:
            # These inputs came from a checked source occurrence or an operator decision.
            if "valueFrom" in ref:
                # The legacy flat Intent 2.0 format has fixed step names and no workflow inputs.
                edge = ref["valueFrom"]
                return f"ref:step_{edge['step']}.{edge['output']}"
            return self.validate_value(choice, key, literal_value(ref["quote"]))
        return super().argument_value(choice, key, ref)

    def _direct(self, choice, field, ref, preceding):
        """Check the selected producer, also for the flat profile without structured slots."""
        step, output = projection(ref)
        if step > len(preceding):
            raise ValueError("A direct input needs one earlier operation and a named output.")
        producer = self.actions[preceding[step - 1]["uses"]]
        consumer = self.actions[choice.selector["uses"]]
        validate_direct_output(producer, consumer, field, output, required=field in choice.required)

    def schema(self):
        if self.needs_regions:
            return record({"unavailable": {"const": True}})
        fields = {}
        for key, (_, choices) in self.steps.items():
            if not choices:
                return record({"unavailable": {"const": True}})
            fields[key] = {"oneOf": [record({"uses": {"const": uses}, "systemType": {"const": system}})
                                     for uses, system in choices]}
        return record(fields) if self.sequence else fields["step1"]

    def messages(self):
        if self.needs_regions:
            return self.conversation("This binding profile emits linear workflows. Structured control regions need the full profile. Return unavailable.")
        if not self.sequence:
            operation, choices = self.steps["step1"]
            return self.conversation(
                "The captured goal and operator decisions specify " + operation["capability"] + " with " + json.dumps(operation["parameters"]) +
                ". Choose a declared action and system type for that operation. Available actions:\n" +
                "\n".join(choice.row() for choice in choices.values()))
        rows = [f"{key}: {operation['capability']} {json.dumps(operation['parameters'])}\n" +
                "\n".join(choice.row() for choice in choices.values())
                for key, (operation, choices) in self.steps.items()]
        return self.conversation("Choose one installed action and system type for each named step, in order. "
                                 "If any step has no choice, return unavailable.\n" + "\n".join(rows))

    def reply(self, result):
        if self.needs_regions:
            return {"kind": "cannot-plan", "reason": "The scoped control regions require the full profile."}
        missing = [operation["capability"] for operation, choices in self.steps.values() if not choices]
        if missing and result == {"unavailable": True}:
            return {"kind": "cannot-plan", "reason": "No eligible installed literal binding for " + ", ".join(missing) + "."}
        selections = result if self.sequence else {"step1": result}
        if not isinstance(selections, dict) or selections.keys() != self.steps.keys():
            raise ValueError("Expected one implementation selection per source operation")
        if self.layout:
            from operation_graph import Call, bound_program, declared_program
            self.choices = {}
        steps = []
        for key, (operation, choices) in self.steps.items():
            selection = selections[key]
            if not isinstance(selection, dict) or set(selection) != {"uses", "systemType"}:
                raise ValueError("Expected an implementation selection for the source operation")
            choice = choices.get((selection["uses"], selection["systemType"]))
            if choice is None:
                raise ValueError("Unknown implementation selection for the source operation")
            params = {name: {"quote": value} for name, value in operation["parameters"].items()}
            references = operation.get("valueFrom", {})
            if references.keys() & params.keys():
                raise ValueError("An input may have only one source.")
            if self.layout:
                self.choices[key] = choice
                for field, ref in references.items():
                    if not isinstance(ref, dict):
                        raise ValueError("Invalid reviewed reference.")
                    if set(ref) == {"join"}:
                        params[field] = JoinedOutput.read(ref["join"])
                    elif set(ref) == {"step", "output"}:
                        step, output = projection(ref)
                        params[field] = {"from": f"s{step}.{output}"}
                    else:
                        raise ValueError("Expected one direct output or an explicit join.")
                steps.append(Call(key, arguments=params))
            else:
                if any(isinstance(ref, dict) and "join" in ref for ref in references.values()):
                    raise ValueError("A joined output requires a declared control layout.")
                for field, ref in references.items():
                    self._direct(choice, field, ref, steps)
                params.update({field: {"valueFrom": source} for field, source in references.items()})
                after = sorted({len(steps), *(source["step"] for source in references.values())}) if steps else []
                steps.append({**choice.selector, "params": params, "after": after})
        if self.layout:
            joined = any(isinstance(v, JoinedOutput) for step in steps for v in step.arguments.values())
            scope = self.inputs["infrastructureScope"]
            operations = scope.get("operations", [scope]) if joined else None
            program = declared_program(self.layout, steps, declarations=operations)
            reply = bound_program(self, program, self.layout["inputs"])
            reply["normalizedIntent"]["description"] = self.inputs["request"]["userText"]
            reply["report"] = operation_report()
        else:
            reply = super().reply({"summary": self.inputs["request"]["userText"], "questions": [], "steps": steps})
        if "report" in reply:
            reply["report"]["explanation"] = ["The captured source and operator decisions supplied the operations, literal arguments and order. "
                                              "The model selected the module action and system type for each operation."]
        return reply
