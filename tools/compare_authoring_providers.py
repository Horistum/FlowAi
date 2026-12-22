# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compare two local providers on one private, plan-only portfolio. Publish aggregates only."""
import argparse
from collections import Counter
import copy
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from authoring_host import dialogue, session as host
from authoring_host.contracts import HostError, canonical, digest, loads, read, require, reservation, validate_config
from authoring_host.presentation import load_session
from authoring_host.transport import compiler_fingerprint, read_capability_catalog
from evaluate_goal_scenarios import bind_parameter_names, compiled_operations, scenario_trials, select_trials


# Unrecognized outcomes, infrastructure errors and interrupted sessions invalidate the comparison.
MISSES = {"provider-cannot-plan", "awaiting-user", "repair-limit", "budget-exhausted", "unchanged-proposal",
          "scope-mismatch", "properties-failed", "review-required", "plan-outcomes-failed",
          "fidelity-violation", "unsupported"}
ASSESSED_PLANS = {"plan-verified", "plan-simulated", "properties-failed", "review-required", "plan-outcomes-failed"}


# Only these fixed labels may leave an invalid measurement. An exception,
# diagnostic, trial ID or arbitrary provider message can contain the private goal.
UNAVAILABLE = {
    "Provider timed out": "provider-timeout",
    "Provider execution failed": "provider-error",
    "Provider exceeded its budget": "provider-overrun",
    "Evaluator failed": "evaluator-error",
    "Incomplete measurement": "incomplete-report",
    "Invalid plan measurement": "invalid-trial",
    "Missing compiled proposal": "missing-review",
    "Unverified independent review": "review-mismatch",
    "Session and reported outcome disagree": "session-mismatch",
    "Unverified refusal": "refusal-mismatch",
    "Unverified pending review": "pending-review-mismatch",
    "Inconsistent dispatch budget": "budget-mismatch",
    "Unexpected dispatch sequence": "invalid-dispatch",
    "Unmatched session": "session-mismatch",
    "Providers changed or received different inputs": "input-mismatch",
}


def outcome(row, trial_dir):
    """Classify the reported symptom once. Never publish a diagnostic, quote or selector."""
    status = row["status"]
    if status in {"plan-verified", "plan-simulated"}:
        return "correct"
    require(status in MISSES, "Invalid plan measurement")
    if status in {"properties-failed", "review-required"}:
        review = loads(read(trial_dir / "review.json"))
        if (any(item.get("code") in {"FIDELITY_AMBIGUOUS_PRODUCER", "FIDELITY_AMBIGUOUS_OPERATION"}
                for item in review["requirements"])
                or any(name.startswith("ambiguous-operand:") for name in row.get("unmet", []))):
            return "ambiguity"
        return "incorrectPlan"
    if status in {"scope-mismatch", "plan-outcomes-failed", "unchanged-proposal", "fidelity-violation"}:
        return "incorrectPlan"
    if status in {"repair-limit", "budget-exhausted"}:
        return "budgetExhausted"
    if status == "awaiting-user":
        return "ambiguity"
    if status != "provider-cannot-plan":
        return "refusal"
    reason = row.get("reason")
    if not isinstance(reason, str) or not 1 <= len(reason) <= 1000:
        return "refusal"
    if reason.startswith(("Insufficient remaining output budget for ", "The model reached its response limit during ",
                          "The local model reached its output token limit ", "The local model exhausted its output token budget ",
                          "Insufficient output budget to complete source review.", "The output budget is exhausted.")):
        return "budgetExhausted"
    if reason in {"The source does not uniquely identify the retry placement.",
                  "Too many possible retry placements. Supply an explicit operation layout.",
                  "The number of declarations around a retry needs clarification or correction.",
                  "The source does not establish an unambiguous object for this operation.",
                  "The source does not distinguish the supplied operand from a produced value.",
                  "A source input has no unambiguous binding.", "Ambiguous source identifier.",
                  "A local retry needs one unambiguous total and interval.",
                  "An ordered source operation requires one unambiguous occurrence.",
                  "Ambiguous source result identifier.",
                  "Ambiguous failure ownership.",
                  "Ambiguous service route assignment.",
                  "Ambiguous instruction for a returned value.",
                  "Ambiguous record tables for the requested fields.",
                  "The order of the final actions is ambiguous."} or re.fullmatch(
                      r"The number of requested \w+ operations needs clarification or correction\.", reason):
        return "ambiguity"
    return "refusal"


def revision(script):
    tree = "examples/goal-authoring"
    root = script.parents[2]
    require(script == root / tree / "local_gguf.py" and script.is_file(), "Expected the local provider checkout")

    def git(*args):
        return subprocess.check_output(["git", "-C", root, *args], stderr=subprocess.DEVNULL, text=True).strip()

    require(Path(git("rev-parse", "--show-toplevel")) == root
            and not git("status", "--porcelain", "--untracked-files=all", "--", tree), "Modified provider checkout")
    commit, provider_tree = git("rev-parse", "HEAD", "HEAD:" + tree).splitlines()
    require(all(re.fullmatch("[0-9a-f]{40}", sha) for sha in (commit, provider_tree)), "Invalid checkout")
    return dict(commit=commit, providerTree=provider_tree)


def initial_input(data, provider, attempts, request):
    return _dispatch_input(data, provider, attempts[0], request)


def _dispatch_input(data, provider, attempt, request):
    """Only the effect ID is specific to one dispatch."""
    payload = loads(data)
    require(digest(data) == attempt["requestSha256"] and payload.pop("effect_id") == attempt["id"]
            and payload["model"] == provider["model"] and canonical(payload["input"]["request"]) == canonical(request),
            "Changed public request")
    return digest(canonical(payload))


def validate_attempts(state, provider):
    """Only unassisted live trials with the configured provider can be paired."""
    attempts = state["attempts"]
    require(state["evidenceKind"] == "live" and not state["answers"] and state["requirementsFile"] is None
            and state["provider"] == {key: provider[key] for key in ("id", "model", "version")}
            and attempts and type(state["repairCount"]) is int and len(attempts) - 1 == state["repairCount"]
            and all(a["provider"]["id"] == provider["id"] and a["provider"]["model"] == provider["model"]
                    for a in attempts)
            and [a["kind"] for a in attempts] == ["initial"] + ["repair"] * (len(attempts) - 1),
            "Unexpected dispatch sequence")
    return attempts


def _verified_reply(session, state, config, number, request):
    """Match the live ledger to the bytes actually sent and received, including repairs."""
    attempt = state["attempts"][number]
    folder = f"attempt-{number:03d}"
    files = state["files"]
    require(attempt["directory"] == folder
            and files[folder + "/provider-request.json"] == attempt["requestSha256"]
            and files[folder + "/provider-response.json"] == attempt["responseSha256"],
            "Unexpected dispatch sequence")
    sent = read(session / folder / "provider-request.json")
    fingerprint = _dispatch_input(sent, config["provider"], attempt, request)
    reply = host._provider_result(read(session / folder / "provider-response.json"), config)
    usage = reply["usage"]
    budget = config["budget"]
    # Counts are optional in the general protocol. Both local GGUF providers report them.
    require(reply["provider"] == attempt["provider"]
            and canonical(usage) == canonical(attempt["usage"]) == canonical(state["reportedUsage"][number])
            and 0 <= usage.get("input_tokens", -1) <= budget["maxInputTokensPerCall"]
            and 0 <= usage.get("output_tokens", -1) <= budget["maxOutputTokensPerCall"],
            "Inconsistent dispatch budget")
    return fingerprint, reply["result"]


def _attempt_status(session, state, number, request, reply):
    """Use the host's decision rules. Only a retryable result may precede a repair."""
    attempt = state["attempts"][number]
    status = attempt["status"]
    if status == "provider-cannot-plan":
        require(attempt["reason"] == dialogue.read_limitation(reply), "Unverified refusal")
        return status
    if status == "clarification-requested":
        return "awaiting-user"
    if status == "goal-repeated-as-question":
        questions = dialogue.read_questions(reply, state["dialogueProtocol"], state["answers"])
        require(not dialogue.without_request_echo(questions, request["userText"]), "Unexpected dispatch sequence")
        return None

    require(status == "reviewed" and "review" in attempt, "Missing compiled proposal")
    folder = attempt["directory"]
    review = attempt["review"]
    receipt = folder + "/review/proposal-review.json"
    proposal = dict(formatVersion=1, providerId=state["provider"]["id"], request=request, response=reply)
    require(receipt in state["files"] and canonical(loads(read(session / receipt))) == canonical(review)
            and type(review["exitCode"]) is int and review["exitCode"] in (0, 2, 3, 4)
            and review["inputSource"]["sha256"] == state["files"][folder + "/proposal.json"] == digest(canonical(proposal))
            and attempt["proposalResponseSha256"] == digest(canonical(reply)), "Missing compiled proposal")
    verdict = host._reviewed_status(review, state)
    if state["status"] == "scope-mismatch" and number == len(state["attempts"]) - 1:
        require("infrastructureReview" in state and review["semanticAcceptance"] == "accepted"
                and review.get("graphDigest") and attempt.get("reason"), "Session and reported outcome disagree")
        return "scope-mismatch"
    if verdict is not None:
        return verdict
    if host._needs_answers(review, None):
        return "awaiting-user"
    if any(a.get("proposalResponseSha256") == attempt["proposalResponseSha256"] for a in state["attempts"][:number]):
        return "unchanged-proposal"
    return None


def dispatch(session, config, compiler, request, row):
    """Match the first public input. Later repair feedback may depend on the proposal."""
    state = load_session(session)
    attempts = validate_attempts(state, config["provider"])
    tokens, cost = reservation(config)
    budget = config["budget"]
    require(len(attempts) <= budget["maxCalls"] and state["repairCount"] <= budget["maxRepairs"]
            and type(state["reservedTokens"]) is type(state["reservedCostMicrousd"]) is int
            and state["reservedTokens"] == len(attempts) * tokens <= budget["maxTotalTokens"]
            and state["reservedCostMicrousd"] == len(attempts) * cost <= budget["maxCostMicrousd"]
            and all(type(a["reservedTokens"]) is type(a["reservedCostMicrousd"]) is int
                    and a["reservedTokens"] == tokens and a["reservedCostMicrousd"] == cost for a in attempts)
            and len(state["reportedUsage"]) == len(attempts), "Inconsistent dispatch budget")
    require(state["compilerDigest"] == compiler and state["compilerCommit"] == config["compiler"]["commit"]
            and state["settings"]["configSha256"] == digest(canonical(config))
            and read(session / "config.json") == canonical(config)
            and canonical(loads(read(session / "request.json"))) == canonical(request), "Unmatched session")
    receipts = ("provider-request.json", "provider-response.json")
    captured = {key for key in state["files"] if key.endswith(receipts)}
    require(len({a["id"] for a in attempts}) == len(attempts)
            and captured == {a["directory"] + "/" + name for a in attempts for name in receipts},
            "Unexpected dispatch sequence")
    terminal = None
    for number in range(len(attempts)):
        require(terminal is None, "Unexpected dispatch sequence")
        fingerprint, reply = _verified_reply(session, state, config, number, request)
        if number == 0:
            initial = fingerprint
        terminal = _attempt_status(session, state, number, request, reply)
    if terminal is None:
        terminal = host._dispatch_limit(state, config, "repair")
    status = row["status"]
    last = attempts[-1]
    if status == "awaiting-user":
        require(terminal == status and state["pending"] == host._captured_questions(session, state, None),
                "Unverified pending review")
    if status == "provider-cannot-plan":
        require(terminal == status and last["reason"] == row["reason"], "Unverified refusal")
    if status in ASSESSED_PLANS:
        require(terminal == "plan-ready-for-review" and last["review"]["graphDigest"] == row["graphDigest"]
                and last["review"]["inputSource"]["sha256"] == row["proposalSha256"]
                and state["files"][last["directory"] + "/review/workflow-execution-plan-set.json"] == row["planSetSha256"],
                "Missing compiled proposal")
        status = "plan-ready-for-review"
    require(terminal == state["status"] == status and state["pending"] == row.get("questions", [])
            and (status == "awaiting-user" or state["pending"] == []), "Session and reported outcome disagree")
    return initial, len(attempts)


def _verify_success(folder, trial, row, aliases, attempts):
    """A positive score needs a complete independent review of the same compiled plan."""
    criteria = trial.criteria
    if aliases:
        plans = folder / "session" / f"attempt-{attempts - 1:03d}" / "review/workflow-execution-plan-set.json"
        criteria, ambiguous = bind_parameter_names(criteria, aliases, list(compiled_operations(loads(read(plans)))))
        require(not ambiguous, "Unverified independent review")
    data = read(folder / "requirements.json")
    review = loads(read(folder / "review.json"))
    require(data == canonical(criteria) and digest(data) == row["requirementsSha256"]
            and all(review[key] == row[key] for key in ("requirementsSha256", "graphDigest", "proposalSha256", "planSetSha256"))
            and review["sessionStatus"] == "plan-ready-for-review" and review["criteria"] == "independent"
            and type(review["exitCode"]) is int and review["exitCode"] == 0
            and review["state"] == "REQUIREMENTS_SATISFIED" and row["unmet"] == [] and review["unmetChecks"] == {}
            and [r["id"] for r in review["requirements"]] == [r["id"] for r in criteria["requirements"]]
            and all(r["state"] == "SATISFIED" for r in review["requirements"])
            and review.get("sourceGoalState") == row.get("sourceGoalState")
            and review.get("sourceGoalState", "REQUIREMENTS_SATISFIED") == "REQUIREMENTS_SATISFIED"
            and not review.get("unmetSourceRequirements")
            and not any(item["severity"] in {"REQUIRED", "HIGH"} for item in review["reviewItems"]),
            "Unverified independent review")
    if trial.plan_probe:
        worlds = loads(read(folder / "plan-outcomes.json"))["worlds"]
        require(type(row["simulatedWorlds"]) is int and row["simulatedWorlds"] == len(worlds) > 0,
                "Unverified independent review")


def variant_robustness(portfolio, rows, outcomes):
    """Count complete groups of equivalent prompts. Never infer coverage from a failure subset."""
    observed = {row["id"]: outcome == "correct" for row, outcome in zip(rows, outcomes, strict=True)}
    totals = dict(allPassed=0, mixed=0, nonePassed=0, incomplete=0)
    for case in portfolio["scenarios"]:
        size = len(case["goals"])
        if size < 2:
            continue
        variants = [observed.get(f"{case['id']}-{i}") for i in range(1, size + 1)]
        if None in variants:
            totals["incomplete"] += 1
        elif all(variants):
            totals["allPassed"] += 1
        elif any(variants):
            totals["mixed"] += 1
        else:
            totals["nonePassed"] += 1
    return totals


def measure(root, author, config, compiler, portfolio, trials, *, selection=None):
    settings, inputs, out = root / "config.json", root / "portfolio.json", root / "results"
    settings.write_bytes(canonical(config))
    inputs.write_bytes(portfolio)
    command = [sys.executable, Path(__file__).with_name("evaluate_goal_scenarios.py"), "--author", author,
               "--config", settings, "--portfolio", inputs, "--out", out]
    total = len(trials)
    if selection is not None:
        require(isinstance(selection, (set, frozenset)) and selection, "Missing historical selection")
        trials = select_trials(trials, selection)
        for trial in trials:
            command.extend(["--trial", trial.name])
    code = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    require(code in (0, 4), "Evaluator failed")
    report = loads(read(out / "report.json"))
    rows = report["trials"]
    counts = Counter(row["status"] for row in rows)
    require(report["mode"] == "live" and report["portfolioSha256"] == digest(portfolio)
            and type(report["planned"]) is type(report["portfolioTrials"]) is int
            and all(type(value) is int for value in report["countsByStatus"].values())
            and report["planned"] == len(trials) and report["portfolioTrials"] == total
            and report["selectedTrialIds"] == [row["id"] for row in rows] == [trial.name for trial in trials]
            and counts == report["countsByStatus"], "Incomplete measurement")
    fingerprints, outcomes = [], []
    batch = loads(portfolio)
    aliases = batch.get("parameterAliases", {})
    calls = 0
    for row, trial in zip(rows, trials, strict=True):
        expected = "plan-simulated" if trial.plan_probe else "plan-verified"
        if row["status"] == "provider-error":
            raise HostError("Provider timed out" if row.get("reason") == "process-timeout"
                            else "Provider execution failed")
        require(row["status"] != "provider-budget-overrun", "Provider exceeded its budget")
        require(row["status"] == expected or row["status"] in MISSES, "Invalid plan measurement")
        fingerprint, attempts = dispatch(out / trial.name / "session", config, compiler, trial.criteria["request"], row)
        if row["status"] == expected:
            _verify_success(out / trial.name, trial, row, aliases, attempts)
        fingerprints.append(fingerprint)
        calls += attempts
        outcomes.append(outcome(row, out / trial.name))
    passed = outcomes.count("correct")
    require((code == 0) == (passed == len(rows)), "Inconsistent evaluator exit code")
    return (dict(passed=passed, countsByStatus=dict(counts), countsByOutcome=dict(Counter(outcomes)),
                 assessedPlans=sum(counts[key] for key in ASSESSED_PLANS),
                 variantRobustness=variant_robustness(batch, rows, outcomes),
                 dispatches=calls, repairs=calls - len(rows)),
            fingerprints, outcomes)


def compare(args, *, selection=None, expected_inputs=None):
    config = validate_config(loads(read(args.config)))
    provider = config["provider"]
    argv = provider["argv"]
    require(provider["id"] == "local-gguf" and provider["evidenceKind"] == "live" and not provider["credentialEnv"]
            and not config.get("investigation") and config["budget"]["maxCostMicrousd"] == 0
            and re.fullmatch("sha256:[0-9a-f]{64}", provider["model"])
            and len(argv) in (4, 6) and Path(argv[0]).resolve() == Path(sys.executable).resolve()
            and argv[2] == "generate" and (len(argv) == 4 or argv[4] == "--profile")
            and config["compiler"]["argv"] == [str(args.author.resolve().with_name("flow-core"))],
            "Expected a local live configuration")
    scripts = [args.base_provider.resolve(), Path(argv[1]).resolve()]
    revisions = [revision(script) for script in scripts]
    require(revisions[1]["commit"] == config["compiler"]["commit"], "Wrong candidate revision")
    compiler = compiler_fingerprint(config)
    portfolio = read(args.portfolio)
    catalog = read_capability_catalog(config["compiler"]["argv"], 120)
    trials = list(scenario_trials(loads(portfolio), {op["capability"] for op in catalog}))
    require(trials and all(t.target is None and t.clarification is None and not t.native_probe and not t.worlds
                           for t in trials), "Use a plan-only portfolio")
    planned = len(trials) if selection is None else len(selection)
    summary = dict(formatVersion=1, planned=planned, selected=planned, total=len(trials),
                   portfolioSha256=digest(portfolio), compilerDigest=compiler,
                   modelSha256=provider["model"].split(":")[1], budgetSha256=digest(canonical(config["budget"])),
                   profileSha256=digest(canonical([provider["version"], argv[4:], provider.get("includeModuleBindings")])))
    evidence = []
    for side, script, source in zip(("base", "candidate"), scripts, revisions, strict=True):
        selected = copy.deepcopy(config)
        selected["provider"]["argv"][1] = str(script)
        # Discard all requests, private checks and replies before starting the other provider.
        with tempfile.TemporaryDirectory() as work:
            result, fingerprints, outcomes = measure(Path(work), args.author, selected, compiler, portfolio, trials,
                                                     selection=selection)
        summary[side] = {**source, **result}
        evidence.append((fingerprints, outcomes))
    require(revisions == [revision(script) for script in scripts] and evidence[0][0] == evidence[1][0]
            and (expected_inputs is None or evidence[0][0] == expected_inputs),
            "Providers changed or received different inputs")
    transitions = {}
    pairs = Counter()
    for before, after in zip(evidence[0][1], evidence[1][1], strict=True):
        transitions.setdefault(before, Counter())[after] += 1
        pairs[before == "correct", after == "correct"] += 1
    summary["transitions"] = transitions
    summary["pairs"] = dict(bothPassed=pairs[True, True], gained=pairs[False, True],
                            regressed=pairs[True, False], bothFailed=pairs[False, False])
    return summary


def main(args, *, selection=None, expected_inputs=None):
    try:
        require(not args.out.exists(), "Use a new report file")
        result = compare(args, selection=selection, expected_inputs=expected_inputs)
        with args.out.open("xb") as output:
            output.write(canonical(result))
    except Exception as error:
        # Never pass through arbitrary exception text, even from a validation failure.
        code = UNAVAILABLE.get(str(error), "invalid-evidence") if type(error) is HostError else "invalid-evidence"
        print(f"Comparison unavailable ({code}).", file=sys.stderr)
        return 1
    print(canonical(result).decode(), end="")
    return 0 if result["candidate"]["passed"] == result["planned"] else 4


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("config", "author", "portfolio", "base-provider", "out"):
        parser.add_argument("--" + argument, type=Path, required=True)
    sys.exit(main(parser.parse_args()))
