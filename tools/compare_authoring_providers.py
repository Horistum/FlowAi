# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compare two local providers on one private, plan-only portfolio. Publish aggregates only."""
import argparse
from collections import Counter
import copy
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from authoring_host import dialogue, observations, session as host
from authoring_host.contracts import HostError, canonical, digest, loads, read, require, reservation, validate_config
from authoring_host.presentation import load_session
from authoring_host.transport import compiler_fingerprint, read_capability_catalog
from evaluate_goal_scenarios import assess_plan, bind_parameter_names, compiled_operations, scenario_trials, select_trials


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
    "Changed public request": "input-mismatch",
    "Inconsistent repair history": "invalid-dispatch",
    observations.INVALID: "invalid-turn-observations",
    "Unmatched session": "session-mismatch",
    "Providers changed or received different inputs": "input-mismatch",
}


def _provider_limit(reason):
    """Keep the phase's response cap separate from the provider's remaining output budget."""
    if reason.startswith("The model reached its response limit during "):
        return "phaseOutputLimit"
    if reason.startswith(("Insufficient remaining output budget for ", "Insufficient output budget to complete source review.")):
        return "insufficientOutput"
    if reason.startswith(("The local model reached its output token limit ", "The local model exhausted its output token budget ",
                          "The output budget is exhausted.")):
        return "providerOutputLimit"
    return None


def outcome(row, review=None):
    """Classify the reported symptom once. Never publish a diagnostic, quote or selector."""
    status = row["status"]
    if status in {"plan-verified", "plan-simulated"}:
        return "correct"
    require(status in MISSES, "Invalid plan measurement")
    if status in {"properties-failed", "review-required"}:
        require(review is not None, "Unverified independent review")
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
    if _provider_limit(reason):
        return "budgetExhausted"
    return "ambiguity" if _ambiguous_source(reason) else "refusal"


# Labels describe reported symptoms. They do not prove the internal cause of
# a refusal. A provider can supply arbitrary wording, including a known phrase.
_AMBIGUITY = {
    "retryPlacement": {
        "The source does not uniquely identify the retry placement.",
        "Too many possible retry placements. Supply an explicit operation layout.",
        "The number of declarations around a retry needs clarification or correction.",
        "A local retry needs one unambiguous total and interval.",
    },
    "inputBinding": {
        "The source does not establish an unambiguous object for this operation.",
        "The source does not distinguish the supplied operand from a produced value.",
        "An omitted input has no unambiguous source.",
        "A source input has no unambiguous binding.", "Ambiguous source identifier.",
        "Ambiguous source result identifier.", "Ambiguous instruction for a returned value.",
        "Ambiguous record tables for the requested fields.",
    },
    "operationOrder": {
        "An ordered source operation requires one unambiguous occurrence.",
        "Ambiguous failure ownership.", "Ambiguous service route assignment.",
        "The order of the final actions is ambiguous.",
    },
}


def _ambiguous_source(reason):
    if re.fullmatch(r"The number of requested \w+ operations needs clarification or correction\.", reason):
        return "operationInventory"
    return next((label for label, messages in _AMBIGUITY.items() if reason in messages), None)


# Keep this allowlist independent from scoring. The installed provider and a
# historical checkout can use different messages for the same symptom.
_REFUSAL_SIGNALS = {
    "sourceReview": {
        "Invalid clause verdicts.",
        "Incomplete source review.",
        "Missing or unexpected source review fields.",
        "Source review requires one to sixty-four clauses.",
        "Invalid source alignment for workflow operations.",
        "An operation in the workflow lacks a source instruction.",
        "The source-bound workflow could not be completed.",
    },
    "inputBinding": {
        "A corrected input needs its own source clause or a visible result.",
        "Correct the disputed source inputs before resubmitting the workflow.",
        "A repair cannot discard or replace a source-bound input or result.",
        "The disputed source inputs require a complete matching source reading.",
        "A quoted operand cannot supply another input from only part of its wording.",
        "An omitted input has no source-supported assignment.",
        "Incomplete source decisions about omitted inputs.",
        "A required source input belongs to another operation or control.",
        "The source instruction does not supply a required operation input.",
        "The source supplier was unresolved and the operation selected no explicit source identifier.",
        "A required input has no source-supported literal binding.",
        "A required input has no source-supported result binding.",
        "Distinct supplied values compete for one input.",
        "An input needs a visible earlier source result.",
        "An input needs a compatible visible source result.",
        "A result review cannot replace an independently bound input.",
        "The source requests output data but no compatible producer was selected.",
        "Conflicting input bindings for a requested result.",
        "Resolve the returned values as references to their visible producers, not copied phrases.",
        "A valid operation result cannot be replaced by optional input review.",
        "The generated argument does not reference a supplied literal.",
        "Conflicting names for the same source input.",
    },
    "operationInventory": {
        "No supported operation was identified in the request.",
        "Incomplete source operation inventory.",
        "Unexpected operation in the source inventory.",
        "Unexpected operation in the source outline.",
        "Changed the number of source operations.",
        "Changed the selected source operation.",
        "A repeated operation requires a catalog definition.",
        "An operation occurrence with explicit source operands is missing.",
        "Each retained occurrence needs its own source instruction.",
        "A repair cannot replace the original source outline.",
    },
    "operationOrder": {
        "A repair cannot replace the original source dependencies.",
        "Preserve the explicit source dependencies between the requested operations.",
        "The requested operation order contains a cycle.",
        "The chosen source occurrences must be distinct and in execution order.",
        "The workflow must preserve the complete source procedure.",
    },
    "controlSelection": {
        "Invalid source control evidence.",
        "Invalid source control selection.",
        "Changed the source branch predicate.",
        "Changed the source failure boundary or disposition.",
        "Keep the requested failure action in its handler.",
        "Missing or additional failure outcome.",
        "The cited clause does not confirm unconditional recovery.",
    },
    # Keep activation, disposition and completion of an unresolved outline
    # separate. A control turn alone cannot identify which check failed.
    "failureBoundary": {
        "A local exhaustion handler needs one identifiable retry region.",
        "Separate handlers with different activation conditions.",
        "The handler needs an unambiguous protected region.",
        "A handler cannot span disjoint runs of a policy.",
        "Only the retry can activate the exhaustion handler.",
        "The source does not isolate a failure trigger from a further condition.",
    },
    "failureOutcome": {
        "A single handler cannot both continue and rethrow its failure.",
        "Invalid source evidence for recovery.",
        "The failure outcome has conflicting source evidence.",
        "Missing clause evidence after handler activation.",
        "Specify whether to continue or propagate the failure after handling it.",
    },
    "conditionalContinuation": {
        "A conditional continuation needs an explicit control region.",
    },
    "recoveryEvidence": {
        "A recovery instruction needs a source clause.",
        "A stop or conditional instruction cannot authorize unconditional recovery.",
        "Recovery requires an exact instruction outside parameter values.",
    },
    "pendingOutcome": {
        "A handler requires a reviewed outcome.",
    },
    "pendingLayout": {
        "A repair must retain the complete source layout.",
    },
    "terminalActionScope": {
        "Invalid source evidence for a terminal operation.",
        "A terminal operation is on the wrong path.",
        "A common final action requires a source instruction.",
    },
    "retryPlacement": {
        "Changed the source retry boundary or policy.",
        "Invalid source alignment for a retry policy.",
        "Two active source policies cannot claim the same retry region.",
        "Every retry region must be backed by an active source policy.",
        "A direct retry policy cannot be dismissed as background.",
    },
    "retryDeclarations": {
        "The sketch must preserve the independent source declarations.",
    },
    "drafting": {
        "The workflow sketch contains an invalid statement.",
        "The workflow exceeds the nesting limit.",
        "The workflow exceeds the statement limit.",
        "Only catalog calls and declared workflow controls are supported.",
        "Unexpected or missing catalog parameter.",
    },
    "clarificationReview": {
        "The request supplies the essential information. Omit unnecessary optional fields.",
        "Ask a question about the missing essential information.",
        "Describe the unsupported operation as a limitation.",
        "Invalid source decision about the missing information.",
    },
}


# Only a named phase in a complete budget diagnostic can identify the
# interrupted decision. Never promote an arbitrary phase name to a report key.
_LIMIT_PHASES = {
    "source review": "sourceReview",
    "operation selection": "operationInventory",
    "control selection": "controlSelection",
    "workflow drafting": "drafting",
    "operation interpretation": "interpretation",
    "clarification review": "clarificationReview",
    "source operation inputs": "inputBinding",
    "disputed input inventory": "inputBinding",
    "omitted input evidence": "inputBinding",
    "policy anchors": "retryPlacement",
    "retry policy alignment": "retryPlacement",
    "retry occurrence evidence": "retryDeclarations",
    "independent retry declarations": "retryDeclarations",
    "source declaration census": "retryDeclarations",
    "failure boundary evidence": "failureBoundary",
    "handler activation review": "failureBoundary",
    "failure outcome alignment": "failureOutcome",
    "recovery evidence review": "recoveryEvidence",
    "terminal action scope": "terminalActionScope",
}


def _provider_signal(reason):
    if not isinstance(reason, str) or not 1 <= len(reason) <= 1000:
        return "unclassified"
    if signal := _ambiguous_source(reason):
        return signal
    for label, messages in _REFUSAL_SIGNALS.items():
        if reason in messages:
            return label
    # Reserve prefix checks for variable lists of discrepancies.
    if reason.startswith("Correct these source discrepancies: "):
        return "sourceReview"
    if reason.startswith(("Source operations missing: ", "Use the requested installed operations: ")):
        return "operationInventory"
    if reason.startswith("The workflow needs the retry around the work requested in: "):
        return "retryPlacement"
    # Only match complete, domain-specific templates. Generic text such as
    # "<name> requires <field>." can be ordinary prose.
    slot = r"[A-Za-z_]\w*\.[A-Za-z_]\w*"
    if (re.fullmatch(rf"(?:The source clause does not supply|Unknown source or output for|"
                     rf"Distinct operands compete for) {slot}\.", reason, re.ASCII)
            or re.fullmatch(rf"{slot} (?:contradicts its direct source operand|was copied from a different source occurrence|"
                            r"needs an exact supplied value\. Omit an unspecified optional field)\.", reason, re.ASCII)):
        return "inputBinding"
    match = re.fullmatch(r"(?:The model reached its response limit during |Insufficient remaining output budget for )(.+)\.",
                         reason)
    return _LIMIT_PHASES.get(match[1], "unclassified") if match else "unclassified"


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
    return digest(canonical(_dispatch_input(data, provider, attempts[0], request)))


def _dispatch_input(data, provider, attempt, request):
    """Only the effect ID is specific to one dispatch."""
    payload = loads(data)
    require(digest(data) == attempt["requestSha256"] and payload.pop("effect_id") == attempt["id"]
            and payload["model"] == provider["model"] and canonical(payload["input"]["request"]) == canonical(request),
            "Changed public request")
    return payload


def validate_attempts(state, provider):
    """Only unassisted live trials with the configured provider can be paired."""
    attempts = state["attempts"]
    require(state["evidenceKind"] == "live" and not state["answers"] and not state.get("reviewerRevisions")
            and state["requirementsFile"] is None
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
    payload = _dispatch_input(sent, config["provider"], attempt, request)
    reply = host._provider_result(read(session / folder / "provider-response.json"), config)
    usage = reply["usage"]
    budget = config["budget"]
    # Counts are optional in the general protocol. Both local GGUF providers report them.
    require(len(sent) <= budget["maxInputTokensPerCall"] and reply["provider"] == attempt["provider"]
            and canonical(usage) == canonical(attempt["usage"]) == canonical(state["reportedUsage"][number])
            and 0 <= usage.get("input_tokens", -1) <= budget["maxInputTokensPerCall"]
            and 0 <= usage.get("output_tokens", -1) <= budget["maxOutputTokensPerCall"],
            "Inconsistent dispatch budget")
    return payload, reply["result"]


def _attempt_status(session, state, number, request, reply):
    """Use the host's decision rules. Only a retryable result may precede a repair."""
    attempt = state["attempts"][number]
    status = attempt["status"]
    if status == "provider-cannot-plan":
        require(attempt["reason"] == dialogue.read_limitation(reply), "Unverified refusal")
        return status
    if status in {"clarification-requested", "goal-repeated-as-question"}:
        questions = dialogue.read_questions(reply, state["dialogueProtocol"], state["answers"])
        pending = dialogue.without_request_echo(questions, request["userText"])
        require(bool(pending) == (status == "clarification-requested")
                and attempt.get("filteredRequestEcho", False) is (len(pending) < len(questions)),
                "Unexpected dispatch sequence")
        return "awaiting-user" if pending else None

    require(status == "reviewed" and "review" in attempt and "kind" not in reply, "Missing compiled proposal")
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
                    and type(a.get("latencyMs")) is int and a["latencyMs"] >= 0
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
    previous = feedback = None
    for number, attempt in enumerate(attempts):
        require(terminal is None, "Unexpected dispatch sequence")
        payload, reply = _verified_reply(session, state, config, number, request)
        if number == 0:
            initial = digest(canonical(payload))
        # A repair must use the previous proposal and the host's public feedback.
        # After removing those two fields even the repair payload must be stable.
        inputs = payload["input"]
        require(inputs["userAnswers"] == [] and canonical(inputs["previousResponse"]) == canonical(previous)
                and canonical(inputs["compilerFeedback"]) == canonical(feedback), "Inconsistent repair history")
        del inputs["previousResponse"], inputs["compilerFeedback"]
        if number == 0:
            frozen = digest(canonical(payload))
        else:
            require(digest(canonical(payload)) == frozen, "Inconsistent repair history")
        terminal = _attempt_status(session, state, number, request, reply)
        if terminal is None and number + 1 < len(attempts):
            if attempt["status"] == "goal-repeated-as-question":
                feedback = {**(feedback or {}), "dialogue": attempt["reason"]}
            else:
                previous, feedback = reply, host._feedback(attempt["review"])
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
    return initial, attempts, _verified_observations(session, state["files"], attempts, budget)


# The private frame uses numeric slots. Do not load provider code to interpret
# them or use provider text as report keys. Older providers can omit the frame.
TURN_PHASES = ("other", "inventory", "control", "binding", "retry", "review", "interpretation",
               "initialDraft", "repairedDraft", "finalDraft", "inputRecovery", "inputDispute", "records")
DECISIONS = ("inputInfeasible", "inputAmbiguous", "inputConflict", "inputUnsupported", "inputRecovered",
             "retryInfeasible", "retryAmbiguous", "retryConflict", "retryLimit", "retryResolved",
             "retryCountUnclear", "retryCountConflict", "retryPlacementAmbiguous",
             "outcomeConditional", "outcomeUncited", "outcomeQualified",
             "activationUnbound", "activationUncertain", "activationConfirmed")


def _verified_observations(session, files, attempts, budget):
    observed = {path for path in files if path.endswith("/turn-observations.json")}
    expected = {a["directory"] + "/turn-observations.json": a["turnObservationSha256"]
                for a in attempts if "turnObservationSha256" in a}
    require(observed == expected.keys(), observations.INVALID)
    frames = []
    for attempt in attempts:
        path = attempt["directory"] + "/turn-observations.json"
        if path not in expected:
            frames.append(None)
            continue
        raw = read(session / path)
        require(digest(raw) == expected[path] == files[path], observations.INVALID)
        frame = observations.validated(raw, attempt, budget)
        phases = {TURN_PHASES[index]: observations.TurnCounts(*row) for index, *row in frame["phases"]}
        _check_catalog_phases(phases)
        events = frame["events"]
        events = events + [0] * (len(DECISIONS) - len(events))
        frames.append((phases, events))
    return frames


def _check_catalog_phases(phases):
    # CatalogInference admits no turn below 24 tokens. When all the turns in
    # a phase stopped at the cap there cannot be any unused allowance.
    for row in phases.values():
        require(row.allowance >= 24 * row.turns and row.outputTokens >= 24 * row.capStops
                and (row.capStops < row.turns or row.outputTokens == row.allowance), observations.INVALID)
    # Widening is conditional on an earlier full-cap stop. A later short
    # context cutoff cancels that signal, a semantic repair alone cannot set it.
    drafts = ("initialDraft", "repairedDraft", "finalDraft")
    limited = False
    for index, name in enumerate(drafts):
        if name not in phases:
            continue
        row = phases[name]
        require((index == 0 or drafts[index - 1] in phases) and row.turns == 1, observations.INVALID)
        original = phases["initialDraft"].allowance
        if row.enlargedDrafts:
            require(name == "finalDraft" and limited and original < row.allowance <= 2 * original,
                    observations.INVALID)
        elif index:
            require(row.allowance <= phases[drafts[index - 1]].allowance, observations.INVALID)
        if row.capStops or row.earlyStops:
            limited = bool(row.capStops)
    require(all(not row.enlargedDrafts for name, row in phases.items() if name != "finalDraft")
            and ("interpretation" not in phases or not phases["interpretation"].structuredRestarts),
            observations.INVALID)


def _aggregate_turns(groups, category, frames):
    group = groups.setdefault(category, dict(observedDispatches=0, unobservedDispatches=0,
                                             phases={}, events=Counter()))
    for frame in frames:
        if frame is None:
            group["unobservedDispatches"] += 1
            continue
        phases, events = frame
        group["observedDispatches"] += 1
        for phase, counts in phases.items():
            group["phases"].setdefault(phase, Counter()).update(counts._asdict())
        group["events"].update({label: count for label, count in zip(DECISIONS, events, strict=True) if count})


def _verify_assessment(folder, trial, row, aliases, last):
    """Reconstruct passes and misses from the same rules, compiled plan and simulated effects."""
    attempt = folder / "session" / last["directory"]
    plans = loads(read(attempt / "review/workflow-execution-plan-set.json"))
    operations = list(compiled_operations(plans))
    criteria, ambiguous = bind_parameter_names(trial.criteria, aliases, operations)
    data = read(folder / "requirements.json")
    review = loads(read(folder / "review.json"))
    rules = criteria["requirements"]
    findings = review["requirements"]
    require(data == canonical(criteria) and digest(data) == row["requirementsSha256"]
            and review["sessionStatus"] == "plan-ready-for-review" and review["criteria"] == "independent"
            and type(review["exitCode"]) is int and review["exitCode"] in (0, 3, 4)
            and [r["id"] for r in findings] == [r["id"] for r in rules],
            "Unverified independent review")
    # These are confirmed criteria evaluated against a compiled graph. A missing
    # or unevaluated rule cannot stand in for either a gain or a regression.
    states = {item["state"] for item in findings}
    priorities = ("VIOLATED", "UNSUPPORTED", "REVIEW_REQUIRED")
    verdict = next((name for name in priorities if name in states), "REQUIREMENTS_SATISFIED")
    unmet = {r["id"]: r["check"] for r, f in zip(rules, findings, strict=True) if f["state"] != "SATISFIED"}
    source = review.get("sourceGoalState", "REQUIREMENTS_SATISFIED")
    blocked = {source, verdict} & {"VIOLATED", "UNSUPPORTED"}
    pending = ("REVIEW_REQUIRED" in (source, verdict)
               or any(item["severity"] in {"REQUIRED", "HIGH"} for item in review["reviewItems"]))
    expected_exit = 4 if blocked else 3 if pending else 0
    require(states <= {"SATISFIED", *priorities} and review["state"] == verdict
            and canonical(review["unmetChecks"]) == canonical(unmet)
            and source in {"REQUIREMENTS_SATISFIED", *priorities}
            and bool(review.get("unmetSourceRequirements")) == (source != "REQUIREMENTS_SATISFIED")
            and review["exitCode"] == expected_exit,
            "Unverified independent review")
    intent = loads(read(attempt / "proposal.json"))["response"]["normalizedIntent"]
    expected, observation = assess_plan(review, plans, operations, intent=intent, declared=trial.declared,
                                        aliases=aliases, allowed_parameters=trial.allowed_parameters,
                                        ambiguous=ambiguous, plan_probe=trial.plan_probe)
    optional = {"unexpectedParameters", "declaredOperations", "sourceGoalState", "simulatedWorlds"}
    require(row.keys() & optional == expected.keys() & optional
            and canonical({k: row.get(k) for k in expected}) == canonical(expected),
            "Unverified independent review")
    simulation = folder / "plan-outcomes.json"
    if observation is None:
        require(not simulation.exists(), "Unverified independent review")
    else:
        require(observation["worlds"] and read(simulation) == canonical(observation), "Unverified independent review")
    return review


def _terminal_stage(status, last):
    if status in {"plan-simulated", "plan-outcomes-failed"}:
        return "simulation"
    if status in ASSESSED_PLANS:
        return "assessment"
    if status in {"budget-exhausted", "repair-limit", "unchanged-proposal"}:
        return "host"
    return "compiler" if last["status"] == "reviewed" else "provider"


def _record_diagnostics(groups, category, row, attempts, budget):
    """Only field names and labels fixed here can leave the verified ledger."""
    group = groups.setdefault(category, dict(dispatches=0, repairs=0, inputTokens=0, outputTokens=0,
                                             reservedTokens=0, providerLatencyMs=0, atOutputLimit=0,
                                             terminalStages=Counter()))
    group["terminalStages"][_terminal_stage(row["status"], attempts[-1])] += 1
    group["dispatches"] += len(attempts)
    group["repairs"] += len(attempts) - 1
    for attempt in attempts:
        usage = attempt["usage"]
        group["providerLatencyMs"] += attempt["latencyMs"]
        group["inputTokens"] += usage["input_tokens"]
        group["outputTokens"] += usage["output_tokens"]
        group["reservedTokens"] += attempt["reservedTokens"]
        group["atOutputLimit"] += usage["output_tokens"] == budget["maxOutputTokensPerCall"]
    if row["status"] == "provider-cannot-plan":
        group.setdefault("providerSignals", Counter())[_provider_signal(row["reason"])] += 1
    if category == "budgetExhausted":
        if row["status"] == "budget-exhausted":
            signal = "hostCalls" if len(attempts) >= budget["maxCalls"] else "hostReservation"
        elif row["status"] == "repair-limit":
            signal = "hostRepairs"
        else:
            signal = _provider_limit(row["reason"])
        group.setdefault("limitSignals", Counter())[signal] += 1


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
    code = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          env={**os.environ, "FLOW_AUTHORING_COUNT_TURNS": "1"}).returncode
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
    diagnostics, turns = {}, {}
    for row, trial in zip(rows, trials, strict=True):
        expected = "plan-simulated" if trial.plan_probe else "plan-verified"
        if row["status"] == "provider-error":
            raise HostError("Provider timed out" if row.get("reason") == "process-timeout"
                            else "Provider execution failed")
        require(row["status"] != "provider-budget-overrun", "Provider exceeded its budget")
        require(row["status"] == expected or row["status"] in MISSES, "Invalid plan measurement")
        fingerprint, attempts, frames = dispatch(out / trial.name / "session", config, compiler,
                                                trial.criteria["request"], row)
        review = None
        if row["status"] in ASSESSED_PLANS:
            review = _verify_assessment(out / trial.name, trial, row, aliases, attempts[-1])
        fingerprints.append(fingerprint)
        category = outcome(row, review)
        outcomes.append(category)
        _record_diagnostics(diagnostics, category, row, attempts, config["budget"])
        _aggregate_turns(turns, category, frames)
    calls = sum(group["dispatches"] for group in diagnostics.values())
    passed = outcomes.count("correct")
    require((code == 0) == (passed == len(rows)), "Inconsistent evaluator exit code")
    return (dict(passed=passed, countsByStatus=dict(counts), countsByOutcome=dict(Counter(outcomes)),
                 assessedPlans=sum(counts[key] for key in ASSESSED_PLANS),
                 variantRobustness=variant_robustness(batch, rows, outcomes),
                 dispatches=calls, repairs=calls - len(rows), diagnosticsByOutcome=diagnostics,
                 turnDiagnosticsByOutcome=turns),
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
