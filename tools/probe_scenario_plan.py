# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise a restricted compiled plan against local, deterministic service models.

These experiments observe the plan's task calls and failure control. They never
execute provider commands, contact services or assert hosted adapter equivalence.
"""
import json
import re
from functools import partial

from authoring_host.presentation import workflow_operations
from authoring_host.contracts import HostError, canonical, digest, require


SIMULATED_BINDINGS = {("standard", "execute"), ("rest", "call"), ("git", "checkout"), ("helm", "template"),
                      ("notify", "send"), ("notify", "email"), ("jenkins", "test"), ("jenkins", "notify")}
# IntentToAstPlanner.semanticOperation uses distinct runtime names for these portable operations.
STANDARD_OPERATION_NAMES = {"RUN_COMMAND": "manual-runtime-action", "SYNC": "data-sync", "TRANSFORM": "data-transform"}
OUTPUT_REFERENCE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


class UnsupportedPlan(HostError):
    """The simulator cannot interpret this representation."""


class OperationFailure(Exception):
    """A failure from the simulated service which a candidate plan can handle."""


def source_arguments(workflow):
    return {step["id"]: step.get("params", {}) for step in workflow_operations(workflow)}


def template_parts(expression, source, visible):
    # The plan's compact text can render an escaped literal and a template identically.
    # Only a matching plain Intent parameter establishes that interpolation was authored.
    try:
        value = json.loads(expression)
    except (ValueError, TypeError):
        value = None
    if not isinstance(value, str) or value != source:
        raise UnsupportedPlan("Ambiguous plan template without a matching Intent string")
    parts = re.split(r"\$\{(" + OUTPUT_REFERENCE.pattern + r")\}", value)
    if len(parts) == 1 or any("${" in part or part.endswith("\\") for part in parts[:-1:2]) or "${" in parts[-1]:
        raise UnsupportedPlan("Unsupported plan template syntax or escaping")
    if any(ref.split(".", 1)[0] not in visible for ref in parts[1::2]):
        raise UnsupportedPlan("Plan template reads an operation output outside its lexical scope")
    return parts


def run_plan(plan, dispatch, *, source_workflow=None):
    templates = {}
    check_controls(plan["nodes"], sources=source_arguments(source_workflow or {}), templates=templates)
    completed = set()
    values = {}
    delayed = []
    fuel = 256

    def resolve(expression):
        root, *fields = expression.split(".")
        if root in values:
            value = values[root]
            for field in fields:
                require(isinstance(value, dict) and field in value, "Read from an unknown operation output")
                value = value[field]
            return value
        try:
            return json.loads(expression)
        except ValueError as error:
            raise UnsupportedPlan("Unsupported or unavailable plan input: " + expression) from error

    def argument(node, field, expression):
        parts = templates.get((node["id"], field))
        if parts is None:
            return resolve(expression)
        rendered = list(parts)
        for index in range(1, len(parts), 2):
            value = resolve(parts[index])
            if type(value) not in (str, int):
                raise UnsupportedPlan("Plan template requires a text or integer output")
            rendered[index] = str(value)
        return "".join(rendered)

    def protected(nodes, failure):
        # A failed attempt can affect a service, but its symbols cannot satisfy another attempt.
        nonlocal completed, values
        previous_ids, previous_values = completed.copy(), values.copy()
        try:
            execute(nodes, failure)
        except OperationFailure:
            completed, values = previous_ids, previous_values
            raise

    def execute(nodes, failure=None):
        nonlocal fuel, completed, values
        for node in nodes:
            fuel -= 1
            require(fuel >= 0, "Plan exceeds the simulation step limit")
            require(set(node["dependencies"]) <= completed, "Operation reached before its dependency")
            kind = node["kind"]
            if kind == "condition":
                predicate = resolve(node["condition"])
                require(type(predicate) is bool, "Condition requires a Boolean operation output")
                # Only the conditional node completes in the outer scope. Service effects remain observable.
                outer_ids, outer_values = completed, values
                completed, values = completed.copy(), values.copy()
                try:
                    execute(node["then"] if predicate else node["otherwise"], failure)
                finally:
                    completed, values = outer_ids, outer_values
            elif kind == "try":
                try:
                    protected(node["body"], failure)
                except OperationFailure as original:
                    try:
                        execute(node["errorHandler"], original)
                    except OperationFailure:
                        if node["errorHandler"][-1]["kind"] == "rethrow-caught-failure":
                            raise original
                        raise
            elif kind == "retry":
                maximum = node["max"]
                require(type(maximum) is int and 1 <= maximum <= 32 and node["backoff"] == "fixed",
                        "Unsupported retry policy")
                for attempt in range(maximum):
                    try:
                        protected(node["body"], failure)
                        break
                    except OperationFailure:
                        if attempt + 1 == maximum:
                            raise
                        delayed.append(node["delay"])
            elif kind == "rethrow-caught-failure":
                require(failure is not None, "Caught-failure transfer requires the original failure")
                raise failure
            elif kind == "approval":
                require(node["inputs"].get("mode") == "manual", "Expected a manual approval")
                dispatch(node, {})
            else:
                if kind not in ("task", "notification"):
                    raise UnsupportedPlan("Unsupported compiled node " + kind)
                inputs = {field: argument(node, field, expression) for field, expression in node["inputs"].items()}
                binding = node["module"], node["action"]
                if binding not in SIMULATED_BINDINGS:
                    raise UnsupportedPlan("No simulation for module action " + ".".join(binding))
                if binding == ("standard", "execute"):
                    capability = node.get("semanticCapability")
                    require(isinstance(capability, str) and capability, "Missing standard action capability")
                    name = capability.lower().replace("_", "-")
                    operation = STANDARD_OPERATION_NAMES.get(capability, name)
                    require(inputs.pop("capability", None) == name and inputs.pop("operation", None) == operation,
                            "Standard action disagrees with its semantic operation")
                    inputs.pop("description", None)
                    inputs.pop("flow", None)
                output = dispatch(node, inputs)
                for symbol in [node.get("resultName"), *node["outputs"]]:
                    if symbol:
                        values[symbol] = output
            completed.add(node["id"])

    try:
        execute(plan["nodes"])
    except OperationFailure as error:
        return str(error), delayed
    return "success", delayed


def archive(plan, run=run_plan):
    rows = []
    for identity in ("snapshot/2f97", "snapshot/c481", None):
        calls = []

        def dispatch(node, inputs):
            capability = node["semanticCapability"]
            calls.append(capability)
            if capability == "BACKUP":
                require(inputs == {"subject": "ledger", "destination": "archive-store", "retention": "7d"},
                        "Incorrect backup scope or options")
                if identity is None:
                    raise OperationFailure("backup-failed")
                return identity
            require(capability == "VERIFY" and identity is not None and
                    list(inputs.values()) == [identity] and set(inputs) <= {"target", "resource", "subject"},
                    "Verification did not read this run's backup identity")

        status, _ = run(plan, dispatch)
        require(calls == (["BACKUP", "VERIFY"] if identity else ["BACKUP"]) and
                status == ("success" if identity else "backup-failed"), "Incorrect backup failure path")
        rows.append(dict(backupIdentity=identity, operations=calls, status=status))
    return rows


def readiness(plan, run=run_plan):
    rows = []
    for failures in (0, 1, 2, 3):
        attempts, recipients = [], []

        def dispatch(node, inputs):
            if node["semanticCapability"] == "VERIFY":
                target = [inputs.get(k) for k in ("subject", "resource", "target") if k in inputs]
                require(target == ["worker-b"] and inputs.get("criteria") == "ready", "Incorrect readiness resource")
                attempts.append(target[0])
                if len(attempts) <= failures:
                    raise OperationFailure("worker-not-ready")
            else:
                require(node["semanticCapability"] == "NOTIFY" and inputs.get("to") == "worker-b-failure" and
                        not inputs.get("channel"), "Notification requires the requested recipient")
                recipients.append(inputs["to"])

        status, delays = run(plan, dispatch)
        require(len(attempts) == min(failures + 1, 3) and delays == ["5s"] * min(failures, 2) and
                recipients == (["worker-b-failure"] if failures == 3 else []) and
                status == ("worker-not-ready" if failures == 3 else "success"), "Wrong retry, recipient or failure outcome")
        rows.append(dict(initialFailures=failures, attempts=len(attempts), delays=delays, recipients=recipients, status=status))
    return rows


def independent_readiness(plan, run=run_plan):
    policies = {"relay-east": (2, "2s", "east-duty"), "relay-west": (3, "7s", "west-duty")}
    rows = []
    # Exercise each failure independently, one short transient per relay and both exhausted.
    for initial_failures in ((0, 0), (1, 0), (0, 2), (2, 0), (0, 3), (2, 3)):
        failures = dict(zip(policies, initial_failures))
        attempts = dict.fromkeys(policies, 0)
        events = []

        def dispatch(node, inputs):
            cap = node["semanticCapability"]
            if cap == "VERIFY":
                resource = [inputs[field] for field in ("resource", "subject", "target") if field in inputs]
                require(len(resource) == 1 and resource[0] in policies and inputs.get("criteria") == "ready",
                        "Incorrect independent readiness resource")
                relay = resource[0]
                events.append(("check", relay))
                attempts[relay] += 1
                if attempts[relay] <= failures[relay]:
                    raise OperationFailure("not-ready-" + relay)
            else:
                require(cap == "NOTIFY" and inputs.get("to") in ("east-duty", "west-duty") and not inputs.get("channel"),
                        "Incorrect independent readiness recipient")
                events.append(("notify", inputs["to"]))

        status, delays = run(plan, dispatch)
        expected_events, expected_delays = [], []
        for relay, (maximum, delay, recipient) in policies.items():
            expected_events += [("check", relay)] * min(maximum, failures[relay] + 1)
            expected_delays += [delay] * min(maximum - 1, failures[relay])
            if failures[relay] >= maximum:
                expected_events.append(("notify", recipient))
        require(events == expected_events and delays == expected_delays and status == "success",
                "Wrong per-resource retry, notification or recovery outcome")
        rows.append(dict(initialFailures=failures, events=events, delays=delays, status=status))
    return rows


def recovery(plan, run=run_plan):
    stages = ["BACKUP", "APPROVE", "RESTORE", "VERIFY"]
    rows = []
    for identity, failed in (("recovery/f918", None), ("recovery/e310", None),
                             ("recovery/bd70", "BACKUP"), ("recovery/9ea2", "APPROVE"),
                             ("recovery/73ae", "RESTORE"), ("recovery/04e6", "VERIFY")):
        calls, restored = [], []

        def dispatch(node, inputs):
            cap = "APPROVE" if node["kind"] == "approval" else node["semanticCapability"]
            calls.append(cap)
            if cap == "BACKUP":
                require(inputs == {"subject": "orders-production", "destination": "retained-vault", "retention": "P30D"},
                        "Incorrect recovery backup")
            elif cap == "RESTORE":
                require(inputs == {"subject": "orders-rehearsal", "recoveryPoint": identity},
                        "Restore targeted another database or a different backup")
            elif cap == "VERIFY":
                targets = [inputs[k] for k in ("target", "resource", "subject") if k in inputs]
                require(targets == ["orders-rehearsal"] and restored == ["orders-rehearsal"] and
                        inputs.get("criteria") == "restored/" + identity and
                        set(inputs) <= {"target", "resource", "subject", "criteria"},
                        "Verification did not inspect the restored database")
            else:
                require(cap == "APPROVE", "Unexpected recovery operation")
            if cap == failed:
                raise OperationFailure("failed-" + failed)
            if cap == "RESTORE":
                restored.append(inputs["subject"])
                return "restored/" + identity
            return identity if cap == "BACKUP" else None

        status, _ = run(plan, dispatch)
        expected = stages[:stages.index(failed) + 1] if failed else stages
        require(calls == expected and status == ("failed-" + failed if failed else "success"), "Incorrect recovery failure path")
        rows.append(dict(backupIdentity=identity, failed=failed, operations=calls, restored=restored, status=status))
    return rows


def helm_regression(plan, run=run_plan):
    stages = ["CHECKOUT", "TRANSFORM", "TEST"]
    require(len(plan["triggers"]) == 1 and plan["triggers"][0]["type"].lower() == "manual" and
            not plan["triggers"][0]["params"], "Regression must have a manual trigger")
    rows = []
    for revision, fault in (("e4578f", None), ("c61c6d", None), ("a16bf0", "CHECKOUT"),
                            ("2296aa", "TRANSFORM"), ("931bc4", "TEST")):
        calls, alerts = [], []
        workspace = {}
        manifest = f"kind: ConfigMap\nmetadata:\n  name: gateway-{revision}\n"

        def dispatch(node, inputs):
            cap = node["semanticCapability"]
            calls.append(cap)
            if cap == "CHECKOUT":
                require((node["module"], node["action"]) == ("git", "checkout") and inputs["url"] ==
                        "https://github.com/horistum-example/infra-charts.git" and inputs["branch"] == "release/harbor",
                        "Incorrect chart source or revision")
            elif cap == "TRANSFORM":
                require((node["module"], node["action"]) == ("helm", "template") and
                        inputs == {"chart": "charts/gateway", "values": "env/pilot.yaml"} and
                        workspace.get("revision") == revision, "Render did not consume the requested chart and values in the checkout")
            elif cap == "TEST":
                require(inputs.get("suite") == "gateway-smoke" and inputs.get("target") == manifest,
                        "Regression suite did not consume this render's manifest text")
            elif cap == "NOTIFY":
                require(inputs.get("channel") == "helm-maintainers" and not inputs.get("to"),
                        "Incorrect Helm failure notification destination")
                alerts.append(inputs["channel"])
            else:
                raise HostError("Unexpected operation in Helm regression: " + str(cap))
            if cap == fault:
                raise OperationFailure("failed-" + cap)
            if cap == "CHECKOUT":
                workspace["revision"] = revision
                return {"ok": True, "path": "workspace"}
            if cap == "TRANSFORM":
                return {"ok": True, "code": 0, "text": manifest}

        status, _ = run(plan, dispatch)
        expected = stages[:stages.index(fault) + 1] + ["NOTIFY"] if fault else stages
        require(calls == expected and alerts == (["helm-maintainers"] if fault else []) and
                status == ("failed-" + fault if fault else "success"), "Incorrect Helm failure path or result")
        rows.append(dict(revision=revision, failed=fault, operations=calls, recipients=alerts, status=status))
    return rows


def repositories(plan, run=run_plan):
    pulls = {"atlas-config": "17", "boreal-config": "24"}
    rows = []
    for failed_repo, fault in [(None, None)] + [(repo, fault) for repo in pulls for fault in ("timeout", "validation", "merge")]:
        traces = {repo: [] for repo in pulls}
        merged, deleted = set(), set()
        reports = {}

        def dispatch(node, inputs):
            if node["semanticCapability"] == "NOTIFY":
                require(inputs.get("to") == "config-ops" and not inputs.get("channel"), "Incorrect report recipient")
                repo, _, result = inputs.get("subject", "").partition(" ")
                require(repo in pulls and repo not in reports and result in ("success", "failure"), "Incorrect repository report")
                reports[repo] = result
                traces[repo].append("report")
                return
            require(node["semanticCapability"] == "CALL_API" and (node["module"], node["action"]) == ("rest", "call")
                    and set(inputs) == {"method", "path", "baseUrl"}, "Unexpected repository service action or input")
            require(inputs["baseUrl"] == "https://maintenance.example.test",
                    "Repository actions must address the requested repository service")
            match = re.fullmatch(r"/repos/([^/]+)/(.+)", inputs["path"])
            require(match and match[1] in pulls, "Unknown repository service path")
            repo, path = match.groups()
            pr = pulls[repo]
            routes = {("GET", f"pulls/{pr}/validation?timeout=600"): "validate",
                      ("PUT", f"pulls/{pr}/merge"): "merge", ("DELETE", "branches/values-update"): "delete"}
            operation = routes.get((inputs["method"], path))
            require(operation is not None, "Incorrect method, deadline, PR or branch")
            traces[repo].append(operation)
            if repo == failed_repo and ((operation == "validate" and fault in ("timeout", "validation")) or operation == fault):
                raise OperationFailure(fault)
            if operation == "merge":
                merged.add(repo)
            if operation == "delete":
                deleted.add(repo)

        status, _ = run(plan, dispatch)
        good = set(pulls) - {failed_repo}
        require(status == "success" and merged == deleted == good, "Incorrect merge or branch deletion effects")
        for repo in pulls:
            expected = ["validate", "merge", "delete", "report"] if repo in good else (
                ["validate", "merge", "report"] if fault == "merge" else ["validate", "report"])
            require(traces[repo] == expected and reports.get(repo) == ("success" if repo in good else "failure"),
                    "Incorrect call sequence, failure isolation or report for " + repo)
        rows.append(dict(failedRepository=failed_repo, fault=fault, merged=sorted(merged), deleted=sorted(deleted), reports=reports))
    return rows


PROBES = {"readiness": readiness, "independent-readiness": independent_readiness, "backup-handle": archive, "repository-validation": repositories,
          "recovery-rehearsal": recovery, "helm-regression": helm_regression}


def _check_arm_scope(node, visible, ids):
    if not set(node.get("dependencies", [])) <= ids:
        raise UnsupportedPlan("Condition arm uses a dependency outside its lexical scope")
    if node["kind"] not in ("task", "notification"):
        return
    for expression in node.get("inputs", {}).values():
        if isinstance(expression, str) and OUTPUT_REFERENCE.fullmatch(expression) and expression.split(".", 1)[0] in visible:
            continue
        try:
            json.loads(expression)
        except (ValueError, TypeError):
            raise UnsupportedPlan("Condition arm uses an unsupported or unavailable plan input") from None


def check_controls(nodes, visible_outputs=(), visible_ids=(), *, in_arm=False, sources=None, templates=None,
                   local_handler=False):
    regions = {"body", "errorHandler", "then", "otherwise", "branches", "cases", "errorCase", "defaultSteps"}
    visible, ids = set(visible_outputs), set(visible_ids)
    for index, node in enumerate(nodes):
        kind = node["kind"]
        if kind not in {"task", "notification", "approval", "try", "retry", "rethrow-caught-failure", "condition"}:
            raise UnsupportedPlan("Unsupported compiled node " + kind)
        if kind == "rethrow-caught-failure" and (
                not local_handler or index != len(nodes) - 1 or index == 0 or node.get("detail") is not None
                or any(node.get(key) for key in ("inputs", "outputs", "module", "action", "resultName"))):
            raise UnsupportedPlan("Caught-failure transfer is valid only at the end of its local handler")
        if kind in {"task", "notification"} and (node.get("module"), node.get("action")) not in SIMULATED_BINDINGS:
            raise UnsupportedPlan("Unsupported compiled service binding")
        for field, expression in node.get("inputs", {}).items():
            if isinstance(expression, str) and "${" in expression:
                source = (sources or {}).get(node.get("sourceId"), {}).get(field)
                parts = template_parts(expression, source, visible)
                if templates is not None:
                    templates[node["id"], field] = parts
        if in_arm:
            _check_arm_scope(node, visible, ids)
        if kind == "approval" and node["inputs"].get("mode") != "manual":
            raise UnsupportedPlan("Unsupported approval mode")
        if kind == "retry" and (type(node["max"]) is not int or not 1 <= node["max"] <= 32 or
                                node["backoff"] != "fixed" or not re.fullmatch(r"[0-9]+s", node["delay"] or "")):
            raise UnsupportedPlan("Unsupported retry policy")
        if kind == "try" and not node["body"]:
            # Graph projection appends this sentinel for workflow-wide failure handlers.
            # A sequential interpreter would skip its handler on both success and failure.
            raise UnsupportedPlan("Unsupported workflow-wide or empty failure region")
        condition = node.get("condition")
        if kind == "condition":
            if (not isinstance(condition, str) or not OUTPUT_REFERENCE.fullmatch(condition)
                    or condition.split(".", 1)[0] in ("true", "false", "null")
                    or any(not isinstance(node.get(arm), list) for arm in ("then", "otherwise"))
                    or node.get("inputs") or node.get("outputs") or node.get("resultName")):
                raise UnsupportedPlan("Expected a direct Boolean operation output reference and explicit condition arms")
            if condition.split(".", 1)[0] not in visible:
                raise UnsupportedPlan("Condition references an output outside its lexical scope")
        children = {"condition": ("then", "otherwise"), "try": ("body", "errorHandler"), "retry": ("body",)}.get(kind, ())
        if any(node.get(region) for region in regions.difference(children)) or (kind != "condition" and condition) or node.get("targetHints"):
            raise UnsupportedPlan("Unsupported control on compiled " + kind)
        for field in children:
            check_controls(node[field], visible, ids, in_arm=in_arm or kind == "condition", sources=sources,
                           templates=templates, local_handler=kind == "try" and field == "errorHandler")
        if kind in ("task", "notification"):
            visible.update(node.get("outputs", []))
            if node.get("resultName"):
                visible.add(node["resultName"])
        if node.get("id"):
            ids.add(node["id"])


def probe(plans, name, intent=None):
    require(name in PROBES, "Unknown plan probe")
    if len(plans["workflows"]) != 1:
        raise UnsupportedPlan("Probe requires one workflow")
    workflow = plans["workflows"][0]
    plan = workflow["canonicalPlan"]
    if workflow["failurePolicy"] != {"disposition": "PROPAGATE"}:
        raise UnsupportedPlan("Unsupported workflow-wide failure policy")
    if plan["inputs"] or (name != "helm-regression" and plan["triggers"]) or plan["controlRequirements"] or (
            plan["controlDecision"]["status"] != "ALLOWED") or plan["targetHints"]:
        raise UnsupportedPlan("Unsupported workflow inputs, trigger, control policy or target hints")
    source = next((w for w in (intent or {}).get("workflows", []) if w["name"] == workflow["workflowName"]), None)
    run = partial(run_plan, source_workflow=source)
    return {"mode": "compiled-plan-simulation", "planSha256": digest(canonical(plan)), "worlds": PROBES[name](plan, run)}
