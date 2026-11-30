"""Choose the requested semantics before admitting a local module binding."""
from decimal import Decimal
import math
import re

from operations_profile import OperationDialogue, record, typed_literal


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


class BindingDialogue(OperationDialogue):
    def __init__(self, payload):
        super().__init__(payload, bindings=True)
        self.capabilities = {row["capability"]: row for row in self.inputs["capabilityCatalog"]}
        self.actions = {item["uses"]: item for item in self.inputs["moduleBindings"]}
        self.available = {name: set() for name in self.capabilities}
        for choice in self.catalog.values():
            self.available[choice.selector["capability"]].add(choice.selector["uses"])

    def schema(self):
        variants = []
        for choice in self.catalog.values():
            props = choice.schema()["properties"]
            capability = props.pop("capability")
            uses = props.pop("uses")
            # A bound tool can only be implicit or the caller's spelling of this
            # installed module/action. URLs and resource names belong in params.
            action = choice.selector["uses"].casefold()
            names = {action, action.split(".", 1)[0]}
            spellings = sorted(word for word in self.arguments.atoms if word.casefold() in names)
            variants.append(record({"capability": capability, "uses": uses,
                                    "requestedModule": {"enum": [None, *spellings]}, **props}))
        # A missing URL is an argument decision on a real action. Only a tool
        # outside that capability's inventory can justify declining its binding.
        by_actions = {}
        for capability, eligible in self.available.items():
            by_actions.setdefault(tuple(sorted(eligible)), []).append(capability)
        for eligible, capabilities in by_actions.items():
            variants.append(record({"capability": {"enum": capabilities}, "uses": {"type": "null"},
                                    "requestedModule": self.unavailable_tools(eligible)}))
        text = {"type": "string", "minLength": 1}
        graph = record({"summary": text, "steps": {"type": "array", "minItems": 1, "items": {"$ref": "#/$defs/step"}}})
        graph["$defs"] = {"argument": self.arguments.schema(missing=record({"missing": {"const": True}})),
                          "step": {"oneOf": variants}}
        return graph

    def unavailable_tools(self, eligible):
        known = {name.casefold() for action in eligible for name in (action, action.split(".", 1)[0])}
        names = sorted(word for word in self.arguments.atoms if self.is_tool_name(word) and word.casefold() not in known)
        forms = []
        if not eligible:
            forms.append({"type": "null"})
        short = sum(len(name) + 1 for name in names) <= 12000
        if names and short:
            forms.append({"enum": names})
        # A multiword product name can be copied even on long requests. Require
        # a name-shaped phrase so URLs, paths and resource addresses cannot bind.
        pattern = self.multiword_tool_pattern if short else self.tool_pattern
        forms.append(record({"quote": {"type": "string", "pattern": pattern}}))
        return {"oneOf": forms}

    tool_word = "[A-Za-z][A-Za-z0-9-]*"
    tool_pattern = f"^{tool_word}( {tool_word})*$"
    multiword_tool_pattern = f"^{tool_word}( {tool_word})+$"

    @classmethod
    def is_tool_name(cls, name):
        return isinstance(name, str) and re.fullmatch(cls.tool_pattern, name) is not None

    def messages(self):
        semantic = [" ".join([f"{name}: {entry['description']}", *entry.get("requiredDesignQuestions", [])]).rstrip()
                    for name, entry in self.capabilities.items()]
        actions = [choice.row() for choice in self.catalog.values()]
        return self.conversation(
            "Author a plan. If the user wants a pipeline, describe the work inside the pipeline. The exporter "
            "produces the requested target file after review. First select each standard capability, including work without an "
            "installed action. For each step, requestedModule copies an implementation tool the user explicitly "
            "requires for that operation, or is null. Pipeline targets are chosen during export. "
            "Select a matching uses and systemType from the action rows. The tool field is null when the user "
            "specified no particular implementation. Source URLs, resource names and output targets are arguments "
            "or export context. If no action can do that work with the "
            "requested tool, keep the capability and requestedModule and set uses to null. Never replace "
            "unsupported work with a different operation. Use CUSTOM with uses null for unclassified work. "
            "Number steps from 1. On each bound step, after lists earlier prerequisite "
            "step numbers; [] means independent. Supply the requested arguments from the user's text or prior "
            "answers. A context pointer selects a typed value and quote copies an exact phrase. Use "
            '{"missing":true} in the specific argument slot if a value needed to fulfill the goal is missing. '
            "Omit irrelevant optional fields. Keep systems unconfigured. No actions are executed.\n"
            "Standard capabilities:\n" + "\n".join(semantic) + "\nAvailable action rows "
            "(capability, uses, systemType, parameters, continuity; ? denotes optional):\n" + "\n".join(actions))

    def argument_value(self, choice, key, ref):
        field_type = choice.fields[key]
        raw = self.arguments.resolve(ref)
        value = typed_literal(raw, field_type)
        kinds = self.actions[choice.selector["uses"]]["literalKinds"][field_type]
        if literal_kind(value) not in kinds:
            raise ValueError(f"Expected one of the compiler's literal kinds {kinds}")
        check_numeric_representation(value)
        if field_type == "number" and isinstance(raw, str) and Decimal(raw) != Decimal(str(value)):
            raise ValueError("Numeric conversion would change the supplied value")
        return value

    def _resolve_action(self, step):
        capability = step["capability"]
        ref = step["requestedModule"]
        module = None
        if ref is not None:
            try:
                if not isinstance(ref, str) and not (isinstance(ref, dict) and set(ref) == {"quote"}):
                    raise ValueError("Expected a module name copied from the source")
                module = self.arguments.resolve(ref)
                if module.casefold() not in {key.casefold() for key in self.actions} and not self.is_tool_name(module):
                    return f"The implementation name for {capability} must identify a tool from the request."
            except ValueError:
                return f"The proposed module for {capability} cannot be traced to the request or its answers."
        available = self.available[capability]
        requested = module.casefold() if module else None
        matches = {action for action in available if requested is None or
                   requested in (action.casefold(), action.split(".", 1)[0].casefold())}
        uses = step["uses"]
        if uses in matches:
            return None
        label = f"{capability} with {module}" if module else capability
        declared = [a for name, a in self.actions.items() if capability in a["capabilities"] and
                    (requested is None or requested in (name.casefold(), name.split(".", 1)[0].casefold()))]
        if not declared:
            return f"No installed module action declares {label}."
        if not matches:
            return f"Installed actions for {label} require configuration or inputs outside the literal bindings profile."
        return f"The proposal did not select an applicable action for {label}. Available: {', '.join(sorted(matches))}."

    def reply(self, result):
        if (not isinstance(result, dict) or set(result) != {"summary", "steps"} or
                not isinstance(result["summary"], str) or not result["summary"].strip() or
                not isinstance(result["steps"], list) or not result["steps"]):
            raise ValueError("Expected a nonempty graph of requested operations")

        steps, blockers = [], []
        for step in result["steps"]:
            if (not isinstance(step, dict) or not isinstance(step.get("capability"), str)
                    or step["capability"] not in self.capabilities or "requestedModule" not in step or "uses" not in step):
                raise ValueError("Expected a standard capability and an explicit binding decision")
            uses = step["uses"]
            fields = {"capability", "requestedModule", "uses"}
            if uses is not None:
                if not isinstance(uses, str):
                    raise ValueError("Expected a module action")
                fields.update(("systemType", "after", "params"))
            if set(step) != fields:
                raise ValueError("Invalid module selection fields")
            reason = self._resolve_action(step)
            if reason:
                blockers.append(reason)
                continue
            params = step["params"]
            if not isinstance(params, dict):
                raise ValueError("Expected named module arguments")
            grounded = {}
            for key, value in params.items():
                if isinstance(value, dict) and set(value) == {"missing"} and value["missing"] is True:
                    grounded[key] = {"ask": f"What value should {uses} use for {key}?"}
                elif isinstance(value, dict) and "ask" in value:
                    raise ValueError("A clarification must identify a missing argument")
                else:
                    grounded[key] = value
            steps.append({"capability": step["capability"], "uses": uses, "systemType": step["systemType"],
                          "params": grounded, "after": step["after"]})
        if blockers:
            return {"kind": "cannot-plan", "reason": " ".join(dict.fromkeys(blockers))}
        return super().reply({"summary": result["summary"], "questions": [], "steps": steps})
