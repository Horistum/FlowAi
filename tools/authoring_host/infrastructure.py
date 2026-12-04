"""Clarify the scope of an infrastructure request before choosing any module action."""
import re
from dataclasses import dataclass

from .contracts import HostError, canonical, loads, require

READY = "scope-ready"
BLOCKED = "implementation-unavailable"
# Captures made before the target-ID inventory existed retain their original selection vocabulary.
V6_TARGETS = ("jenkins", "github-actions", "tekton")
RESOURCE = re.compile(r"(?:[a-z0-9][a-z0-9._/-]{0,127} )?[a-z0-9/][a-z0-9_./:@-]{0,255}", re.I)
KINDS = {str: "text", int: "number", float: "number", bool: "boolean", dict: "map", list: "list", type(None): "null"}


def capability(operation):
    if operation is None:
        return None
    return "CLUSTER_MAINTENANCE" if operation == "maintain" else operation.upper().replace(" ", "_")


def read_work(answer, available):
    for name in sorted(available, key=len, reverse=True):
        for verb in (name.lower(), name.lower().replace("_", " ")):
            if not answer.lower().startswith(verb + " "):
                continue
            resource = re.sub(r"^(?:an?|the) ", "", answer[len(verb) + 1:], flags=re.I)
            if RESOURCE.fullmatch(resource) and not re.search(r"(?:^| )(and|or|if|then|unless|never|not)(?= |$)", resource, re.I):
                return name.lower(), resource
    raise InvalidScopeAnswer("Choose an installed capability followed by one resource. Available: " + ", ".join(sorted(available)))


def literal(binding, field, answer):
    kind = binding["inputs"][field]
    raw = answer.strip()
    value = raw if kind == "text" else loads(raw)
    require(KINDS[type(value)] in binding["literalKinds"][kind], f"Enter a literal for {field} of type {kind}")

    def check(item):
        if isinstance(item, str):
            require(bool(item) and not any(ord(c) < 32 for c in item) and not item.startswith(("ref:", "expr:", "secret:", "$")),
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

    return check(value)


class InvalidScopeAnswer(HostError):
    """An operator can correct this answer without changing the saved session."""


@dataclass(frozen=True)
class ScopeInventory:
    actions: list
    targets: tuple
    capabilities: set

    @classmethod
    def from_contracts(cls, tool, contracts):
        actions = [row for row in contracts["moduleBindings"] if row["uses"].partition(".")[0].casefold() == tool.casefold()]
        # Provider-free v6 captures omitted the standard catalog. Preserve the decisions they could record.
        caps = {entry["capability"] for entry in contracts.get("capabilityCatalog", ())}
        if "scopeTargets" not in contracts:
            caps.update(("DEPLOY", "PROVISION", "VERIFY", "CLUSTER_MAINTENANCE"))
        return cls(actions, tuple(contracts.get("scopeTargets", V6_TARGETS)), caps)


def scope_options(parser):
    parser.add_argument("--subject", help="Resource or environment to clarify for an arbitrary goal")
    parser.add_argument("--using", help="Implementation module to look up in the installed catalog")


def request_context(subject, implementation):
    if subject is None and implementation is None:
        return {}
    require(subject and implementation, "Supply --subject and --using together")
    return {"operationScope": {"subject": subject, "implementation": implementation}}


def capture(source, target, request_target, targets):
    named = {v for v in (source.get("orchestrationTarget"), target, request_target) if v is not None}
    require(len(named) <= 1, "The selected orchestration target conflicts with the original goal")
    selected = next(iter(named), None)
    require(selected is None or selected in targets, "Unknown infrastructure orchestration target")
    return {"clusterState": None, "clusterRole": None, "managedResource": None, "operation": None, **source, "orchestrationTarget": selected}


def _apply(scope, question, answer, inventory):
    if question.startswith("scope-input-"):
        field = question.removeprefix("scope-input-")
        binding = next(row for row in inventory.actions if row["uses"] == scope["selectedBinding"])
        scope["parameters"][field] = literal(binding, field, answer)
        return
    text = " ".join(answer.split())
    if question == "scope-binding":
        require(text in scope["candidateBindings"], "Select one of the listed module actions")
        scope["selectedBinding"] = text
        return
    if question == "scope-target":
        target = text.lower().replace(" ", "-")
        if target.endswith("file") and target[:-4] in inventory.targets:
            target = target[:-4]
        require(target in (*inventory.targets, "portable"), "Select one of " + ", ".join((*inventory.targets, "portable")))
        scope["targetSelection"] = target
        scope["orchestrationTarget"] = None if target == "portable" else target
        return
    if question == "scope-cluster-role":
        if re.fullmatch(r"(?:create|provision)(?:(?: a| the)? (?:new )?cluster)?", text, re.I):
            require(scope["clusterState"] != "existing", "The source names an existing subject; creation conflicts with that scope")
            scope.update(clusterState="new", clusterRole="provision", operation="provision", managedResource=scope["cluster"])
            return
        if text.lower() == "manage-existing":
            scope.update(clusterState="existing", clusterRole="manage-existing", managedResource=scope["cluster"])
            return
        choice = re.fullmatch(r"(reuse|runner)(?:(?: an?| the)? existing cluster| the cluster)?(?: to (.+))?", text, re.I)
        require(choice is not None, "Choose provision, manage-existing, reuse or runner, optionally with one requested operation")
        role = choice[1].lower()
        scope.update(clusterState="existing", clusterRole=role)
        scope["workloadEnvironment" if role == "reuse" else "executionEnvironment"] = scope["cluster"]
        if not choice[2]:
            return
        text = choice[2]
    available = inventory.capabilities
    if scope["clusterRole"] == "manage-existing":
        operation = capability(text)
        require(operation != "PROVISION", "Provisioning the subject conflicts with its existing lifecycle")
        require(operation in available, "Select an installed capability: " + ", ".join(sorted(available)))
        scope["operation"] = text.lower().replace(" ", "_")
        return
    operation, resource = read_work(text, available)
    scope.update(operation=operation, managedResource=resource)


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
                   "For reuse or runner, optionally append 'to' followed by the operation and resource.")
    if not module:
        return BLOCKED, None, f"The installed module inventory contains no {tool} implementation."
    if scope["operation"] is None:
        available = sorted({cap for row in module for cap in row["capabilities"]})
        if not available:
            return BLOCKED, None, f"{tool} declares no semantic capability."
        choices = ", ".join(available)
        if scope["clusterRole"] == "manage-existing":
            return ask("scope-work", f"Which operation should {tool} perform on {cluster}? Choose {choices}.")
        return ask("scope-work", f"Which operation and resource should {tool} work on? Enter one of {choices}, followed by the resource.")
    required = scope["requiredCapability"] = capability(scope["operation"])
    scope["candidateBindings"] = sorted(row["uses"] for row in module if required in row["capabilities"])
    if not scope["candidateBindings"]:
        return BLOCKED, None, f"No installed {tool} action implements {required} for the requested resource."
    if scope["targetSelection"] is None:
        return ask("scope-target", "Which orchestration target should the draft use? Select " + ", ".join((*inventory.targets, "portable")) + ".")
    if len(scope["candidateBindings"]) > 1 and not scope["selectedBinding"]:
        return ask("scope-binding", "Which installed action should implement this operation? " + ", ".join(scope["candidateBindings"]))
    selected = scope["selectedBinding"] or scope["candidateBindings"][0]
    scope["selectedBinding"] = selected
    binding = next(row for row in module if row["uses"] == selected)
    if not any(not fields for fields in binding["requiredSystemConfig"].values()):
        return BLOCKED, None, f"{selected} needs system configuration outside the captured inputs."
    label, separator, value = scope["managedResource"].partition(" ")
    fields = [name for name in binding["inputs"] if name.casefold() == label.casefold()]
    if separator and len(fields) == 1:
        field = fields[0]
        if binding["inputs"][field] == "text" and field not in binding["sensitiveInputs"]:
            scope["parameters"][field] = value
    for field in sorted(binding["requiredInputs"]):
        if field in binding["sensitiveInputs"] or not binding["literalKinds"].get(binding["inputs"].get(field)):
            return BLOCKED, None, f"{selected} requires a {field} input outside the supported non-sensitive literal inputs."
        if field not in scope["parameters"]:
            return ask("scope-input-" + field, f"What exact value should {selected} use for its required '{field}' input ({binding['inputs'][field]})? Enter the literal value only.")
    return READY, None, None


def assess(source, contracts, answers):
    inventory = ScopeInventory.from_contracts(source["implementation"], contracts)
    require(source.get("orchestrationTarget") is None or source["orchestrationTarget"] in inventory.targets, "The original orchestration target is no longer installed")
    scope = {**source, "executionEnvironment": source["cluster"] if source["clusterRole"] == "runner" else None,
             "workloadEnvironment": source["cluster"] if source["clusterRole"] == "reuse" else None,
             "candidateBindings": [], "requiredCapability": capability(source["operation"]), "selectedBinding": None,
             "parameters": {}, "targetSelection": source.get("orchestrationTarget")}
    for item in answers:
        _, pending, _ = _decision(scope, inventory)
        require(pending and item["id"] == pending["id"], "Infrastructure answers do not match the outstanding decision")
        try:
            _apply(scope, pending["id"], item["answer"], inventory)
        except HostError as error:
            raise InvalidScopeAnswer(str(error)) from error
    status, pending, reason = _decision(scope, inventory)
    return dict(scope=scope, status=status, questions=[pending] if pending else [], reason=reason)


def candidate_mismatch(scope, plans):
    """Compare the compiler's observed task to the scoped module choice. Full request fidelity stays unassessed."""
    workflows = plans["workflows"]
    nodes = workflows[0]["canonicalPlan"]["nodes"] if len(workflows) == 1 else []
    regions = ("then", "otherwise", "branches", "cases", "errorCase", "defaultSteps", "body", "errorHandler")
    if len(nodes) != 1 or any(nodes[0].get(region) for region in regions):
        return "The compiled draft does not contain the single scoped operation."
    task = nodes[0]
    selected = f"{task.get('module')}.{task.get('action')}"
    if selected != scope["selectedBinding"] or task.get("semanticCapability") != scope["requiredCapability"]:
        return f"The compiler observed {selected} instead of the scoped implementation and operation."
    try:
        actual = {field: loads(value) for field, value in task["inputs"].items()}
    except (HostError, TypeError):
        return "The compiled operation contains a non-literal input."
    if canonical(actual) != canonical(scope["parameters"]):
        return "The compiled inputs differ from the operator's field-specific values."
    return None
