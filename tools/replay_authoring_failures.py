# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Remeasure failed plan-only trials from one digest-pinned live archive, emitting counts only."""
import argparse
from collections import Counter
import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from authoring_host.contracts import MAX_BYTES, canonical, digest, loads, read, require, validate_config


ACCEPTED = {"plan-verified", "plan-simulated"}
REFUSALS = {
    "The generated argument does not reference a supplied literal.": "refusal-missing-literal",
    "A system input requires supplied literal data.": "refusal-missing-literal",
    "Every record needs a supplied literal for each column.": "refusal-missing-literal",
    "The number of declarations around a retry needs clarification or correction.": "refusal-count-unresolved",
    "The sketch must preserve the independent source declarations.": "refusal-count-conflict",
    "Changed the number of source operations.": "refusal-count-conflict",
    "The source does not uniquely identify the retry placement.": "refusal-layout-ambiguous",
    "Too many possible retry placements. Supply an explicit operation layout.": "refusal-layout-limit",
    "The workflow sketch contains an invalid statement.": "refusal-sketch-syntax",
    "Expected named parameters.": "refusal-sketch-syntax",
    "Only catalog calls and declared workflow controls are supported.": "refusal-sketch-syntax",
    "The workflow must preserve the complete source procedure.": "refusal-outline",
    "Changed the selected source operation.": "refusal-outline",
    "Unexpected operation in the source outline.": "refusal-outline",
    "The source-bound workflow could not be completed.": "refusal-binding",
    "A translated term can only describe a declared semantic operand.": "refusal-translation",
    "A translated expected state requires a short English term.": "refusal-translation",
    "Conflicting translations of the same semantic state.": "refusal-translation",
    "The request supplies the essential information. Omit unnecessary optional fields.": "refusal-terminal",
    "No supported operation was identified in the request.": "refusal-inventory",
    "A retained operation consumes a result from a duplicate occurrence. Correct its producer explicitly.": "refusal-reference",
    "An input needs a compatible visible source result.": "refusal-reference",
    "Ambiguous instruction for a returned value.": "refusal-reference",
    "Conflicting input bindings for a requested result.": "refusal-reference",
    "The source instruction does not supply a required operation input.": "refusal-binding",
    "The source does not establish an unambiguous object for this operation.": "refusal-binding",
    "A source input has no unambiguous binding.": "refusal-binding",
    "A repair cannot discard or replace a source-bound object.": "refusal-binding",
    "The operation must use its own record's input values.": "refusal-binding",
    "Each retained occurrence needs its own source instruction.": "refusal-binding",
    "An operation in the workflow lacks a source instruction.": "refusal-binding",
    "A local failure action cannot move to another source operation.": "refusal-handler",
    "Every local failure action needs its own protected operation.": "refusal-handler",
    "Each independent source retry requires its own local failure action.": "refusal-handler",
    "Changed the source failure boundary or disposition.": "refusal-handler",
    "A single handler cannot both continue and rethrow its failure.": "refusal-recovery",
    "A conditional continuation needs an explicit control region.": "refusal-recovery",
    "A recovery instruction needs a source clause.": "refusal-recovery",
    "A stop or conditional instruction cannot authorize unconditional recovery.": "refusal-recovery",
    "The cited clause does not confirm unconditional recovery.": "refusal-recovery",
    "Recovery requires an exact instruction outside parameter values.": "refusal-recovery",
    "Every retry region needs its own source policy.": "refusal-retry-policy",
    "Two active source policies cannot claim the same retry region.": "refusal-retry-policy",
    "Preserve the policy attached to the named source operand.": "refusal-retry-policy",
    "Identical retry bodies need unambiguous source policy positions.": "refusal-retry-policy",
    "Changed the source retry boundary or policy.": "refusal-retry-policy",
    "Confirm the total attempts and interval before repeating the operation.": "refusal-retry-policy",
}
REVIEW_VERDICTS = {
    "missing operation": "review-missing",
    "extra operation or argument": "review-extra",
    "wrong operand or result": "review-operand",
    "wrong order or control": "review-order",
    "changed display text": "review-display",
    "used excluded resource": "review-exclusion",
}


def refusal_category(reason):
    """Only recognize provider diagnostics. Never forward a phase, name, or quoted clause."""
    if not isinstance(reason, str) or not 1 <= len(reason) <= 1000:
        return "refusal-other"
    review = "Correct these source discrepancies: "
    if reason.startswith(review):
        # A repair can list several findings. Only the leading verdict precedes untrusted text.
        verdict, _, evidence = reason[len(review):].partition(": ")
        return REVIEW_VERDICTS.get(verdict, "refusal-other") if evidence else "refusal-other"
    if reason.startswith(("Insufficient remaining output budget for ", "The model reached its response limit during ")):
        return "refusal-output-budget"
    if reason.startswith("The workflow needs the retry around the work requested in: "):
        return "refusal-retry-policy"
    if reason.startswith(("Source operations missing: ", "Use the requested installed operations: ")):
        return "refusal-inventory"
    if reason.startswith(("Source controls missing: ", "Expected controls ")):
        return "refusal-controls"
    if reason.startswith(("Use an earlier result assigned in this scope.", "Resolve the returned values as references")):
        return "refusal-reference"
    if re.match(r"\w+\.\w+ needs an exact supplied value\.", reason):
        return "refusal-missing-literal"
    if re.match(r"\w+ (?:requires |has no field |occurrence [0-9]+\.)", reason):
        return "refusal-signature"
    if reason.startswith(("The source clause does not supply ", "Use source-supported values or producing results for: ",
                          "The request does not resolve the literal and returned value for ", "Resolve the source identifier for ")):
        return "refusal-binding"
    if re.fullmatch(r"The number of requested \w+ operations needs clarification or correction\.", reason):
        return "refusal-count-unresolved"
    if re.fullmatch(r"\w+\.\w+ was copied from a different source occurrence\.", reason):
        return "refusal-binding"
    return REFUSALS.get(reason, "refusal-other")


def failure_counts(rows, out):
    """Count each failed trial once. Never expose a free-form reason, selector or requirement ID."""
    counts = Counter()
    for row in rows:
        status = row["status"]
        if status in ACCEPTED:
            continue
        if status == "provider-cannot-plan":
            bucket = refusal_category(row.get("reason"))
        elif status == "properties-failed":
            review = loads(read(out / row["id"] / "review.json"))
            ambiguous = any(item.get("code") in ("FIDELITY_AMBIGUOUS_OPERATION", "FIDELITY_AMBIGUOUS_PRODUCER")
                            for item in review["requirements"])
            bucket = "ambiguous-match" if ambiguous else "properties-failed"
        elif status in {"compiler-error", "review-error", "review-required", "provider-error", "awaiting-user"}:
            bucket = status
        else:
            bucket = "other"
        counts[bucket] += 1
    return counts


def member(archive, name):
    """Read only named evidence. Never unpack paths or execute archived configuration."""
    info = archive.getinfo(name)
    require(info.file_size <= MAX_BYTES, "Oversized archive member")
    return archive.read(info)


def failed_trials(archive):
    names = archive.namelist()
    require(len(names) == len(set(names)), "Duplicate archive member")
    report = loads(member(archive, "report.json"))
    portfolio = member(archive, "heldout.json")
    require(report["mode"] == "live" and digest(portfolio) == report["portfolioSha256"],
            "Expected the original live portfolio")
    cases = loads(portfolio)["scenarios"]
    require(all(not case.keys() & {"checkoutWorlds", "target", "nativeProbe", "expectedClarification"}
                for case in cases), "Only independent plan measurements can be replayed")
    rows = report["trials"]
    ids = [row["id"] for row in rows]
    require(all(re.fullmatch(r"[a-z][a-z0-9-]{0,62}-[1-9][0-9]?", name) for name in ids),
            "Invalid trial identifier")
    expected = [f"{case['id']}-{i}" for case in cases for i in range(1, len(case["goals"]) + 1)]
    require(ids == report["selectedTrialIds"] == expected
            and len(set(ids)) == len(ids) == report["planned"] == report["portfolioTrials"]
            and Counter(row["status"] for row in rows) == report["countsByStatus"],
            "Incomplete measurement")
    failed = [row["id"] for row in rows if row["status"] not in ACCEPTED]
    require(1 <= len(failed) <= 6, "Expected between one and six failures")
    return portfolio, failed


def dispatch(fetch):
    request = loads(fetch("request.json"))
    payload = loads(fetch("attempt-000/provider-request.json"))
    state = loads(fetch("state.json"))
    require(len(state["attempts"]) == 1 and state["evidenceKind"] == "live"
            and canonical(payload["input"]["request"]) == canonical(request),
            "Expected one live dispatch for the recorded request")
    del payload["effect_id"]
    return digest(canonical([state["provider"], payload]))


def replay(args, root):
    with args.archive.open("rb") as source:
        require(hashlib.file_digest(source, "sha256").hexdigest() == args.sha256, "Archive digest mismatch")
        with ZipFile(source) as archive:
            portfolio, failed = failed_trials(archive)
            recorded = {}
            for name in failed:
                recorded[name] = dispatch(lambda path: member(archive, f"{name}/session/{path}"))

    config = validate_config(loads(read(args.config)))
    require(config["provider"]["id"] == "local-gguf" and not config["provider"]["credentialEnv"],
            "Use local inference without credentials")
    config["budget"].update(maxCalls=1, maxRepairs=0)
    settings, inputs, out = root / "config.json", root / "portfolio.json", root / "results"
    settings.write_bytes(canonical(config))
    inputs.write_bytes(portfolio)
    command = [sys.executable, Path(__file__).with_name("evaluate_goal_scenarios.py"),
               "--author", args.author, "--config", settings, "--portfolio", inputs, "--out", out]
    for name in failed:
        command.extend(["--trial", name])
    status = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    require(status in (0, 4), "Evaluator failed")
    report = loads(read(out / "report.json"))
    require(report["mode"] == "live" and report["portfolioSha256"] == digest(portfolio)
            and Counter(row["id"] for row in report["trials"]) == Counter(failed),
            "Replay is incomplete")
    for name in failed:
        session = out / name / "session"
        current = dispatch(lambda path: read(session / path))
        require(current == recorded[name], "Public provider input changed")
    passed = sum(row["status"] in ACCEPTED for row in report["trials"])
    require((status == 0) == (passed == len(failed)), "Evaluator status mismatch")
    print(json.dumps({"failureCounts": failure_counts(report["trials"], out)}, sort_keys=True))
    return {"selected": len(failed), "passed": passed, "failed": len(failed) - passed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--author", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    # Do not publish case identifiers, captured inputs, model replies or exceptions.
    try:
        with tempfile.TemporaryDirectory() as work:
            result = replay(args, Path(work))
    except Exception:
        sys.exit("Replay unavailable. Archive integrity, evaluator or input comparison failed.")
    print(json.dumps(result))
    sys.exit(4 if result["failed"] else 0)
