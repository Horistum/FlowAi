# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Validate live reports once per shard, then decide coverage and measured quality separately."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

from authoring_host.contracts import HostError, canonical, digest, integer, keys, loads, read, require
from authoring_replays import PUBLIC, REGISTRY, ROOT, select, valid_hash, valid_id
from compare_authoring_providers import ASSESSED_PLANS, MISSES
from evaluate_goal_scenarios import shard_trials

CONDITIONS = ("compilerDigest", "modelSha256", "budgetSha256", "profileSha256")
OUTCOMES = {"correct", "refusal", "incorrectPlan", "ambiguity", "budgetExhausted"}
PAIR_KEYS = ("bothPassed", "bothFailed", "gained", "regressed")
UNAVAILABLE = {"archive-expired", "archive-identity", "archive-origin", "archive-download",
               "archive-missing", "archive-service", "archive-recovery", "batch-integrity", "setup-failed",
               "evaluation-failed", "invalid-evidence"}
PLAN_PASSES = {"plan-verified", "plan-simulated"}


def identity(job, run, base, head):
    require(valid_id(run) and all(re.fullmatch(r"[a-f0-9]{40}", x) for x in (base, head)), "Bad revision")
    return dict(version=1, job=job, run=run, base=base, head=head)


def counts(table, labels, total):
    require(isinstance(table, dict) and table.keys() <= set(labels), "Unknown count")
    for value in table.values():
        integer(value, 0, total)
    require(sum(table.values()) == total, "Inconsistent total")


def check_pairs(pairs, n, base, candidate):
    keys(pairs, PAIR_KEYS)
    counts(pairs, PAIR_KEYS, n)
    integer(base, 0, n)
    integer(candidate, 0, n)
    require(pairs["bothPassed"] + pairs["regressed"] == base
            and pairs["bothPassed"] + pairs["gained"] == candidate, "Inconsistent comparison")


def paired_result(report, context, portfolio, trials):
    job = context["job"]
    integer(report["formatVersion"], 1, 1)
    n = report["planned"]
    integer(n, 1, 1024)
    integer(report["selected"], n, n)
    integer(report["total"], n, 1024 if job["suite"] == "archive" else n)
    require(valid_hash(report["portfolioSha256"]), "Invalid portfolio")
    if job["suite"] != "archive":
        require(report["portfolioSha256"] == portfolio == job.get("digest", portfolio), "Changed portfolio")
        require(trials == str(n), "Incomplete portfolio")
    else:
        integer(n, 1, 6)
    settings = {key: report[key] for key in CONDITIONS}
    require(all(valid_hash(value) for value in settings.values()), "Missing comparison conditions")
    # Cross-check the transition table against both marginals and the paired verdict.
    before, after, groups = Counter(), Counter(), Counter()
    require(report["transitions"].keys() <= OUTCOMES, "Unexpected transition")
    for left, targets in report["transitions"].items():
        require(targets.keys() <= OUTCOMES, "Unexpected transition")
        for right, value in targets.items():
            integer(value, 1, n)
            before[left] += value
            after[right] += value
            key = ("bothPassed" if left == right == "correct" else "regressed" if left == "correct"
                   else "gained" if right == "correct" else "bothFailed")
            groups[key] += value
    for side, expected, commit in (("base", before, context["base"]), ("candidate", after, context["head"])):
        result = report[side]
        counts(result["countsByOutcome"], OUTCOMES, n)
        statuses = result["countsByStatus"]
        counts(statuses, MISSES | PLAN_PASSES, n)
        assessed = sum(statuses.get(k, 0) for k in ASSESSED_PLANS)
        integer(result["assessedPlans"], assessed, assessed)
        require(sum(statuses.get(k, 0) for k in PLAN_PASSES) == expected["correct"],
                "Status counts disagree")
        require(result["commit"] == commit and result["countsByOutcome"] == dict(expected),
                "Comparison lineage mismatch")
        integer(result["passed"], expected["correct"], expected["correct"])
    check_pairs(report["pairs"], n, before["correct"], after["correct"])
    require(all(report["pairs"][key] == groups[key] for key in PAIR_KEYS), "Inconsistent transitions")
    return dict(planned=n, passed=after["correct"], baseline=before["correct"], pairs=report["pairs"],
                conditions=settings, portfolioSha256=report["portfolioSha256"])


def public_partition(job):
    raw = read(ROOT / "conformance/goal-scenarios" / (job["suite"] + ".json"))
    cases = loads(raw)["scenarios"]
    trials = []
    for case in cases:
        target = next((status for key, status in (
            ("expectedClarification", "clarification-verified"), ("checkoutWorlds", "checkout-verified"),
            ("nativeProbe", "native-verified"), ("target", "exported"), ("planProbe", "plan-simulated"))
            if case.get(key)), "plan-verified")
        trials.extend((f"{case['id']}-{i}", target) for i in range(1, len(case["goals"]) + 1))
    return digest(raw), len(trials), shard_trials(trials, job["shard"])


def public_result(report, job):
    sha, total, expected = public_partition(job)
    n = len(expected)
    integer(report["portfolioTrials"], total, total)
    integer(report["planned"], n, n)
    rows = report["trials"]
    require(report["mode"] == "live" and report["portfolioSha256"] == sha
            and report["selectedTrialIds"] == [name for name, _ in expected]
            and len(rows) == n, "Wrong public partition")
    passed = 0
    for row, (name, success) in zip(rows, expected, strict=True):
        status = row["status"]
        require(row["id"] == name, "Changed public trial")
        if success == "clarification-verified":
            require(status in (success, "clarification-mismatch")
                    and row["sessionStatus"] in MISSES | {"plan-ready-for-review"}
                    and (status != success or row["sessionStatus"] == "awaiting-user"),
                    "Clarification evidence unavailable")
        elif status == "export-withheld":
            require(success in {"exported", "checkout-verified", "native-verified"}
                    and type(row["exitCode"]) is int and row["exitCode"] in (3, 4), "Export failed")
        elif status == "runtime-failed":
            require(success in {"checkout-verified", "native-verified"} and row.get("runtimeMismatch") is True,
                    "Unexpected runtime result")
        else:
            require(status == success or status in MISSES, "Public evidence is unavailable")
        passed += status == success
    require(canonical(report["countsByStatus"]) == canonical(Counter(row["status"] for row in rows)),
            "Public counts disagree")
    return dict(planned=n, passed=passed, portfolioSha256=sha)


def measure(context, root, source, code, portfolio, trials):
    if source != "ready":
        return dict(context, status=source if source in UNAVAILABLE else "setup-failed")
    if code not in ("0", "4"):
        return dict(context, status="evaluation-failed" if code else "setup-failed")
    try:
        job = context["job"]
        if job["suite"] in PUBLIC:
            result = public_result(loads(read(root / "report.json")), job)
        else:
            result = paired_result(loads(read(root / "comparison.json")), context, portfolio, trials)
        require((code == "0") == (result["passed"] == result["planned"]), "Contradictory exit code")
        return dict(context, status="measured", **result)
    except (HostError, OSError, TypeError, KeyError, AttributeError, ValueError):
        return dict(context, status="invalid-evidence")


def validate(receipt, context):
    """Treat downloaded artifacts as untrusted. Never copy free text to the job summary."""
    require(isinstance(receipt, dict) and all(canonical(receipt[k]) == canonical(v) for k, v in context.items()),
            "Foreign measurement")
    required = (*context, "status")
    if receipt["status"] in UNAVAILABLE:
        keys(receipt, required)
        return
    require(receipt["status"] == "measured", "Invalid status")
    required += ("portfolioSha256", "planned", "passed")
    job = context["job"]
    n = receipt["planned"]
    integer(n, 1, 1024)
    integer(receipt["passed"], 0, n)
    sha = receipt["portfolioSha256"]
    require(valid_hash(sha), "Invalid portfolio")
    if job["suite"] in PUBLIC:
        keys(receipt, required)
        expected, _, partition = public_partition(job)
        require(sha == expected and n == len(partition), "Changed public partition")
    else:
        keys(receipt, (*required, "baseline", "pairs", "conditions"))
        keys(receipt["conditions"], CONDITIONS)
        require(all(valid_hash(v) for v in receipt["conditions"].values()), "Bad comparison conditions")
        check_pairs(receipt["pairs"], n, receipt["baseline"], receipt["passed"])
        if job["suite"] == "repeat":
            require(sha == job["digest"], "Changed repeat")


def assess(plan, directory, run, base, head, workers):
    expected = {f"measurement-{job['suite']}-{job['index']}": job for job in plan}
    require(len(expected) == len(plan) and expected, "Invalid measurement plan")
    coverage = workers == "success"
    quality = True
    compared = set()
    settings = set()
    totals = {"Public": Counter(), "Independent": Counter()}
    lines = ["| Cohort | Evidence | Candidate | Base | Gained | Regressed |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for folder in directory.iterdir():
        if folder.name not in expected:
            coverage = False
            lines.append("| Unexpected artifact | rejected | – | – | – | – |")
    for name, job in expected.items():
        key = job["suite"] + " " + job["index"]
        folder = directory / name
        try:
            path = folder / "receipt.json"
            require(folder.is_dir() and not folder.is_symlink() and path.is_file() and not path.is_symlink()
                    and list(folder.iterdir()) == [path], "Missing or duplicate evidence")
            row = loads(read(path))
            validate(row, identity(job, run, base, head))
            status = row["status"]
            if status == "measured" and job["suite"] not in PUBLIC:
                require(row["portfolioSha256"] not in compared, "Duplicate portfolio")
                compared.add(row["portfolioSha256"])
                settings.add(canonical(row["conditions"]))
        except (HostError, OSError, KeyError, TypeError, ValueError):
            status = "missing-or-invalid-receipt"
        if status != "measured":
            coverage = False
            lines.append(f"| {key} | {status} | – | – | – | – |")
            continue
        n, passed = row["planned"], row["passed"]
        quality &= n == passed
        bucket = totals["Public" if job["suite"] in PUBLIC else "Independent"]
        bucket.update(planned=n, passed=passed)
        baseline = gains = regressions = "–"
        if "pairs" in row:
            baseline = f"{row['baseline']}/{n}"
            gains, regressions = row["pairs"]["gained"], row["pairs"]["regressed"]
            bucket.update(baseline=row["baseline"], gained=gains, regressed=regressions)
        lines.append(f"| {key} | measured | {passed}/{n} | {baseline} | {gains} | {regressions} |")
        if job["suite"] == "heldout":
            lines.append(f"| Replay-Batch | {run} | sha256 | {row['portfolioSha256']} | – | – |")
    if len(settings) != 1:
        coverage = False
        lines.append("\nIndependent comparison conditions are missing or inconsistent.")
    if workers != "success":
        lines.append("\nAt least one worker failed to complete.")
    for name, group in totals.items():
        if not group["planned"]:
            quality = False
        lines.append(f"\n{name} measured trials passed {group['passed']}/{group['planned']}.")
        if name == "Independent":
            lines.append(f"Base passed {group['baseline']}/{group['planned']}. "
                         f"Gained {group['gained']}. Regressed {group['regressed']}.")
    lines.append("\nCoverage requires every planned receipt. Quality requires every measured trial to pass. "
                 "Both checks must pass for promotion.")
    return {"coverage": coverage, "quality": quality}, "\n".join(lines)


def main(action):
    env = os.environ
    registry = loads(read(REGISTRY))
    plan = select(registry, json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes()), env["GITHUB_REPOSITORY"])
    run, base, head = env["GITHUB_RUN_ID"], env["BASE_SHA"], env["HEAD_SHA"]
    directory = Path(env["RUNNER_TEMP"]) / "measurements"
    if action == "record":
        job = loads(env["JOB_SPEC"].encode())
        require(job in plan, "Unplanned measurement")
        row = measure(identity(job, run, base, head), Path(env["RUNNER_TEMP"]) / "live-results",
                      env["SOURCE_STATUS"], env["MEASURE_CODE"], env["PORTFOLIO"], env["TRIALS"])
        directory.mkdir()
        (directory / "receipt.json").write_bytes(canonical(row))
        message = row["status"]
        if message == "measured":
            message += f" · candidate passed {row['passed']}/{row['planned']}."
        # Surface confirmed misses as soon as the worker finishes. Preserve the
        # distinction between completed measurements and operational failures.
        cohort = f"{job['suite']} {job['index']}"
        if row["status"] != "measured":
            print(f"::warning title=Incomplete measurement::{cohort} · {message}")
        elif row["passed"] < row["planned"]:
            print(f"::warning title=Quality check will fail::{cohort} · {message}")
        print(message)
        with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
            print(message, file=out)
        # A known archive gap is reported by coverage. Unexpected execution
        # failures also fail the worker and suppress the unverified report.
        return 0 if row["status"] in {"measured", "archive-missing", "archive-expired"} else 1
    require(action in ("coverage", "quality"), "Unknown check")
    require(loads(env["SELECTED"].encode()) == plan, "Selection changed")
    result, summary = assess(plan, directory, run, base, head, env["WORKERS"])
    with open(env["GITHUB_STEP_SUMMARY"], "a") as out:
        print(f"## Measurement {action}\n\n{summary}", file=out)
    print(summary)
    return 0 if result[action] else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except (HostError, KeyError, OSError, ValueError, TypeError, IndexError):
        sys.exit("Measurement evidence unavailable. Check selection and worker status.")
