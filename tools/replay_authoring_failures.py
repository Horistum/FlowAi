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
    "The number of declarations around a retry needs clarification or correction.": "refusal-operation-count",
    "The sketch must preserve the independent source declarations.": "refusal-operation-count",
    "The source does not uniquely identify the retry placement.": "refusal-operation-count",
}


def failure_counts(rows, out):
    """Count each failed trial once. Never expose a free-form reason, selector or requirement ID."""
    counts = Counter()
    for row in rows:
        status = row["status"]
        if status in ACCEPTED:
            continue
        if status == "provider-cannot-plan":
            reason = row.get("reason")
            bucket = REFUSALS.get(reason, "refusal-other") if isinstance(reason, str) else "refusal-other"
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
