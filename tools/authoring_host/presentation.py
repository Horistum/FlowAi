# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Public session view for interactive clients. Only published artifacts are linked."""
import json

from . import infrastructure, release_reference
from .contracts import digest, loads, read, require, verify_inventory


def display_value(value):
    text = json.dumps(value, ensure_ascii=False, separators=(", ", ": "))
    # A provider can return arbitrary strings, including terminal control characters.
    printable = "".join(char if char.isprintable() else ascii(char)[1:-1] for char in text)
    return printable[1:-1] if isinstance(value, str) else printable


def describe_selector(selector):
    return " ".join([display_value(selector["capability"]), *(
        f"{display_value(k)}={display_value(v)}" for k, v in selector["parameters"].items())])


def child_blocks(statement):
    return [key for key in ("then", "otherwise", "body", "onFailure") if isinstance(statement.get(key), list)]


def workflow_operations(workflow):
    """Visit authored operations, including both ordinary and failure paths."""
    def visit(statements):
        for statement in statements:
            if "capability" in statement:
                yield statement
            for key in child_blocks(statement):
                yield from visit(statement[key])

    yield from visit(workflow.get("body", workflow.get("steps", [])))


def proposed_arguments(intent, capabilities):
    """Describe the authored literals for a mismatch without using them to judge fidelity."""
    for workflow in intent["workflows"]:
        for step in workflow_operations(workflow):
            if step["capability"] in capabilities:
                yield (f"{display_value(workflow['name'])}/{display_value(step['id'])} "
                       + describe_selector({"capability": step["capability"], "parameters": step.get("params", {})}))


def load_session(directory):
    state = loads(read(directory / "state.json"))
    verify_inventory(directory, state)
    return state


def session_exit(status):
    if status == "accepted":
        return 0
    return 3 if status in ("plan-ready-for-review", "awaiting-user", "awaiting-discovery-review", release_reference.STATUS, infrastructure.READY) else 4


def session_view(directory, state):
    request = loads(read(directory / "request.json"))
    if state["status"] == release_reference.STATUS:
        return release_reference.view(directory, request)
    result = {"goal": request["userText"], "status": state["status"], "provider": state["provider"],
              "evidenceKind": state["evidenceKind"]}
    if state.get("reviewerRevisions"):
        result["reviewerRevisions"] = len(state["reviewerRevisions"])
    answered = len(state.get("answers", [])) - len(state.get("reviewerRevisions", []))
    if answered:
        result["answeredDecisions"] = answered
    if review := state.get("infrastructureReview"):
        result["infrastructureScope"] = review["scope"]
        if state["status"] == infrastructure.READY:
            result["continueWith"] = ["flow-author", "plan", "--from-scope", str(directory), "--config", "CONFIG", "--out", "NEW_DIRECTORY"]
        if review["reason"]:
            result["reason"] = review["reason"]
    unconsumed = loads(read(directory / "contracts.json")).get("unconsumedSourceClauses")
    if unconsumed:
        result["unconsumedSourceClauses"] = unconsumed
    if state["pending"]:
        result["questions"] = state["pending"]
    if not state["attempts"]:
        return result
    attempt = state["attempts"][-1]
    if "diagnostic" in attempt:
        result["failure"] = attempt["diagnostic"]
        if "failurePhase" in attempt:
            result["failurePhase"] = attempt["failurePhase"]
    elif state["status"] == "provider-error":
        result["failure"] = attempt["status"]
        if "providerReturnCode" in attempt:
            result["providerReturnCode"] = attempt["providerReturnCode"]
    if "reason" in attempt:
        result["reason"] = attempt["reason"]
    if "discoveryReviewPacket" in attempt:
        result["discoveryReviewFile"] = str(directory / attempt["discoveryReviewPacket"])
    if "review" not in attempt:
        return result
    review = attempt["review"]
    result.update({key: review[key] for key in
                   ("semanticAcceptance", "requestFidelity", "renderAuthorized", "diagnostics", "targetDisposition")})
    result["graphDigest"] = review.get("graphDigest")
    folder = directory / attempt["directory"]
    result["reviewFile"] = str(folder / "review/proposal-review.json")
    if "placementReview" in attempt:
        name = attempt["directory"] + "/placement-review.json"
        require(attempt["placementReview"] == name and name in state["files"], "Missing placement review")
        data = read(directory / name)
        receipt = loads(data)
        require(digest(data) == state["files"][name] and receipt["graphDigest"] == review["graphDigest"]
                and receipt["proposalSha256"] == review["inputSource"]["sha256"]
                and all(state["files"].get(attempt["directory"] + "/review/" + key) == value
                        for key, value in receipt["evidenceSha256"].items()), "Placement review does not belong to this draft")
        result.update(placementReview=receipt, placementReviewFile=str(directory / name))
    for name in ("source-goal-review.json", "request-fidelity-review.json"):
        receipt = folder / "review" / name
        if str(receipt.relative_to(directory)) not in state["files"]:
            continue
        fidelity = loads(read(receipt))
        if fidelity.get("origin") == "SOURCE_DECLARED":
            result["sourceGoalReview"] = {"state": fidelity["state"], "unmet": [
                r["id"] for r in fidelity["requirements"] if r["state"] != "SATISFIED"]}
            break
    if review["semanticAcceptance"] == "accepted" and state["status"] != "scope-mismatch":
        proposal = folder / "proposal.json"
        response = loads(read(proposal))["response"]
        result.update(proposalFile=str(proposal), candidateIntent=response["normalizedIntent"],
                      reviewNotes={key: response["report"][key] for key in
                                   ("assumptions", "risks", "openQuestions", "missingDecisions", "explanation")
                                   if response["report"].get(key)},
                      planFile=str(folder / "review/workflow-execution-plan-set.json"))
    return result
