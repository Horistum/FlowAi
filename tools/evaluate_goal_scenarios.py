"""Measure fresh flow-author sessions against independent scenario properties."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys

from authoring_host.contracts import HostError, canonical, digest, integer, keys, loads, read, require, validate_config
from authoring_host.transport import read_capability_catalog


def cases(portfolio, catalog):
    """Expand equivalent prompts without giving the model the scorecard or expected artifacts."""
    keys(portfolio, ("formatVersion", "scenarios"))
    require(type(portfolio["formatVersion"]) is int and portfolio["formatVersion"] == 1, "Unsupported scenario portfolio")
    scenarios = portfolio["scenarios"]
    require(isinstance(scenarios, list) and 1 <= len(scenarios) <= 64, "Expected 1 to 64 scenarios")
    identifiers = set()
    for case in scenarios:
        keys(case, ("id", "goals", "checks"), ("counts", "declaredCounts", "target", "checkoutWorlds"))
        require(("counts" in case) != ("declaredCounts" in case), "Select runtime counts or declared operation counts")
        name = case["id"]
        require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", name) and name not in identifiers,
                "Invalid or duplicate scenario ID")
        identifiers.add(name)
        worlds = case.get("checkoutWorlds")
        if "checkoutWorlds" in case:
            require(case.get("target") == "github-actions" and isinstance(worlds, str) and
                    re.fullmatch(r"[A-Za-z0-9_-]+\.json", worlds), "Invalid checkout worlds file")
        if "target" in case:
            require(isinstance(case["target"], str) and case["target"].strip(), "Invalid scenario target")
        goals, counts, checks = case["goals"], case.get("counts", case.get("declaredCounts")), case["checks"]
        require(isinstance(goals, list) and 1 <= len(goals) <= 16 and
                all(isinstance(g, str) and g.strip() for g in goals) and len(set(goals)) == len(goals),
                "Provide distinct, nonempty formulations")
        require(isinstance(counts, dict) and counts and counts.keys() <= catalog, "Unknown or empty operation inventory")
        require(isinstance(checks, dict) and checks, "Missing scenario properties")
        rules = {}
        for cap in sorted(catalog):
            if cap in counts:
                integer(counts[cap], 1, 256)
                if "declaredCounts" in case:
                    continue
                rule = dict(kind="capability-count", selector=dict(capability=cap), minimum=counts[cap], maximum=counts[cap])
            else:
                rule = dict(kind="forbid-capability", capability=cap)
            rules["scope-" + cap.lower().replace("_", "-")] = rule
        require(not rules.keys() & checks.keys() and len(rules) + len(checks) <= 256, "Invalid property inventory")
        rules.update(checks)
        for index, goal in enumerate(goals, 1):
            request = dict(userText=goal, context={}, mode="DRAFT")
            criteria = dict(formatVersion=4, request=request, origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                            reviewerId="scenario-reviewer", requirements=[
                                dict(id=key, sourceQuote=goal, check=value) for key, value in rules.items()])
            yield f"{name}-{index}", criteria, case.get("target"), worlds, case.get("declaredCounts")


def call(author, *arguments):
    # The authoring host enforces the configured timeout and terminates the provider's process group.
    result = subprocess.run([author, *map(str, arguments)], capture_output=True, text=True)
    return result.returncode, result.stdout, result.stderr


def declared_operations(plans):
    """Count static operation occurrences, including failure alternatives, without claiming invocation counts."""
    counts = Counter()

    def visit(nodes):
        for node in nodes:
            capability = node.get("semanticCapability")
            if capability or node["kind"] == "approval":
                counts[capability or "APPROVE"] += 1
            elif node.get("module") or node.get("action"):
                raise HostError("Cannot identify a compiled operation")
            for key in ("body", "errorHandler", "then", "otherwise", "errorCase", "defaultSteps"):
                visit(node[key])
            for group in (*node["cases"], *node["branches"]):
                visit(group["steps"])

    for workflow in plans["workflows"]:
        visit(workflow["canonicalPlan"]["nodes"])
    return dict(counts)


def trial(author, root, config, criteria, target, worlds=None, action_dir=None, declared=None, saved=None):
    root.mkdir()
    session = saved if saved is not None else root / "session"
    if saved is None:
        code, stdout, stderr = call(author, "plan", criteria["request"]["userText"], "--config", config, "--out", session)
    else:
        if not (session / "state.json").is_file():
            return dict(status="session-missing")
        code, stdout, stderr = call(author, "status", "--run", session)
    if code not in (0, 3, 4):
        return dict(status="author-error", detail=stderr.strip(), exitCode=code)
    proposed = json.loads(stdout)
    if canonical(loads(read(session / "request.json"))) != canonical(criteria["request"]):
        return dict(status="request-mismatch")
    if saved is not None and proposed.get("evidenceKind") != "live":
        return dict(status="no-live-author-evidence")
    row = dict(status=proposed["status"], provider=proposed.get("provider"), reason=proposed.get("reason") or proposed.get("failure"),
               questions=proposed.get("questions", []))
    if not proposed.get("proposalFile"):
        return row
    private = root / "requirements.json"
    private.write_bytes(canonical(criteria))
    code, stdout, stderr = call(author, "check", "--run", session, "--requirements", private, "--json")
    if not stdout or code == 2:
        return dict(row, status="review-error", detail=stderr.strip() or stdout.strip())
    review = json.loads(stdout)
    (root / "review.json").write_bytes(canonical(review))
    row.update(status="properties-failed", graphDigest=review["graphDigest"],
               unmet=[r["id"] for r in review["requirements"] if r["state"] != "SATISFIED"])
    if declared is not None:
        row["declaredOperations"] = declared_operations(loads(read(proposed["planFile"])))
        if row["declaredOperations"] != declared:
            row["unmet"].append("declared-operation-counts")
    if row["unmet"] or code or review["state"] != "REQUIREMENTS_SATISFIED":
        return row
    if any(item["severity"] in ("HIGH", "REQUIRED") for item in review["reviewItems"]):
        return dict(row, status="review-required")
    if not target:
        return dict(row, status="plan-verified")
    destination = root / "export"
    code, stdout, stderr = call(author, "export", "--run", session, "--target", target, "--requirements", private, "--out", destination)
    (root / "export.log").write_text(stdout + stderr)
    if code:
        return dict(row, status="export-withheld", exitCode=code)
    artifact, = destination.iterdir()
    content = artifact.read_bytes()
    row.update(status="exported", artifact=str(artifact.relative_to(root)), artifactSha256=digest(content))
    if worlds is not None:
        from probe_checkout_output import probe
        if not action_dir:
            return dict(row, status="runtime-unverified", reason="No local checkout action supplied")
        try:
            observation = probe(content, action_dir, worlds)
        except (HostError, OSError, ValueError, subprocess.SubprocessError) as error:
            return dict(row, status="runtime-failed", reason=str(error))
        (root / "outcomes.json").write_bytes(canonical(observation))
        row.update(status="checkout-verified", worlds=observation["worlds"])
    return row


def evaluate(args):
    author = args.author.resolve()
    compiler = str(author.with_name("flow-core"))
    catalog = {row["capability"] for row in read_capability_catalog([compiler], 120)}
    trials = list(cases(loads(read(args.portfolio)), catalog))
    config_path = args.config.resolve() if args.config else None
    if config_path:
        config = validate_config(loads(read(config_path)))
        require(config["provider"]["evidenceKind"] == "live" and not config.get("investigation"),
                "This suite measures a configured live author without discovery or replay")
        require(config["compiler"]["argv"] == [compiler], "Select the same installed compiler as the provider configuration")
        require(len(trials) * config["budget"]["maxCostMicrousd"] <= args.max_cost_microusd,
                "The suite exceeds the total provider cost allowance")
    worlds = {name: loads(read(args.portfolio.parent / name)) for name in {t[3] for t in trials} if name}
    if worlds and args.action_dir:
        try:
            import yaml  # Check the optional dependency before spending provider budget.
        except ImportError as error:
            raise HostError("Install PyYAML to exercise the exported checkout") from error
    root = args.out.resolve()
    if args.sessions:
        require(args.sessions.is_dir() and not root.is_relative_to(args.sessions.resolve()), "Choose an output outside the saved trials")
    root.mkdir(exist_ok=False)
    report = dict(mode="live" if config_path else "recheck", planned=len(trials), trials=[])
    for name, criteria, target, fixture, declared in trials:
        saved = args.sessions.resolve() / name / "session" if args.sessions else None
        row = trial(author, root / name, config_path, criteria, target, worlds.get(fixture), args.action_dir, declared, saved)
        report["trials"].append(dict(id=name, **row))
        (root / "report.json").write_bytes(canonical(report))
        print(f"{name}: {row['status']}", flush=True)
    return 0 if all(row["status"] in ("plan-verified", "exported", "checkout-verified") for row in report["trials"]) else 4


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="Start a fresh session per formulation")
    source.add_argument("--sessions", type=Path, help="Reassess saved live trial directories without contacting the provider")
    parser.add_argument("--portfolio", type=Path, default=Path(__file__).resolve().parents[1] / "conformance/goal-scenarios/portfolio.json")
    parser.add_argument("--action-dir", type=Path, help="Local checkout action for scenarios that require runtime evidence")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-cost-microusd", type=int, default=0, help="Suite-wide cost allowance, zero for local inference")
    try:
        sys.exit(evaluate(parser.parse_args()))
    except (HostError, OSError, ValueError) as error:
        sys.exit(str(error))
