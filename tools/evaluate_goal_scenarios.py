# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Measure fresh flow-author sessions against independent scenario properties."""
import argparse
from collections import Counter
from contextlib import nullcontext
import copy
import fcntl
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

from authoring_host.contracts import validate_goal_context, HostError, canonical, digest, integer, keys, loads, read, require, validate_config
from authoring_host.presentation import workflow_operations
from authoring_host.transport import read_capability_catalog
from probe_outcome import RuntimeMismatch
from probe_scenario_plan import PROBES, UnsupportedPlan, probe as probe_plan


class ScenarioTrial(NamedTuple):
    name: str
    criteria: dict
    target: str | None
    worlds: str | None
    declared: dict | None
    plan_probe: str | None
    allowed_parameters: dict
    clarification: dict | None = None
    native_probe: str | None = None


def scenario_trials(portfolio, catalog):
    """Expand equivalent prompts without giving the model the scorecard or expected artifacts."""
    keys(portfolio, ("formatVersion", "scenarios"), ("parameterAliases",))
    require(type(portfolio["formatVersion"]) is int and portfolio["formatVersion"] == 1, "Unsupported scenario portfolio")
    scenarios = portfolio["scenarios"]
    require(isinstance(scenarios, list) and 1 <= len(scenarios) <= 64, "Expected 1 to 64 scenarios")
    aliases = portfolio.get("parameterAliases", {})
    require(isinstance(aliases, dict) and aliases.keys() <= catalog, "Unknown capability in parameter alternatives")
    for fields in aliases.values():
        require(isinstance(fields, dict) and fields, "Missing parameter alternatives")
        spellings = []
        for field, alternatives in fields.items():
            require(isinstance(alternatives, list) and alternatives and
                    all(isinstance(k, str) and k for k in [field, *alternatives]), "Invalid parameter alternatives")
            spellings.extend([field, *alternatives])
        require(len(spellings) == len(set(spellings)), "Overlapping parameter alternatives")
    identifiers = set()
    for case in scenarios:
        keys(case, ("id", "goals"), ("expectedClarification", "checks", "counts", "declaredCounts",
                                      "allowedCapabilities", "target", "checkoutWorlds", "planProbe", "allowedParameters",
                                      "context", "nativeProbe"))
        name = case["id"]
        require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", name) and name not in identifiers,
                "Invalid or duplicate scenario ID")
        identifiers.add(name)
        goals = case["goals"]
        context = case.get("context", {})
        require(isinstance(context, dict), "Scenario public context must be an object")
        native_probe = case.get("nativeProbe")
        if native_probe is not None:
            require(native_probe == "jenkins-helm-regression" and case.get("target") == "jenkins",
                    "Unknown or incompatible native scenario probe")
        require(isinstance(goals, list) and 1 <= len(goals) <= 16 and
                all(isinstance(g, str) and g.strip() for g in goals) and len(set(goals)) == len(goals),
                "Provide distinct, nonempty formulations")
        if "expectedClarification" in case:
            keys(case, ("id", "goals", "expectedClarification"))
            decision = case["expectedClarification"]
            keys(decision, ("capability", "diagnostic"))
            require(isinstance(decision["capability"], str) and decision["capability"] in catalog and
                    isinstance(decision["diagnostic"], str) and re.fullmatch(r"[A-Z][A-Z0-9_]+", decision["diagnostic"]),
                    "Invalid clarification contract")
            for index, goal in enumerate(goals, 1):
                request = dict(userText=goal, context={}, mode="DRAFT")
                yield ScenarioTrial(f"{name}-{index}", {"request": request}, None, None, None, None, {}, decision)
            continue
        require("checks" in case, "Missing scenario properties")
        require(len(case.keys() & {"counts", "declaredCounts", "allowedCapabilities"}) == 1,
                "Select runtime counts, declared counts or allowed capabilities")
        worlds = case.get("checkoutWorlds")
        plan_probe = case.get("planProbe")
        if "planProbe" in case:
            require(isinstance(plan_probe, str) and plan_probe in PROBES, "Unknown compiled plan probe")
        if "checkoutWorlds" in case:
            require(case.get("target") == "github-actions" and isinstance(worlds, str) and
                    re.fullmatch(r"[A-Za-z0-9_-]+\.json", worlds), "Invalid checkout worlds file")
        if "target" in case:
            require(isinstance(case["target"], str) and case["target"].strip(), "Invalid scenario target")
        counts, checks = case.get("counts", case.get("declaredCounts")), case["checks"]
        allowed = case.get("allowedCapabilities")
        if allowed is not None:
            require(plan_probe and isinstance(allowed, list) and allowed and all(isinstance(cap, str) for cap in allowed)
                    and len(allowed) == len(set(allowed)) and set(allowed) <= catalog, "Invalid plan probe capability inventory")
        else:
            require(isinstance(counts, dict) and counts and counts.keys() <= catalog, "Unknown or empty operation inventory")
        parameters = case.get("allowedParameters", {})
        require(isinstance(parameters, dict) and parameters.keys() <= set(allowed or counts),
                "Parameter policy must refer to an operation in the scenario")
        for fields in parameters.values():
            require(isinstance(fields, list) and all(isinstance(field, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", field)
                        for field in fields) and len(fields) == len(set(fields)), "Invalid allowed parameter names")
        require(isinstance(checks, dict) and (checks or plan_probe), "Missing scenario properties")
        rules = {}
        for cap in sorted(catalog):
            if allowed is not None and cap in allowed:
                continue  # The service probes verify effects, permitting equivalent operation placement.
            if counts is not None and cap in counts:
                integer(counts[cap], 1, 256)
                if "declaredCounts" in case:
                    continue
                rule = dict(kind="capability-count", selector=dict(capability=cap), minimum=counts[cap], maximum=counts[cap])
            else:
                rule = dict(kind="forbid-capability", capability=cap)
            rules["scope-" + cap.lower().replace("_", "-")] = rule
        require(not rules.keys() & checks.keys() and len(rules) + len(checks) <= 256, "Invalid property inventory")
        rules.update(checks)
        version = 4
        if any("evaluationScope" in rule or "evaluationScope" in rule.get("check", {}) for rule in rules.values()):
            version = 5
        if any(rule["kind"] == "trigger-kinds" or "producerPath" in rule for rule in rules.values()):
            version = 8
        for index, goal in enumerate(goals, 1):
            request = dict(userText=goal, context=context, mode="DRAFT")
            criteria = dict(formatVersion=version, request=request, origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                            reviewerId="scenario-reviewer", requirements=[
                                dict(id=key, sourceQuote=goal, check=value) for key, value in rules.items()])
            yield ScenarioTrial(f"{name}-{index}", criteria, case.get("target"), worlds, case.get("declaredCounts"),
                                plan_probe, parameters, native_probe=native_probe)


def cases(portfolio, catalog, *, include_probes=False):
    """Expose the original tuple interface for standalone scenario probes."""
    for case in scenario_trials(portfolio, catalog):
        yield case[:6 if include_probes else 5]


def unexpected_parameters(intent, allowed, aliases):
    permitted = {cap: {spelling for field in fields for spelling in [field, *aliases.get(cap, {}).get(field, [])]}
                 for cap, fields in allowed.items()}
    for workflow in intent["workflows"]:
        for operation in workflow_operations(workflow):
            cap = operation["capability"]
            if cap in permitted:
                for field in sorted(operation.get("params", {}).keys() - permitted[cap]):
                    yield dict(workflow=workflow["name"], step=operation["id"], capability=cap, parameter=field)


def call(author, *arguments):
    # The authoring host enforces the configured timeout and terminates the provider's process group.
    result = subprocess.run([author, *map(str, arguments)], capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def compiled_operations(plans):
    """Read concrete operation occurrences from the compiler, including protected and handler paths."""
    def visit(nodes):
        for node in nodes:
            capability = node.get("semanticCapability")
            if capability or node["kind"] == "approval":
                yield capability or "APPROVE", node["inputs"]
            elif node.get("module") or node.get("action"):
                raise HostError("Cannot identify a compiled operation")
            for key in ("body", "errorHandler", "then", "otherwise", "errorCase", "defaultSteps"):
                yield from visit(node[key])
            for group in (*node["cases"], *node["branches"]):
                yield from visit(group["steps"])

    for workflow in plans["workflows"]:
        yield from visit(workflow["canonicalPlan"]["nodes"])


def bind_parameter_names(criteria, aliases, operations):
    """Select only a spelling. Expected values, selectors and obligations remain reviewer-owned."""
    criteria = copy.deepcopy(criteria)
    ambiguous = set()

    def spelling(capability, name):
        alternatives = aliases.get(capability, {}).get(name)
        if not alternatives:
            return name
        candidates = [{name, *alternatives}.intersection(inputs) for cap, inputs in operations if cap == capability]
        if not candidates or not any(candidates):
            return name  # The compiler will report a missing operand or operation.
        names = set.union(*candidates)
        if len(names) != 1 or any(len(fields) != 1 for fields in candidates):
            ambiguous.add(capability + "." + name)
            return name
        return names.pop()

    def visit(check):
        if isinstance(check, list):
            for item in check:
                visit(item)
        elif isinstance(check, dict):
            if check.get("kind") == "literal-parameter":
                check["parameter"] = spelling(check["selector"]["capability"], check["parameter"])
            if check.get("kind") == "value-from":
                check["parameter"] = spelling(check["consumer"]["capability"], check["parameter"])
            if "capability" in check and isinstance(check.get("parameters"), dict):
                check["parameters"] = {spelling(check["capability"], key): value for key, value in check["parameters"].items()}
            for value in check.values():
                visit(value)

    for requirement in criteria["requirements"]:
        visit(requirement["check"])
    return criteria, sorted(ambiguous)


def trial(author, root, config, criteria, target, worlds=None, action_dir=None, declared=None, saved=None,
          aliases=None, plan_probe=None, allowed_parameters=None, clarification=None, native_probe=None):
    root.mkdir()
    session = saved if saved is not None else root / "session"
    state_file = session / "state.json"
    if saved is None:
        request = criteria["request"]
        if request.get("context"):
            request_file = root / "request.json"
            request_file.write_bytes(canonical(request))
            process = call(author, "plan", "--request", request_file, "--config", config, "--out", session)
        else:
            process = call(author, "plan", request["userText"], "--config", config, "--out", session)
        if process[0] not in (0, 3, 4):
            return dict(status="author-error", detail=process[2].strip(), exitCode=process[0])
    if not state_file.is_file():
        return dict(status="session-missing")
    # Keep a single attempt selected through independent review and export. A
    # read-only archive can omit the lock, so also compare its original ledger.
    lock = session / "lock"
    with (lock.open("rb") if lock.exists() else nullcontext()) as stream:
        if stream is not None:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return dict(status="session-busy")
        captured = read(state_file)
        if saved is not None:
            process = call(author, "status", "--run", session)
        result = _assess(author, root, session, process, criteria, target, worlds, action_dir, declared, saved,
                         aliases, plan_probe, allowed_parameters, loads(captured), clarification, native_probe)
        if read(state_file) != captured:
            return dict(status="session-changed")
        return result


def verified_clarification(proposed, ledger, catalog, expected):
    """A negative trial needs the specific compiler block and the corresponding public decision."""
    if proposed.get("status") != "awaiting-user" or proposed.get("planFile") or proposed.get("proposalFile"):
        return False
    questions = proposed.get("questions", [])
    registered = {q for op in catalog if op["capability"] == expected["capability"]
                  for q in op.get("requiredDesignQuestions", [])}
    if len(questions) != 1 or questions[0].get("question") not in registered:
        return False
    reviews = [attempt["review"] for attempt in ledger["attempts"] if "review" in attempt]
    return bool(reviews) and all(
        review.get("semanticAcceptance") == "rejected" and review.get("renderAuthorized") is False and
        review.get("targetDisposition") == "withheld" and
        {d["code"] for d in review.get("diagnostics", []) if d.get("severity") == "ERROR"} == {expected["diagnostic"]}
        for review in reviews)


def _assess(author, root, session, process, criteria, target, worlds, action_dir, declared, saved, aliases, plan_probe,
            allowed_parameters, ledger, clarification, native_probe=None):
    code, stdout, stderr = process
    if code not in (0, 3, 4):
        return dict(status="author-error", detail=stderr.strip(), exitCode=code)
    proposed = json.loads(stdout)
    if canonical(loads(read(session / "request.json"))) != canonical(criteria["request"]):
        return dict(status="request-mismatch")
    if saved is not None and proposed.get("evidenceKind") != "live":
        return dict(status="no-live-author-evidence")
    revisions = len(ledger.get("reviewerRevisions", []))
    assistance = {"reviewerRevisions": revisions, "answeredDecisions": len(ledger.get("answers", [])) - revisions}
    assistance = {key: value for key, value in assistance.items() if value}
    if assistance:
        return dict(status="reviewer-assisted", **assistance)
    row = dict(status=proposed["status"], provider=proposed.get("provider"), reason=proposed.get("reason") or proposed.get("failure"),
               questions=proposed.get("questions", []))
    for field in ("providerReturnCode", "failurePhase"):
        if field in proposed:
            row[field] = proposed[field]
    if ledger.get("status", proposed["status"]) != proposed["status"]:
        return dict(status="session-changed")
    if clarification is not None:
        catalog = loads(read(session / "contracts.json"))["capabilityCatalog"]
        verified = verified_clarification(proposed, ledger, catalog, clarification)
        return dict(row, status="clarification-verified" if verified else "clarification-mismatch",
                    sessionStatus=proposed["status"], expectedDiagnostic=clarification["diagnostic"])
    # A compiler-admitted draft can still require a decision. A second review
    # must not turn a pending question into a completed plan or a different miss.
    if proposed["status"] == "awaiting-user" or not proposed.get("proposalFile"):
        return row
    proposal_bytes = read(proposed["proposalFile"])
    proposal_sha = digest(proposal_bytes)
    plan_bytes = read(proposed["planFile"])
    plans = loads(plan_bytes)
    operations = list(compiled_operations(plans))
    criteria, ambiguous = bind_parameter_names(criteria, aliases or {}, operations)
    private = root / "requirements.json"
    criteria_bytes = canonical(criteria)
    private.write_bytes(criteria_bytes)
    code, stdout, stderr = call(author, "check", "--run", session, "--requirements", private, "--json")
    if not stdout or code == 2:
        return dict(row, status="review-error", detail=stderr.strip() or stdout.strip())
    review = json.loads(stdout)
    if review.get("graphDigest") != proposed.get("graphDigest") or review.get("proposalSha256") != proposal_sha:
        return dict(row, status="session-changed")
    (root / "review.json").write_bytes(canonical(review))
    if review.get("requirementsSha256") != digest(criteria_bytes):
        return dict(row, status="review-error", detail="The compiler reviewed different scenario requirements")
    plan_sha = digest(plan_bytes)
    if review.get("planSetSha256") != plan_sha:
        return dict(row, status="plan-not-reproduced", savedPlanSetSha256=plan_sha,
                    reviewedPlanSetSha256=review.get("planSetSha256"))
    if type(review.get("exitCode")) is not int or review["exitCode"] != code:
        return dict(row, status="review-error", detail="The review receipt and process status disagree")
    intent = loads(proposal_bytes)["response"]["normalizedIntent"] if allowed_parameters or plan_probe else None
    assessment, observation = assess_plan(review, plans, operations, intent=intent, declared=declared,
                                          aliases=aliases or {}, allowed_parameters=allowed_parameters,
                                          ambiguous=ambiguous, plan_probe=plan_probe)
    row.update(assessment)
    if observation is not None:
        (root / "plan-outcomes.json").write_bytes(canonical(observation))
    if not target or row["status"] not in ("plan-verified", "plan-simulated"):
        return row
    destination = root / "export"
    code, stdout, stderr = call(author, "export", "--run", session, "--target", target, "--requirements", private, "--out", destination)
    (root / "export.log").write_text(stdout + stderr)
    if code:
        return dict(row, status="export-withheld", exitCode=code)
    artifact, = destination.iterdir()
    content = artifact.read_bytes()
    row.update(status="exported", artifact=str(artifact.relative_to(root)), artifactSha256=digest(content))
    if worlds is not None or native_probe:
        return native_result(row, root, content, action_dir, worlds)
    if plan_probe:
        return dict(row, status="runtime-unverified",
                    reason=f"Compiled-plan simulation passed. No native {target} probe verified this exported workflow.")
    return row


def native_result(row, root, content, action_dir, worlds):
    """A missing runtime or unverifiable observation cannot lower a provider's score."""
    try:
        require(row["artifactSha256"] == digest(content), "Native trial export changed")
        if worlds is not None:
            from probe_checkout_output import probe
            require(action_dir, "No local checkout action supplied")
            observation = probe(content, action_dir, worlds)
            status = "checkout-verified"
        else:
            from probe_jenkins_output import probe
            observation = probe(content, root / "native-runtime")
            status = "native-verified"
        require(observation["artifactSha256"] == row["artifactSha256"] and isinstance(observation["worlds"], list)
                and observation["worlds"], "Native export mismatch")
        (root / "outcomes.json").write_bytes(canonical(observation))
        return dict(row, status=status, worlds=observation["worlds"])
    except RuntimeMismatch as error:
        return dict(row, status="runtime-failed", runtimeMismatch=True, reason=str(error))
    except Exception as error:  # Fail closed at the native probe boundary.
        return dict(row, status="runtime-unavailable", reason=str(error))


def assess_plan(review, plans, operations, *, intent, declared, aliases, allowed_parameters, ambiguous, plan_probe):
    """Derive the same plan decision from in-memory facts during evaluation and receipt verification."""
    row = dict(status="properties-failed", planSetSha256=review["planSetSha256"], graphDigest=review["graphDigest"],
               proposalSha256=review["proposalSha256"], requirementsSha256=review["requirementsSha256"],
               unmet=[r["id"] for r in review["requirements"] if r["state"] != "SATISFIED"])
    if "sourceGoalState" in review:
        row["sourceGoalState"] = review["sourceGoalState"]
        if review["sourceGoalState"] != "REQUIREMENTS_SATISFIED":
            source_ids = review.get("unmetSourceRequirements") or [review["sourceGoalState"]]
            row["unmet"].extend("source:" + name for name in source_ids)
    row["unmet"].extend("ambiguous-operand:" + field for field in ambiguous)
    if allowed_parameters:
        extra = list(unexpected_parameters(intent, allowed_parameters, aliases or {}))
        if extra:
            row["unexpectedParameters"] = extra
            row["unmet"].extend(sorted({f"unexpected-parameter:{x['capability']}.{x['parameter']}" for x in extra}))
    if declared is not None:
        row["declaredOperations"] = dict(Counter(cap for cap, _ in operations))
        if row["declaredOperations"] != declared:
            row["unmet"].append("declared-operation-counts")
    if row["unmet"] or review["exitCode"] or review["state"] != "REQUIREMENTS_SATISFIED":
        return row, None
    if any(item["severity"] in ("HIGH", "REQUIRED") for item in review["reviewItems"]):
        return dict(row, status="review-required"), None
    if plan_probe:
        try:
            observation = probe_plan(plans, plan_probe, intent)
        except UnsupportedPlan as error:
            return dict(row, status="plan-simulation-unsupported", reason=str(error)), None
        except HostError as error:
            return dict(row, status="plan-outcomes-failed", reason=str(error)), None
        return dict(row, status="plan-simulated", simulatedWorlds=len(observation["worlds"])), observation
    return dict(row, status="plan-verified"), None


def shard_trials(trials, shard):
    if not shard:
        return trials
    match = re.fullmatch(r"([1-9][0-9]*)/([1-9][0-9]*)", shard)
    require(match is not None, "Use a one-based trial shard such as 1/3")
    index, count = map(int, match.groups())
    require(1 <= index <= count <= len(trials), "Each selected trial shard must be nonempty")
    return trials[index - 1::count]


def select_trials(trials, requested):
    if not requested:
        return trials
    selected = set(requested)
    unknown = selected.difference(case[0] for case in trials)
    require(not unknown, "Unknown scenario trial: " + ", ".join(sorted(unknown)))
    require(len(selected) == len(requested), "Duplicate scenario trial selection")
    return [case for case in trials if case[0] in selected]


def evaluate(args):
    author = args.author.resolve()
    compiler = str(author.with_name("flow-core"))
    catalog = {row["capability"]: set(row["requiredParams"]) | set(row["optionalParams"])
               for row in read_capability_catalog([compiler], 120)}
    portfolio_data = read(args.portfolio)
    portfolio = loads(portfolio_data)
    portfolio_trials = list(scenario_trials(portfolio, catalog.keys()))
    trials = shard_trials(select_trials(portfolio_trials, args.trial), args.shard)
    for capability, fields in portfolio.get("parameterAliases", {}).items():
        for name, alternatives in fields.items():
            require({name, *alternatives} <= catalog[capability], "Unrecognized parameter in scenario alternatives")
    config_path = args.config.resolve() if args.config else None
    if config_path:
        config = validate_config(loads(read(config_path)))
        require(config["provider"]["evidenceKind"] == "live" and not config.get("investigation"),
                "This suite measures a configured live author without discovery or replay")
        require(config["compiler"]["argv"] == [compiler], "Select the same installed compiler as the provider configuration")
        for case in trials:
            validate_goal_context(case.criteria["request"], config["compiler"]["contracts"])
        require(len(trials) * config["budget"]["maxCostMicrousd"] <= args.max_cost_microusd,
                "The suite exceeds the total provider cost allowance")
    worlds = {name: loads(read(args.portfolio.parent / name)) for name in {case.worlds for case in trials} if name}
    if worlds and args.action_dir:
        from probe_checkout_output import native_action
        native_action(args.action_dir)
    if (worlds and args.action_dir) or any(case.native_probe for case in trials):
        try:
            import yaml  # Check the optional dependency before spending provider budget.
        except ImportError as error:
            raise HostError("Install PyYAML to exercise exported workflows") from error
    root = args.out.resolve()
    if args.sessions:
        require(args.sessions.is_dir() and not root.is_relative_to(args.sessions.resolve()), "Choose an output outside the saved trials")
    root.mkdir(exist_ok=False)
    report = dict(mode="live" if config_path else "recheck", portfolioSha256=digest(portfolio_data),
                  portfolioTrials=len(portfolio_trials), planned=len(trials), selectedTrialIds=[case.name for case in trials], trials=[])
    for case in trials:
        name = case.name
        saved = args.sessions.resolve() / name / "session" if args.sessions else None
        row = trial(author, root / name, config_path, case.criteria, case.target, worlds.get(case.worlds), args.action_dir,
                    case.declared, saved, portfolio.get("parameterAliases"), case.plan_probe, case.allowed_parameters,
                    case.clarification, case.native_probe)
        report["trials"].append(dict(id=name, **row))
        report["countsByStatus"] = dict(Counter(item["status"] for item in report["trials"]))
        pending = root / "report.tmp"
        pending.write_bytes(canonical(report))
        pending.replace(root / "report.json")
        print(f"{name}: {row['status']}", flush=True)
    return 0 if all(row["status"] in ("plan-verified", "plan-simulated", "exported", "checkout-verified", "native-verified", "clarification-verified") for row in report["trials"]) else 4


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="Start a fresh session per formulation")
    source.add_argument("--sessions", type=Path, help="Reassess saved live trial directories without contacting the provider")
    parser.add_argument("--portfolio", type=Path, default=Path(__file__).resolve().parents[1] / "conformance/goal-scenarios/portfolio.json")
    parser.add_argument("--trial", action="append", metavar="ID", help="Run one numbered formulation, e.g. archive-3. Repeat to select several.")
    parser.add_argument("--shard", metavar="I/N", help="Run one disjoint, one-based partition of the selected formulations")
    parser.add_argument("--action-dir", type=Path, help="Local checkout action for scenarios that require runtime evidence")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-cost-microusd", type=int, default=0, help="Suite-wide cost allowance, zero for local inference")
    try:
        sys.exit(evaluate(parser.parse_args()))
    except (HostError, OSError, ValueError) as error:
        sys.exit(str(error))
