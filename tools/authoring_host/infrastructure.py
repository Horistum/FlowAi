# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Clarify the scope of an infrastructure request before choosing any module action."""
import re
from dataclasses import dataclass
from pathlib import Path

from . import join_review, scope_regions
from .contracts import MAX_COLLECTION_ITEMS, HostError, canonical, keys, loads, read, require

READY = "scope-ready"
BLOCKED = "implementation-unavailable"
PLACEMENT_FIELDS = {"runner": "executionEnvironment", "reuse": "workloadEnvironment"}
PUBLIC_OUTPUT_TYPES = frozenset(("text", "number", "boolean", "list", "map", "duration", "artifact", "json", "yaml"))
RESOURCE = re.compile(r"(?:[a-z0-9][a-z0-9._/-]{0,127} )?[a-z0-9/][a-z0-9_./:@-]{0,255}", re.I)
# Tokens in the existing operator answer protocol. Answers identify an
# installed capability and one operand, independently of the original prose.
ARTICLES = frozenset(("a", "an", "the"))
OPERATORS = frozenset(("and", "or", "if", "then", "unless", "never", "not"))
# Opaque literals survive translation of the surrounding prose. Their correct field still
# comes from the installed action and the operator, never from a guessed language synonym.
SOURCE_OPERAND = re.compile(r"`([^`\n]{1,256})`|(?<![\w./:-])((?:[A-Za-z][A-Za-z0-9+.-]*://|/|[\w.-]+/)[^\s,;\x22\x27`<>()[\]{}]+)")
KINDS = {str: "text", int: "number", float: "number", bool: "boolean", dict: "map", list: "list", type(None): "null"}


def capability(operation):
    if operation is None:
        return None
    if ":" in operation:
        return operation
    return "CLUSTER_MAINTENANCE" if operation == "maintain" else operation.upper().replace(" ", "_")


def _operation_name(name):
    return name if ":" in name else name.lower()


def _validate_resource_roles(binding):
    """Check the public projection of the installed declarations as one signature."""
    effects = binding["resourceEffects"]
    require(isinstance(effects, list) and effects, "Missing installed resource roles")
    required = set(binding["requiredInputs"])
    systems = binding.get("publicSystemInputs", {})
    require(isinstance(systems, dict) and all(isinstance(item, dict) for item in systems.values()),
            "Invalid installed system signature")
    addresses, scopes, occurrences, output_owners = {}, set(), set(), {}

    def check_field(field, kind):
        require(isinstance(field, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", field)
                and field in required and binding["inputs"].get(field) == kind
                and all(field not in fields for fields in systems.values()),
                "Resource role is not part of the public required signature")

    for effect in effects:
        require(isinstance(effect, dict), "Missing installed effect identity")
        operation, resource = effect.get("operation"), effect.get("resource")
        require(isinstance(operation, str) and re.fullmatch(r"[A-Z][A-Z0-9_]*", operation)
                and operation != "UNKNOWN" and isinstance(resource, str) and 0 < len(resource) <= 1000
                and resource == resource.strip() and not re.search(r"[\x00-\x1f\x7f-\x9f]", resource),
                "Missing installed effect identity")
        role = effect.get("resourceBinding")
        keys(role, ("parameter",), ("scopeParameter", "output", "preservesAs"))
        field, scope = role["parameter"], role.get("scopeParameter")
        check_field(field, "map" if scope is None else "text")
        if scope is not None:
            check_field(scope, "text")
            scopes.add(scope)
        # A local filesystem update can also project to UPSERT.
        external = effect.get("external", True)
        if "output" in role or "preservesAs" in role:
            allocating = "output" in role
            output = role["output" if allocating else "preservesAs"]
            allowed = ("CREATE",) if allocating else ("READ", "UPDATE", "UPSERT")
            require(external is True and operation in allowed and len(role) == 2
                    and isinstance(output, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,127}", output)
                    and isinstance(binding.get("outputs"), dict) and binding["outputs"].get(output) == "map"
                    and isinstance(binding.get("requiredOutputs"), list) and output in binding["requiredOutputs"]
                    and isinstance(binding.get("sensitiveOutputs", []), list)
                    and output not in binding.get("sensitiveOutputs", ())
                    and output_owners.setdefault(output, field) == field,
                    "A resource output needs one compatible public, guaranteed address role")
        address = (resource, scope, role.get("output"), role.get("preservesAs"))
        require(addresses.setdefault(field, address) == address,
                "One resource parameter cannot identify different types, scopes or outputs")
        occurrence = (operation, field, external)
        require(type(external) is bool and occurrence not in occurrences, "Invalid or duplicate resource effect")
        occurrences.add(occurrence)
    require(scopes.isdisjoint(addresses), "A resource parameter cannot also supply a scope")


def installed_catalog(portable, bindings):
    """Derive bound meanings exclusively from the compiler's installed action inventory."""
    catalog = list(portable)
    names = {row["capability"] for row in catalog}
    owners = set()
    require(not any(":" in name for name in names), "A module operation cannot be a portable capability")
    for row in bindings:
        require(isinstance(row, dict) and isinstance(row.get("uses"), str) and row["uses"] not in owners,
                "An installed action must have one exact declaration")
        owners.add(row["uses"])
        declared = row.get("operations", [])
        if "resourceEffects" in row:
            require(declared, "Missing owner of installed resource roles")
        if not declared and not any(":" in name for name in row.get("capabilities", ())):
            continue
        require(isinstance(declared, list) and len(declared) == 1, "Expected exactly one installed module operation")
        entry = declared[0]
        keys(entry, ("capability", "description", "loweringStrategy", "requiredParams", "optionalParams", "bindingOnlyParams"))
        name = entry["capability"]
        owner, sep, action = row["uses"].partition(".")
        require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]*:[A-Z][A-Z0-9_]{0,63}", name)
                and sep and action and "." not in action and owner == name.partition(":")[0]
                and row["capabilities"] == [name]
                and name not in names and entry["loweringStrategy"] == "module-action"
                and isinstance(entry["description"], str) and entry["description"].strip(),
                "A module operation needs one exact installed owner and meaning")
        required, optional = entry["requiredParams"], entry["optionalParams"]
        require(isinstance(required, list) and isinstance(optional, list)
                and isinstance(row.get("requiredInputs"), list) and isinstance(row.get("inputs"), dict)
                and all(isinstance(p, str) and p.strip() and p.casefold() != "system"
                        for p in required + optional + row["requiredInputs"])
                and sorted(required) == sorted(row["requiredInputs"])
                and sorted(required + optional) == sorted(row["inputs"])
                and row.get("sensitiveInputs") == [] and row.get("additionalParams") is False
                and entry["bindingOnlyParams"] == [],
                "The installed operation and public signature disagree")
        if "resourceEffects" in row:
            _validate_resource_roles(row)
        names.add(name)
        catalog.append(entry)
    return catalog


def read_work(answer, available):
    for name in sorted(available, key=len, reverse=True):
        for verb in (name.lower(), name.lower().replace("_", " ")):
            if not answer.lower().startswith(verb + " "):
                continue
            resource = answer[len(verb) + 1:]
            first, separator, rest = resource.partition(" ")
            if separator and first.lower() in ARTICLES:
                resource = rest
            if RESOURCE.fullmatch(resource) and OPERATORS.isdisjoint(resource.lower().split()):
                return name.lower(), resource
    raise InvalidScopeAnswer("Choose an installed capability followed by one resource. Available: " + ", ".join(sorted(available)))


def _role_answer(text):
    """Parse the role ID, an optional legacy subject qualifier and one work command."""
    error = "Choose provision, manage-existing, reuse or runner, optionally with one requested operation"
    identifier, _, rest = text.partition(" ")
    role = identifier.lower()
    if role == "create":
        role = "provision"
    require(role in (*PLACEMENT_FIELDS, "provision", "manage-existing"), error)
    if not rest:
        return role, ""
    require(role != "manage-existing", error)
    parts = rest.split(" ")
    if parts[0].lower() != "to":
        # Older saved answers can qualify the subject. Its lifecycle must
        # agree with the selected role. A qualifier never chooses the role.
        article = parts.pop(0).lower() if parts[0].lower() in ARTICLES else None
        state = parts.pop(0).lower() if parts and parts[0].lower() in ("existing", "new") else None
        require(parts and parts[0].lower() == "cluster", error)
        parts = parts[1:]
        if role == "provision":
            require(article != "an" and state != "existing", error)
        else:
            require(state == "existing" or state is None and article == "the", error)
    if not parts:
        return role, ""
    require(role in PLACEMENT_FIELDS and parts[0].lower() == "to" and len(parts) > 1, error)
    return role, " ".join(parts[1:])


def literal(binding, field, answer):
    kind = binding["inputs"][field]
    raw = answer.strip()
    return _checked_literal(binding, field, raw if kind == "text" else loads(raw))


def _checked_literal(binding, field, value):
    kind = binding["inputs"][field]
    require(KINDS[type(value)] in binding["literalKinds"].get(kind, ()), f"Enter a literal for {field} of type {kind}")

    def check(item):
        if isinstance(item, str):
            # Embedded Intent templates also read bindings. The canonical
            # renderer can print them with the same spelling as input text.
            require(bool(item) and not any(ord(c) < 32 for c in item)
                    and not item.startswith(("ref:", "expr:", "secret:", "$")) and "${" not in item,
                    "Supply a literal value without expressions or references")
        elif type(item) is float and item.is_integer():
            require(-(2**63) <= item < 2**63, "Integral number exceeds exact compiler representation")
            return int(item)
        elif type(item) is int:
            require(-(2**63) <= item < 2**63 and int(float(item)) == item, "Integer exceeds exact compiler representation")
        elif isinstance(item, list):
            return [check(child) for child in item]
        elif isinstance(item, dict):
            return {key: check(child) for key, child in item.items()}
        return item

    for effect in binding.get("resourceEffects", ()):
        role = effect["resourceBinding"]
        if field not in (role["parameter"], role.get("scopeParameter")):
            continue
        if role.get("scopeParameter") is None:
            expected = {"scope", "type"} if "output" in role else {"scope", "type", "key"}
            require(isinstance(value, dict) and value.keys() == expected and value["type"] == effect["resource"],
                    "Expected the exact resource fields and declared type")
            components = value.values()
        else:
            components = (value,)
        require(all(isinstance(part, str) and part.strip() and len(part) <= 1000 for part in components),
                "Resource addresses require non-blank text")
        break
    return check(value)


class InvalidScopeAnswer(HostError):
    """An operator can correct this answer without changing the saved session."""


def _target_key(name):
    return "-".join(name.casefold().replace("_", "-").split())


def replay_answers(answers, contracts):
    """Decode a historical v6 filename answer only in an already saved packet."""
    targets = contracts["scopeTargets"]
    identities = {_target_key(target) for target in targets}
    result = []
    for item in answers:
        if (re.fullmatch(r"(?:step-[0-9]+-)?scope-target", item["id"])
                and _target_key(item["answer"]) not in identities):
            # Old answers were lowercased before comparison. Never assign
            # an alias to a new ID or override an installed identity.
            spelling = "-".join(item["answer"].lower().split())
            legacy = next((name for name in targets if spelling == name + "file"), None)
            if legacy is not None:
                item = {**item, "answer": legacy}
        result.append(item)
    return result


@dataclass(frozen=True)
class ScopeInventory:
    actions: list
    targets: tuple
    capabilities: set

    @classmethod
    def from_contracts(cls, tool, contracts):
        actions = [row for row in contracts["moduleBindings"] if row["uses"].partition(".")[0].casefold() == tool.casefold()]
        caps = {entry["capability"] for entry in contracts.get("capabilityCatalog", ())}
        require("scopeTargets" in contracts, "Missing captured target inventory")
        return cls(actions, tuple(contracts["scopeTargets"]), caps)

    @property
    def portable_choice(self):
        # A descriptor may itself be named "portable". Keep the no-target
        # decision distinct without reserving or renaming an adapter ID.
        choice = "portable"
        while choice in self.targets:
            choice = ":" + choice
        return choice

    @property
    def target_choices(self):
        return ", ".join((*self.targets, self.portable_choice))

    def select_target(self, answer):
        text = answer.strip()
        choices = (*self.targets, self.portable_choice)
        if text in choices:
            return text
        key = _target_key(text)
        matches = [target for target in choices if _target_key(target) == key]
        require(key and len(matches) == 1, "Select an exact ID from " + self.target_choices)
        return matches[0]


def scope_options(parser):
    parser.add_argument("--scope-file", type=Path, help="Ordered JSON array of {uses, capability, inputs} declarations for this scope")
    parser.add_argument("--subject", help="Resource or environment to clarify for an arbitrary goal")
    parser.add_argument("--using", help="Implementation module to look up in the installed catalog")


def request_context(subject, implementation):
    if subject is None and implementation is None:
        return {}
    require(subject and implementation, "Supply --subject and --using together")
    return {"operationScope": {"subject": subject, "implementation": implementation}}


def read_declarations(path):
    if path is None:
        return None
    declarations = loads(read(path))
    require(isinstance(declarations, list) and declarations, "A scope file must contain a nonempty JSON array")
    return declarations


def source_operands(prose):
    return list(dict.fromkeys(quote or token.rstrip(".!?") for quote, token in SOURCE_OPERAND.findall(prose)))


# Capture a whole value before scanning for another label. In particular a query
# string inside a URL and fields inside quoted strings are not new assignments.
QUOTED = r"""`[^`\n]+`|"[^"\n]+"|'[^'\n]+'"""
VALUE = rf"""(?:{QUOTED}|[^\s,;()\[\]{{}}<>"`']+)"""
FIELD = r"(?<![\w./?&:-])(?P<field>[A-Za-z_][A-Za-z_0-9]*)\b"
OPERAND = re.compile(rf"(?<!\w)(?:{QUOTED})|{FIELD}")
ASSIGNMENT = re.compile(rf"\s*[:=]\s*(?P<value>{VALUE})")
IMPLICIT = re.compile(rf"[ \t]+(?P<value>{VALUE})")
DELIMITER = re.compile(r"\s*(?:[,;.!?。！？，]|$)")
COORDINATORS = frozenset(("and", "using", "with"))
VALUE_TERMINATORS = COORDINATORS | {"then", "otherwise"}


def _implicit_value(prose, start):
    """Keep short field/value operands from the selected module only."""
    match = IMPLICIT.match(prose, start)
    if match is None or DELIMITER.match(prose, match.end()):
        return match
    # Older captures also allow a single linking token after a bare value.
    # This never classifies an action, branch, retry or handler.
    following = OPERAND.search(prose, match.end())
    if (following and following["field"] and prose[match.end():following.start()].isspace()
            and following["field"].casefold() in VALUE_TERMINATORS):
        return match
    return None


def _named_mentions(prose, spelling, local):
    """Scan original spans once. An unlabelled quoted span is opaque data."""
    end = 0
    for token in OPERAND.finditer(prose):
        label = token["field"]
        if token.start() < end or label is None:
            continue
        choices = spelling.get(label.casefold())
        if not choices:
            continue
        value = ASSIGNMENT.match(prose, token.end())
        if value is None and not choices.isdisjoint(local):
            value = _implicit_value(prose, token.end())
        if value is None:
            continue
        require(label in choices or len(choices) == 1, "Use the exact spelling of an ambiguous input name")
        field = label if label in choices else next(iter(choices))
        end = value.end()
        raw = value["value"]
        quoted = raw[0] in ('"', "'", "`")
        literal = raw[1:-1] if quoted else raw.rstrip(".!?。！？")
        if literal:
            stop = end if quoted else end - (len(raw) - len(literal))
            yield token.start(), stop, field, literal


def retain_named_fields(source, bindings, prose):
    """Keep both the inventory for interactive questions and the ordered occurrences for review."""
    if "operandEvidence" not in source:
        return
    local, spelling, owners = set(), {}, {}
    for binding in bindings:
        for field in binding["inputs"]:
            if field in binding["sensitiveInputs"]:
                continue
            spelling.setdefault(field.casefold(), set()).add(field)
            owners.setdefault(field, set()).add(binding["uses"])
            if binding["uses"].partition(".")[0].casefold() == source["implementation"].casefold():
                local.add(field)
    # A row spans adjacent assignments that one installed action can own.
    # Prose between groups cannot infer order beyond the original spans.
    evidence, rows, end, candidates = {}, [], 0, set()
    for start, stop, field, value in _named_mentions(prose, spelling, local):
        common = candidates & owners[field]
        gap = prose[end:start].strip(" \t,，").casefold()
        if not common or field in rows[-1] or (gap and gap not in COORDINATORS):
            rows.append({})
            common = owners[field]
        candidates = common
        rows[-1][field] = value
        end = stop
        if field in local:
            evidence.setdefault(field, {})[value] = None
    if evidence:
        source["fieldEvidence"] = {key: list(values) for key, values in evidence.items()}
    if rows:
        source["operandRows"] = rows


def _ordered_operands(rows, steps):
    """Consume whole source rows in order. Repeated signatures also fix their multiplicity."""
    counts = {}
    for row in rows:
        fields = frozenset(row)
        counts[fields] = counts.get(fields, 0) + 1
    for fields, count in counts.items():
        if count > 1:
            supplied = sum(fields <= step["parameters"].keys() for step in steps)
            expected = sum(fields <= row.keys() for row in rows)
            if supplied != expected:
                return False
    remaining = iter(steps)
    for row in rows:
        for step in remaining:
            params = step["parameters"]
            if all(key in params and _spelling(params[key]) == value for key, value in row.items()):
                break
        else:
            return False
    return True


def _spelling(value):
    return str(value).lower() if type(value) is bool else str(value)


def _missing_named(evidence, steps):
    actual = {}
    for step in steps:
        for field, value in step["parameters"].items():
            if type(value) not in (str, int, float, bool):
                continue
            actual.setdefault(field, set()).add(_spelling(value))
    return {field: values for field, values in evidence.items() if not set(values) <= actual.get(field, set())}



def named_sequence(rules):
    """Project only source-declared action facts. A placed sequence has a separate owner."""
    items = [row["check"] for row in rules if row["check"]["kind"] not in ("forbid-capability", "disabled-option")]
    if not any(item.get("action") is not None for item in items):
        return None
    require(len(items) <= MAX_COLLECTION_ITEMS, "Too many named operations")
    sequence = []
    for position, item in enumerate(items, 1):
        inputs = item.get("inputs")
        reads = item.get("valueFrom", {})
        require(item["kind"] == "operation-at" and type(item.get("position")) is int and item["position"] == position
                and all(isinstance(item.get(k), str) and item[k] for k in ("implementation", "action", "capability"))
                and isinstance(inputs, dict) and isinstance(reads, dict) and not item.get("regionPath")
                and not (inputs.keys() | reads.keys()).intersection(PLACEMENT_FIELDS.values()),
                "Expected an ordered sequence of named operations without placement")
        sequence.append(dict(uses=item["implementation"] + "." + item["action"], capability=item["capability"],
                             parameters=inputs, valueFrom=reads))
    return sequence


def validate_named_sequence(operations, contracts):
    """Check exact installed signatures and typed reads before reserving a provider call."""
    inventory = _ConnectionInventory.from_contracts(contracts)
    declarations = []
    modules = {}
    for action in contracts["moduleBindings"]:
        owner = action["uses"].partition(".")[0]
        modules.setdefault(owner.casefold(), set()).add(owner)
    for operation in operations:
        name = operation["uses"]
        binding = inventory.bindings.get(name)
        owner = name.partition(".")[0]
        require(binding and modules.get(owner.casefold()) == {owner},
                "A named action must have one exact installed owner")
        capability = inventory.catalog.get(operation["capability"])
        require(capability, "The selected operation is not present in the installed catalog")
        require(capability.get("loweringStrategy") != "approval-gate",
                "An action cannot substitute for an approval gate")
        item = dict(uses=name, capability=operation["capability"], inputs=operation["parameters"],
                    valueFrom=operation["valueFrom"])
        fields = item["inputs"].keys() | item["valueFrom"].keys()
        required = set(binding["requiredInputs"]) | (set(capability.get("requiredParams", ())) - {"system"})
        require(required <= fields <= binding["inputs"].keys() and "system" not in fields
                and not fields.intersection(capability.get("bindingOnlyParams", ()))
                and len(binding["requiredSystemConfig"]) == 1 and not any(binding["requiredSystemConfig"].values()),
                "A named operation needs complete inputs and one unconfigured system type")
        _check_declaration(item, declarations, len(declarations), inventory)
        declarations.append(item)


def occurrence_scope(rules, target):
    """Adapt compiler-owned occurrence records to the existing interactive binding protocol."""
    steps = []
    for row in rules:
        item = row["check"]
        if item["kind"] in ("forbid-capability", "disabled-option"):
            continue
        values = item["inputs"]
        roles = [role for role, name in PLACEMENT_FIELDS.items() if name in values]
        require(item["kind"] == "operation-at" and type(item["position"]) is int and item["position"] == len(steps) + 1
                and len(roles) == 1, "Invalid source occurrence or placement")
        role, = roles
        cluster = values[PLACEMENT_FIELDS[role]]
        require(isinstance(cluster, str) and cluster.strip(), "Invalid source environment")
        step = dict(implementation=item["implementation"], operation=_operation_name(item["capability"]),
                    cluster=cluster, clusterRole=role, clusterState="existing", managedResource=None,
                    sourceInputs=values, orchestrationTarget=target)
        if item.get("valueFrom"):
            step["valueFrom"] = item["valueFrom"]
        steps.append(step)
    require(steps, "Missing source operations")
    return {**steps[0], "following": steps[1:]}


def capture(source, target, request_target, targets, declarations=None, original_prose=None):
    source = dict(source)
    if not source.get("following"):
        source.pop("following", None)
    if original_prose is not None:
        source["operandEvidence"] = source_operands(original_prose)
    if declarations is not None:
        require("sourceInputs" not in source, "A scope file cannot replace complete source operations")
        require(isinstance(declarations, list) and 0 < len(declarations) <= MAX_COLLECTION_ITEMS,
                "Supply a nonempty list of operations within the host collection limit")
        for item in declarations:
            keys(item, ("uses", "capability", "inputs"), ("valueFrom", "regionPath"))
            if "regionPath" in item:
                scope_regions.validate_path(item["regionPath"])
            require(isinstance(item["uses"], str) and isinstance(item["capability"], str) and isinstance(item["inputs"], dict),
                    "Supply an installed module.action, a capability and an object of literal inputs")
        source["declarations"] = declarations
    named = {v for v in (source.get("orchestrationTarget"), target, request_target) if v is not None}
    require(len(named) <= 1, "The selected orchestration target conflicts with the original goal")
    selected = next(iter(named), None)
    require(selected is None or selected in targets, "Unknown infrastructure orchestration target")
    return {"clusterState": None, "clusterRole": None, "managedResource": None, "operation": None, **source, "orchestrationTarget": selected}


def _named_inputs(binding, supplied):
    require(isinstance(supplied, dict), "Enter a JSON object of named inputs")
    checked = {}
    for name, value in supplied.items():
        require(name in binding["inputs"] and name not in binding["sensitiveInputs"], "Unknown or sensitive scoped input")
        checked[name] = _checked_literal(binding, name, value)
    return checked


def _unbound(evidence, *values):
    retained = set()
    def visit(value):
        if isinstance(value, str):
            retained.add(value)
        elif isinstance(value, (list, dict)):
            for child in value.values() if isinstance(value, dict) else value:
                visit(child)
    for value in values:
        visit(value)
    return [item for item in evidence if item not in retained]


def _apply(scope, question, answer, inventory):
    if question == "scope-named-inputs":
        binding = next(row for row in inventory.actions if row["uses"] == scope["selectedBinding"])
        extra = _named_inputs(binding, loads(answer))
        require(not extra.keys() & scope["parameters"].keys(), "Supply only the remaining inputs")
        bound = {**scope["parameters"], **extra}
        require(not _unbound(scope["operandEvidence"], scope["cluster"], bound) and
                not _missing_named(scope.get("fieldEvidence", {}), [{"parameters": bound}]),
                "A named source value is still missing or bound to the wrong input")
        scope.update(parameters=bound, optionalInputsReviewed=True)
        return
    if question.startswith("scope-input-"):
        field = question.removeprefix("scope-input-")
        binding = next(row for row in inventory.actions if row["uses"] == scope["selectedBinding"])
        scope["parameters"][field] = literal(binding, field, answer)
        return
    if question == "scope-resource-field":
        field = answer.strip()
        binding = next(row for row in inventory.actions if row["uses"] == scope["selectedBinding"])
        require(field in binding["inputs"] and field not in binding["sensitiveInputs"]
                and field not in PLACEMENT_FIELDS.values(), "Select a listed non-sensitive resource input")
        resource = scope["managedResource"]
        value = resource.partition(" ")[2] or resource
        captured = literal(binding, field, value)
        require(field not in scope["parameters"] or canonical(scope["parameters"][field]) == canonical(captured),
                "The value of that input conflicts with the original resource")
        scope["parameters"][field] = captured
        scope["resourceField"] = field
        return
    text = " ".join(answer.split())
    if question == "scope-binding":
        require(text in scope["candidateBindings"], "Select one of the listed module actions")
        scope["selectedBinding"] = text
        return
    if question == "scope-target":
        target = inventory.select_target(answer)
        scope["targetSelection"] = target
        scope["orchestrationTarget"] = None if target == inventory.portable_choice else target
        return
    if question == "scope-cluster-role":
        role, work = _role_answer(text)
        if role == "provision":
            require(scope["clusterState"] != "existing", "The source names an existing subject; creation conflicts with that scope")
            scope.update(clusterState="new", clusterRole="provision", operation="provision", managedResource=scope["cluster"])
            return
        if role == "manage-existing":
            scope.update(clusterState="existing", clusterRole="manage-existing", managedResource=scope["cluster"])
            return
        scope.update(clusterState="existing", clusterRole=role)
        scope[PLACEMENT_FIELDS[role]] = scope["cluster"]
        if not work:
            return
        text = work
    available = inventory.capabilities
    if scope["clusterRole"] == "manage-existing":
        operation = capability(text)
        require(operation != "PROVISION", "Provisioning the subject conflicts with its existing lifecycle")
        require(operation in available, "Select an installed capability: " + ", ".join(sorted(available)))
        scope["operation"] = text.lower().replace(" ", "_")
        return
    operation, resource = read_work(text, available)
    scope.update(operation=operation, managedResource=resource)


def provider_bindings(bindings, scope):
    """Offer placement inputs only for actions whose role the operator actually selected."""
    fields = set(PLACEMENT_FIELDS.values())
    allowed = {}
    if scope:
        for operation in scope.get("operations", [scope]):
            allowed.setdefault(operation["selectedBinding"], set()).update(fields & operation["parameters"].keys())
    result = []
    for row in bindings:
        hidden = fields - allowed.get(row["uses"], set())
        if hidden.intersection(row["requiredInputs"]):
            continue
        public = {**row, "inputs": {k: v for k, v in row["inputs"].items() if k not in hidden}}
        if row.get("operations") and hidden.intersection(row["inputs"]):
            public["operations"] = [dict(op, optionalParams=[k for k in op["optionalParams"] if k not in hidden])
                                    for op in row["operations"]]
        result.append(public)
    return result


def _bind_placement(scope, binding):
    """Reserve public text fields for independently named environments, including a second explicit role."""
    for field in PLACEMENT_FIELDS.values():
        if field not in binding["inputs"]:
            continue
        require(field not in scope.get("valueFrom", {}), "Placement cannot depend on an operation result")
        supplied = scope["parameters"].get(field)
        expected = scope[field]
        if expected is None and supplied is None:
            continue
        require(binding["inputs"][field] == "text" and field not in binding["sensitiveInputs"],
                "Placement requires a public text input")
        require(expected is None or supplied is None or expected == supplied,
                "A placement input conflicts with the named environment")
        value = _checked_literal(binding, field, expected if expected is not None else supplied)
        require(value.strip() == value and value, "Supply the exact environment name")
        scope["parameters"][field] = scope[field] = value


def _decision(scope, inventory):
    module = inventory.actions
    cluster = scope["cluster"]
    tool = scope["implementation"]

    def ask(key, text):
        return "awaiting-user", {"id": key, "question": text}, None

    if scope["clusterRole"] is None:
        create = "" if scope["clusterState"] == "existing" else "'provision' to create it, "
        return ask("scope-cluster-role", f"What role does {cluster} have? Choose {create}'manage-existing' to change or inspect "
                   f"the subject itself, 'reuse' for resources inside it, or 'runner' to run {tool} there. "
                   "For reuse or runner, append 'to' and an operation, or 'sequence' for ordered operations with named inputs.")
    if not module:
        return BLOCKED, None, f"The installed module inventory contains no {tool} implementation."
    if scope["operation"] is None:
        available = sorted({cap for row in module for cap in row["capabilities"] if ":" not in cap})
        if not available:
            return BLOCKED, None, f"{tool} declares no semantic capability."
        choices = ", ".join(available)
        if scope["clusterRole"] == "manage-existing":
            return ask("scope-work", f"Which operation should {tool} perform on {cluster}? Choose {choices}.")
        return ask("scope-work", f"Which operation and resource should {tool} work on? Enter one of {choices}, followed by the resource.")
    required = scope["requiredCapability"] = capability(scope["operation"])
    if ":" in required and not scope["selectedBinding"]:
        return BLOCKED, None, "A module operation requires an explicitly selected action."
    scope["candidateBindings"] = sorted(row["uses"] for row in module if required in row["capabilities"])
    if not scope["candidateBindings"]:
        return BLOCKED, None, f"No installed {tool} action implements {required} for the requested resource."
    if scope["targetSelection"] is None:
        return ask("scope-target", "Which orchestration target should the draft use? Select " + inventory.target_choices +
                   " (" + inventory.portable_choice + " leaves the target unset).")
    if len(scope["candidateBindings"]) > 1 and not scope["selectedBinding"]:
        return ask("scope-binding", "Which installed action should implement this operation? " + ", ".join(scope["candidateBindings"]))
    selected = scope["selectedBinding"] or scope["candidateBindings"][0]
    scope["selectedBinding"] = selected
    binding = next(row for row in module if row["uses"] == selected)
    if not any(not fields for fields in binding["requiredSystemConfig"].values()):
        return BLOCKED, None, f"{selected} needs system configuration outside the captured inputs."
    if "sourceInputs" in scope:
        values = scope["sourceInputs"]
        references = scope.get("valueFrom", {})
        fields = values.keys() | references.keys()
        if not set(binding["requiredInputs"]) <= fields <= binding["inputs"].keys():
            return BLOCKED, None, f"{selected} cannot bind all and only the requested inputs."
        try:
            scope["parameters"].update(_named_inputs(binding, values))
        except HostError as error:
            return BLOCKED, None, str(error)
    supplied = scope.pop("_inputs", None)
    if supplied is not None:
        scope["parameters"].update(_named_inputs(binding, supplied))
    _bind_placement(scope, binding)
    resource = scope["managedResource"]
    label, separator, value = resource.partition(" ") if resource else ("", "", "")
    fields = [name for name in binding["inputs"] if name not in PLACEMENT_FIELDS.values() and name.casefold() == label.casefold()]
    if separator and len(fields) == 1:
        field = fields[0]
        if binding["inputs"][field] == "text" and field not in binding["sensitiveInputs"]:
            require(field not in scope["parameters"] or scope["parameters"][field] == value, "A scoped input conflicts with the original resource")
            scope["parameters"][field] = literal(binding, field, value)
    if resource and not scope.get("resourceField") and not (
            separator and fields and fields[0] in scope["parameters"]):
        available = sorted(f for f, k in binding["inputs"].items() if f not in binding["sensitiveInputs"]
                           and f not in PLACEMENT_FIELDS.values() and binding["literalKinds"].get(k))
        if not available:
            return BLOCKED, None, "The selected operation cannot bind the named resource."
        return ask("scope-resource-field", f"Which input of {selected} identifies {resource}? Choose " + ", ".join(available) + ".")
    references = scope.get("valueFrom", {})
    require(not references.keys() & scope["parameters"].keys(), "An input may have only one value source")
    for field in sorted(binding["requiredInputs"]):
        if field in binding["sensitiveInputs"] or not binding["literalKinds"].get(binding["inputs"].get(field)):
            return BLOCKED, None, f"{selected} requires a {field} input outside the supported non-sensitive literal inputs."
        if field not in scope["parameters"] and field not in scope.get("valueFrom", {}):
            return ask("scope-input-" + field, f"What exact value should {selected} use for its required '{field}' input ({binding['inputs'][field]})? Enter the literal value only.")
    if "operandEvidence" in scope and not scope.get("optionalInputsReviewed"):
        missing = _unbound(scope["operandEvidence"], scope["cluster"], scope["parameters"])
        missing_fields = _missing_named(scope.get("fieldEvidence", {}), [scope])
        optional = sorted(name for name, kind in binding["inputs"].items() if name not in scope["parameters"]
                          and name not in binding["sensitiveInputs"] and binding["literalKinds"].get(kind))
        if optional:
            message = f"Which other inputs did the goal specify for {selected}? Available: " + ", ".join(optional)
            message += ". Enter a JSON object of literal field values."
            if missing_fields:
                message += " Preserve these named fields: " + ", ".join(sorted(missing_fields)) + "."
            if missing:
                message += " Bind these remaining source values: " + ", ".join(missing)
            else:
                message += " Enter {} if none were requested."
            return ask("scope-named-inputs", message)
        if missing or missing_fields:
            return BLOCKED, None, "The selected operation cannot account for all named source values."
    return READY, None, None


def _assess_one(source, contracts, answers, declaration=None):
    inventory = ScopeInventory.from_contracts(source["implementation"], contracts)
    require(source.get("orchestrationTarget") is None or source["orchestrationTarget"] in inventory.targets, "The original orchestration target is no longer installed")
    scope = {**source, "executionEnvironment": source["cluster"] if source["clusterRole"] == "runner" else None,
             "workloadEnvironment": source["cluster"] if source["clusterRole"] == "reuse" else None,
             "candidateBindings": [], "requiredCapability": capability(source["operation"]), "selectedBinding": None,
             "parameters": {}, "targetSelection": source.get("orchestrationTarget")}
    if declaration:
        selected = next((row for row in inventory.actions if row["uses"] == declaration["uses"]), None)
        if not selected or declaration["capability"] not in selected["capabilities"]:
            return dict(scope=scope, status=BLOCKED, questions=[], reason="Installed action does not implement the requested capability.")
        require(source.get("operation") is None or capability(source["operation"]) == declaration["capability"],
                "Declared operation conflicts with the original request")
        scope.update(selectedBinding=selected["uses"], operation=_operation_name(declaration["capability"]), _inputs=declaration["inputs"])
        if declaration.get("valueFrom"):
            scope["valueFrom"] = declaration["valueFrom"]
        if "regionPath" in declaration:
            scope_regions.validate_path(declaration["regionPath"])
            scope["regionPath"] = declaration["regionPath"]
    for item in answers:
        _, pending, _ = _decision(scope, inventory)
        require(pending and item["id"] == pending["id"], "Infrastructure answers do not match the outstanding decision")
        try:
            _apply(scope, pending["id"], item["answer"], inventory)
        except HostError as error:
            raise InvalidScopeAnswer(str(error)) from error
    status, pending, reason = _decision(scope, inventory)
    return dict(scope=scope, status=status, questions=[pending] if pending else [], reason=reason)


def _from_declaration(item, source):
    keys(item, ("uses", "capability", "inputs"), ("valueFrom", "regionPath"))
    if "regionPath" in item:
        scope_regions.validate_path(item["regionPath"])
    require(isinstance(item["uses"], str) and "." in item["uses"] and isinstance(item["capability"], str)
            and isinstance(item["inputs"], dict), "Supply {uses, capability, inputs} with named literal inputs")
    return {**source, "implementation": item["uses"].partition(".")[0], "operation": _operation_name(item["capability"]),
            "managedResource": None}


@dataclass(frozen=True)
class _ConnectionInventory:
    bindings: dict
    catalog: dict

    @classmethod
    def from_contracts(cls, contracts):
        catalog = installed_catalog(contracts.get("capabilityCatalog", ()), contracts["moduleBindings"])
        return cls({row["uses"]: row for row in contracts["moduleBindings"]},
                   {row["capability"]: row for row in catalog})

    def validate(self, item, field, sources, declarations):
        consumer = self.bindings.get(item["uses"])
        message = "The selected output is unavailable or has an incompatible input type"
        require(consumer and field in consumer["inputs"] and field not in consumer["sensitiveInputs"], message)
        expected = consumer["inputs"][field]
        capability_info = self.catalog.get(item.get("capability"), {})
        required = (field in consumer["requiredInputs"] or
                    field != "system" and field in capability_info.get("requiredParams", ()))
        address = next((effect for effect in consumer.get("resourceEffects", ())
                        if effect["resourceBinding"]["parameter"] == field), None)
        require(address is None or "output" not in address["resourceBinding"],
                "An allocation request must supply a literal scope and type")
        for source in sources:
            producer = self.bindings.get(declarations[source["step"] - 1]["uses"], {})
            output = source["output"]
            actual = producer.get("outputs", {}).get(output)
            require(isinstance(actual, str) and actual and expected in (actual, "any"), message)
            require(field != "system" and field not in capability_info.get("bindingOnlyParams", ())
                    and output not in producer.get("sensitiveOutputs", ()) and actual in PUBLIC_OUTPUT_TYPES,
                    "References need public fields with a concrete output type")
            guaranteed = producer.get("requiredOutputs", [])
            require(not required or isinstance(guaranteed, list) and output in guaranteed,
                    "A required input needs guaranteed outputs on every path")
            if address is not None:
                for effect in producer.get("resourceEffects", ()):
                    role = effect["resourceBinding"]
                    if role.get("output", role.get("preservesAs")) == output:
                        require(effect["resource"] == address["resource"],
                                "The address output has a different resource type")
            # Even an unconstrained destination cannot make two different
            # output types interchangeable.
            expected = actual


def _validate_connections(item, declarations, preceding_count, inventory):
    references = item.get("valueFrom", {})
    require(isinstance(references, dict), "valueFrom must map input names to preceding step outputs")
    require(not references.keys() & set(PLACEMENT_FIELDS.values()), "Placement cannot depend on an operation result")
    require(not references.keys() & item["inputs"].keys(), "An input may have only one value source")
    for field, reference in references.items():
        sources = scope_regions.value_sources(declarations, preceding_count, item, reference)
        inventory.validate(item, field, sources, declarations)


def _check_declaration(item, declarations, preceding_count, inventory):
    binding = inventory.bindings.get(item["uses"])
    require(binding and item["capability"] in binding["capabilities"], "Choose an installed action and one of its capabilities")
    _validate_connections(item, declarations, preceding_count, inventory)
    _named_inputs(binding, item["inputs"])


def validate_declarations(source, contracts):
    declarations = source.get("declarations", [])
    if declarations:
        scope_regions.control_layout(declarations)
        inventory = _ConnectionInventory.from_contracts(contracts)
        for index, item in enumerate(declarations):
            _check_declaration(item, declarations, index, inventory)


def assess(source, contracts, answers):
    source = dict(source)
    rows = source.pop("operandRows", [])
    following = source.pop("following", []) or []
    declarations = source.pop("declarations", None)
    inventory = _ConnectionInventory.from_contracts(contracts)
    role_answer = answers[:1] if source["clusterRole"] is None else []
    role, _, command = role_answer[0]["answer"].strip().lower().partition(" ") if role_answer else ("", "", "")
    editing = role in PLACEMENT_FIELDS and command == "sequence"
    if editing:
        require(role_answer[0]["id"] == "scope-cluster-role", "Expected a scope role decision")
        require(not following and declarations is None, "A sequence may not replace operations in the original request")
        source.update(clusterRole=role, clusterState="existing")
        declarations = []
        answer_index = 1
        while True:
            question = f"scope-step-{len(declarations) + 1}"
            if answer_index == len(answers):
                scope_regions.control_layout(declarations, partial=True)
                wording = 'Enter {"uses":"module.action","capability":"NAME","inputs":{...}}'
                return dict(scope=_empty_sequence_scope(source, declarations), status="awaiting-user",
                            questions=[dict(id=question, question=wording + (" or done." if declarations else "."))], reason=None)
            packet = answers[answer_index]
            answer_index += 1
            require(packet["id"] == question, "The stored sequence answer does not match the requested step")
            if declarations and packet["answer"].strip().casefold() == "done":
                answers = answers[answer_index:]
                break
            require(len(declarations) < MAX_COLLECTION_ITEMS, "Scoped sequence exceeds the host collection limit")
            item = loads(packet["answer"])
            _from_declaration(item, source)
            _check_declaration(item, declarations, len(declarations), inventory)
            if not declarations:
                require(item["uses"].partition(".")[0].casefold() == source["implementation"].casefold(),
                        "The first action must belong to the requested implementation")
            declarations.append(item)
    if not declarations and not following:
        review = _assess_one(source, contracts, answers)
        if review["status"] == READY:
            scope_regions.control_layout([review["scope"]])
            if rows and not _ordered_operands(rows, [review["scope"]]):
                review.update(status=BLOCKED, reason="Named input groups do not match the selected operation.")
        return review
    if declarations:
        scope_regions.control_layout(declarations)
    evidence = source.pop("operandEvidence", [])
    field_evidence = source.pop("fieldEvidence", {})
    # Role-only decisions are common to an explicitly declared list. A source-derived
    # sequence retains the subject, operation and environment of each individual clause.
    if declarations and source["clusterRole"] is None:
        if not answers:
            result = _assess_one(source, contracts, [])
            result["questions"][0]["question"] = "Where should the declared work take place? Choose reuse or runner."
            return result
        packet, answers = answers[0], answers[1:]
        require(packet["id"] == "scope-cluster-role" and packet["answer"].strip().lower() in ("reuse", "runner"),
                "Choose reuse or runner for the declared operations")
        source.update(clusterRole=packet["answer"].strip().lower(), clusterState="existing")
    sources = [source, *following]
    if declarations is not None:
        require(len(sources) == len(declarations) or not following, "The scoped operations do not cover all source clauses")
        require(source["implementation"].casefold() == declarations[0]["uses"].partition(".")[0].casefold(),
                "The first action must belong to the requested implementation")
        for index, item in enumerate(declarations):
            _validate_connections(item, declarations, index, inventory)
        sources += [_from_declaration(item, source) for item in declarations[len(sources):]]
    finished = []
    chosen_target = source.get("orchestrationTarget")
    pos = 0
    for index, item in enumerate(sources):
        step_source = {**item, "orchestrationTarget": item.get("orchestrationTarget") or chosen_target}
        # Preserve a previous explicit portable selection when moving to the next operation.
        step_answers = []
        declaration = declarations[index] if declarations is not None else None
        while True:
            review = _assess_one(step_source, contracts, step_answers, declaration)
            if not review["questions"]:
                break
            pending = review["questions"][0]
            if finished and finished[0]["orchestrationTarget"] is None and pending["id"] == "scope-target":
                step_answers.append({"id": "scope-target", "answer": finished[0]["targetSelection"]})
                continue
            key = f"step-{index + 1}-{pending['id']}"
            if pos == len(answers):
                review["scope"]["operations"] = finished.copy()
                review["questions"] = [{"id": key, "question": f"Step {index + 1}. " + pending["question"]}]
                return review
            packet = answers[pos]
            require(packet["id"] == key, "The stored answer does not match the outstanding scoped operation")
            step_answers.append({**packet, "id": pending["id"]})
            pos += 1
        if review["status"] != READY:
            return review
        if "sourceInputs" in item and item.get("valueFrom"):
            preceding = [{"uses": step["selectedBinding"]} for step in finished]
            connection = dict(uses=review["scope"]["selectedBinding"], inputs=item["sourceInputs"],
                              valueFrom=item["valueFrom"])
            try:
                _validate_connections(connection, preceding, index, inventory)
            except HostError as error:
                return dict(scope=review["scope"], status=BLOCKED, questions=[], reason=str(error))
        finished.append(review["scope"])
        chosen_target = finished[0]["orchestrationTarget"]
    require(pos == len(answers), "Unexpected extra decisions after the final operation")
    scope_regions.control_layout(finished)
    result = {**finished[0], "operations": finished}
    if rows and not _ordered_operands(rows, finished):
        return dict(scope=result, status=BLOCKED, questions=[],
                    reason="Preserve each group of named inputs on its own operation in source order.")
    if (_unbound(evidence, [step["parameters"] for step in finished], [step["cluster"] for step in finished]) or
            _missing_named(field_evidence, finished)):
        return dict(scope=result, status=BLOCKED, questions=[], reason="The declared operations omit a literal from the request.")
    return dict(scope=result, status=READY, questions=[], reason=None)


def _empty_sequence_scope(source, declarations):
    return {**source, "executionEnvironment": source["cluster"] if source["clusterRole"] == "runner" else None,
            "workloadEnvironment": source["cluster"] if source["clusterRole"] == "reuse" else None,
            "parameters": {}, "candidateBindings": [], "selectedBinding": None,
            "targetSelection": source.get("orchestrationTarget"), "declaredSteps": declarations}


def candidate_mismatch(scope, plans):
    return match_candidate(scope, plans)[1]


def match_candidate(scope, plans):
    """Return only the exact, ordered occurrences that passed all scope checks."""
    workflows = plans["workflows"]
    if len(workflows) != 1:
        return [], "The scope requires exactly one workflow."
    triggers = workflows[0]["canonicalPlan"].get("triggers", [])
    if not isinstance(triggers, list) or any(not isinstance(t, dict) or t.get("type") != "MANUAL" for t in triggers):
        return [], "Automatic triggers require independent review outside the operation scope."
    plan = workflows[0]["canonicalPlan"]
    nodes = plan["nodes"]
    regions = ("then", "otherwise", "branches", "cases", "errorCase", "defaultSteps", "body", "errorHandler")
    operations = scope.get("operations", [scope])
    structured = any(operation.get("regionPath") for operation in operations)
    joined = any(isinstance(source, dict) and "join" in source
                 for op in operations for source in op.get("valueFrom", {}).values())
    if structured or joined:
        try:
            layout = scope_regions.control_layout(operations)
            if joined:
                nodes = join_review.review_joins(plan, layout, operations)
        except HostError as error:
            return [], str(error)
        nodes, mismatch = scope_regions.match_tasks(nodes, operations)
        if mismatch:
            return [], mismatch
        if layout and not scope_regions.match_inputs(plan.get("inputs", []), layout):
            return [], "The compiled Boolean inputs differ from the scoped conditions."
    elif len(nodes) != len(operations) or any(node.get(region) for node in nodes for region in regions):
        return [], "The compiled operations do not match the scoped sequence."
    if len(nodes) > 1 and (any(not task.get("id") for task in nodes) or len({task["id"] for task in nodes}) != len(nodes)):
        return [], "The scoped operations require distinct graph node identities."
    positions = {node.get("id"): pos for pos, node in enumerate(nodes)}
    for index, (operation, task) in enumerate(zip(operations, nodes)):
        if structured:
            for dependency in task.get("dependencies", []):
                prior = positions.get(dependency)
                if prior is not None and (prior >= index or not scope_regions.covers(operations[prior], operation)):
                    return [], "The compiled prerequisite is unavailable on this path."
        references = operation.get("valueFrom", {})
        for field, source in references.items():
            if "join" in source:
                continue  # Both projections and the merged input were checked against the original plan.
            number = source["step"]
            if type(number) is not int or not 1 <= number <= index or not scope_regions.covers(operations[number - 1], operation):
                return [], "The selected producer does not precede this operation on every path."
            producer = nodes[number - 1]
            result = producer.get("resultName")
            expected_input = f"{result}.{source['output']}"
            if not result or task.get("inputs", {}).get(field) != expected_input:
                return [], "A scoped input does not read the selected producer output."
            relations = plan.get("dependencyRelations", [])
            if not any(edge.get("sourceNodeId") == producer["id"] and edge.get("targetNodeId") == task["id"]
                       and edge.get("kind") == "VALUE" and edge.get("resolution") == "RESOLVED"
                       and edge.get("channel") == result for edge in relations):
                return [], "The compiler did not resolve the scoped value dependency."
        mismatch = _operation_mismatch(operation, task)
        if mismatch:
            return [], mismatch
        same_region = index and operations[index - 1].get("regionPath", []) == operation.get("regionPath", [])
        if same_region and nodes[index - 1]["id"] not in task.get("dependencies", []):
            return [], "Missing dependency between consecutive scoped operations."
    return nodes, None


def _operation_mismatch(scope, task):
    selected = f"{task.get('module')}.{task.get('action')}"
    if selected != scope["selectedBinding"] or task.get("semanticCapability") != scope["requiredCapability"]:
        return f"The compiler observed {selected} instead of the scoped implementation and operation."
    try:
        actual = {field: loads(value) for field, value in task["inputs"].items() if field not in scope.get("valueFrom", {})}
    except (HostError, TypeError):
        return "The compiled operation contains a non-literal input."
    if canonical(actual) != canonical(scope["parameters"]):
        return "The compiled inputs differ from the operator's field-specific values."
    return None
