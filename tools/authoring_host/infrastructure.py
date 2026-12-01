"""Clarify the scope of an infrastructure request before choosing any module action."""
import json
import re

from .contracts import HostError, require

READY = "scope-ready"
BLOCKED = "implementation-unavailable"
TARGETS = {"jenkins": "jenkins", "jenkinsfile": "jenkins", "github actions": "github-actions",
           "github-actions": "github-actions", "tekton": "tekton", "portable": "portable"}
OPERATIONS = {"provision": "PROVISION", "deploy": "DEPLOY", "verify": "VERIFY", "maintain": "CLUSTER_MAINTENANCE"}
WORK = re.compile(r"(provision|deploy|verify) (?:the |a |an )?((?:(?:release|namespace|workload|service|database|network|bucket|certificate) )?"
                  r"[a-z0-9][a-z0-9._/-]{0,127})", re.I)


class InvalidScopeAnswer(HostError):
    """An operator can correct this answer without changing the saved session."""


def capture(source, target, request_target):
    named = {v for v in (source.get("orchestrationTarget"), target, request_target) if v is not None}
    require(len(named) <= 1, "The selected orchestration target conflicts with the original goal")
    selected = next(iter(named), None)
    require(selected is None or selected in set(TARGETS.values()) - {"portable"}, "Unknown infrastructure orchestration target")
    return {"clusterState": None, "clusterRole": None, "managedResource": None, "operation": None, **source, "orchestrationTarget": selected}


def _apply(scope, question, answer):
    if question.startswith("scope-input-"):
        field = question.removeprefix("scope-input-")
        value = answer.strip()
        require(bool(value) and len(value) <= 1000 and not any(ord(c) < 32 for c in value) and
                not value.startswith(("ref:", "expr:", "secret:", "$")), "Enter one literal text value for " + field)
        scope["parameters"][field] = value
        return
    text = " ".join(answer.split())
    if question == "scope-binding":
        require(text in scope["candidateBindings"], "Select one of the listed module actions")
        scope["selectedBinding"] = text
        return
    if question == "scope-target":
        target = TARGETS.get(text.lower())
        require(target is not None, "Select jenkins, github-actions, tekton or portable")
        scope["targetSelection"] = target
        scope["orchestrationTarget"] = None if target == "portable" else target
        return
    if question == "scope-cluster-role":
        if re.fullmatch(r"(?:create|provision)(?:(?: a| the)? (?:new )?cluster)?", text, re.I):
            require(scope["clusterState"] != "existing", "The source names an existing cluster; creation conflicts with that scope")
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
    if scope["clusterRole"] == "manage-existing":
        require(text.lower() in ("maintain", "verify"), "Choose 'maintain' or 'verify' for the existing cluster")
        scope["operation"] = text.lower()
        return
    work = WORK.fullmatch(text)
    require(work is not None, "Specify one operation and resource, such as 'deploy release ledger' or 'provision namespace finance'")
    scope.update(operation=work[1].lower(), managedResource=work[2])


def _decision(scope, bindings):
    cluster = scope["cluster"]
    tool = scope["implementation"]

    def ask(key, text):
        return "awaiting-user", {"id": key, "question": text}, None

    if scope["clusterRole"] is None:
        create = "" if scope["clusterState"] == "existing" else "'provision' to create it, "
        return ask("scope-cluster-role", f"What role does {cluster} have? Choose {create}'manage-existing' to change or inspect "
                   f"the cluster itself, 'reuse' for resources inside it, or 'runner' to run {tool} there. "
                   "For reuse or runner you can add the work, e.g. 'runner to provision database ledger'.")
    module = [row for row in bindings if row["uses"].partition(".")[0].casefold() == tool.casefold()]
    if not module:
        return BLOCKED, None, f"The installed module inventory contains no {tool} implementation."
    if scope["operation"] is None:
        if scope["clusterRole"] == "manage-existing":
            return ask("scope-work", f"What operation should {tool} perform on {cluster} itself? Enter 'maintain' or 'verify'.")
        location = f"inside {cluster}" if scope["clusterRole"] == "reuse" else f"while running on {cluster}"
        return ask("scope-work", f"What should {tool} do {location}, and to which resource? "
                   "Enter 'deploy', 'provision' or 'verify' followed by the resource name.")
    capability = scope["requiredCapability"] = OPERATIONS[scope["operation"]]
    scope["candidateBindings"] = sorted(row["uses"] for row in module if capability in row["capabilities"])
    if not scope["candidateBindings"]:
        return BLOCKED, None, f"No installed {tool} action implements {capability} for the requested resource."
    if scope["targetSelection"] is None:
        return ask("scope-target", "Which orchestration target should the draft use? Select jenkins, github-actions, tekton or portable.")
    if len(scope["candidateBindings"]) > 1 and not scope["selectedBinding"]:
        return ask("scope-binding", "Which installed action should implement this operation? " + ", ".join(scope["candidateBindings"]))
    selected = scope["selectedBinding"] or scope["candidateBindings"][0]
    scope["selectedBinding"] = selected
    binding = next(row for row in module if row["uses"] == selected)
    field, separator, literal = scope["managedResource"].partition(" ")
    if separator and binding["inputs"].get(field.lower()) == "text" and field.lower() not in binding["sensitiveInputs"]:
        scope["parameters"][field.lower()] = literal
    for field in sorted(binding["requiredInputs"]):
        if field in binding["sensitiveInputs"] or binding["inputs"].get(field) != "text":
            return BLOCKED, None, f"{selected} requires a {field} input outside this literal-text authoring scope."
        if field not in scope["parameters"]:
            return ask("scope-input-" + field, f"What exact value should {selected} use for its required '{field}' input? Enter the literal value only.")
    return READY, None, None


def assess(source, bindings, answers):
    scope = {**source, "executionEnvironment": source["cluster"] if source["clusterRole"] == "runner" else None,
             "workloadEnvironment": source["cluster"] if source["clusterRole"] == "reuse" else None,
             "candidateBindings": [], "requiredCapability": OPERATIONS.get(source["operation"]), "selectedBinding": None,
             "parameters": {}, "targetSelection": source.get("orchestrationTarget")}
    for item in answers:
        _, pending, _ = _decision(scope, bindings)
        require(pending and item["id"] == pending["id"], "Infrastructure answers do not match the outstanding decision")
        try:
            _apply(scope, pending["id"], item["answer"])
        except HostError as error:
            raise InvalidScopeAnswer(str(error)) from error
    status, pending, reason = _decision(scope, bindings)
    return dict(scope=scope, status=status, questions=[pending] if pending else [], reason=reason)


def candidate_mismatch(scope, plans):
    """Compare the compiler's observed task to the scoped module choice. Full request fidelity stays unassessed."""
    workflows = plans["workflows"]
    nodes = workflows[0]["canonicalPlan"]["nodes"] if len(workflows) == 1 else []
    if len(nodes) != 1 or nodes[0]["kind"] != "task":
        return "The compiled draft does not contain the single scoped operation."
    task = nodes[0]
    selected = f"{task.get('module')}.{task.get('action')}"
    if selected != scope["selectedBinding"] or task.get("semanticCapability") != OPERATIONS[scope["operation"]]:
        return f"The compiler observed {selected} instead of the scoped implementation and operation."
    try:
        actual = {field: json.loads(value) for field, value in task["inputs"].items()}
    except (ValueError, TypeError):
        return "The compiled operation contains a non-literal input."
    if actual != scope["parameters"]:
        return "The compiled inputs differ from the operator's field-specific values."
    return None
