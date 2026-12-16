# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Placement evidence for scoped drafts. Only the compiler may authorize rendering."""
from collections import defaultdict

from . import infrastructure
from .contracts import canonical, digest, loads, read, require

PLAN = "workflow-execution-plan-set.json"
MANIFEST = "target-manifest.json"
SELECTION = "target-selection-evidence.json"
READINESS = "target-render-readiness.json"


def _actions(manifest):
    """Match original task identities, never sanitized step IDs, rendered names or list positions."""
    result = defaultdict(list)

    def visit(job, steps):
        for step in steps:
            if step["type"] == "action":
                result[step["metadata"]["sourceTask"]].append((job, step))
            visit(job, step.get("children", []))

    for job in manifest["jobs"]:
        visit(job, job["steps"])
    return result


def _projection(task, field, expected, target, actions, executable):
    if actions is None:
        return "unavailable", None
    matches = actions.get(task["id"], [])
    if len(matches) != 1:
        return "ambiguous" if matches else "unavailable", None
    job, step = matches[0]
    if any(step.get(key) != task.get(key) for key in ("module", "action", "target")):
        return "conflict", job["id"]
    metadata = job["metadata"] if field == "executionEnvironment" else step["metadata"]
    selected = metadata.get(field)
    if selected is not None and selected != expected:
        return "conflict", job["id"]
    payload = step.get("rendererPayload") or {}
    binding = payload.get("bindings", {}).get(field)
    parameter = step["params"].get(field)
    if parameter is not None and parameter != expected:
        return "conflict", job["id"]
    if binding is None:
        return "unavailable", job["id"]
    if (payload.get("target") != target or binding.get("kind") != "TASK_PARAMETER" or
            binding.get("name") != field or binding.get("defaultValue") is not None or
            binding.get("resolutionStatus") != "RESOLVED" or binding.get("value") != task["inputs"].get(field)):
        return "conflict", job["id"]
    if selected != expected or parameter != expected or not payload.get("reference") or not payload.get("evidenceReference"):
        return "unavailable", job["id"]
    if not executable or step["materialization"]["status"] != "NATIVE":
        return "review-only", job["id"]
    return "matched", job["id"]


def assess(scope, plans, review, projection=None, *, rendered=False):
    """Correlate a single compiler invocation with the independently reconstructed operator decisions."""
    tasks, mismatch = infrastructure.match_candidate(scope, plans)
    if mismatch:
        return None, mismatch
    target = scope["orchestrationTarget"]
    require(review.get("target") == target and review["renderRequested"] is rendered
            and review["renderAuthorized"] is rendered, "Unexpected target or rendering decision for placement review")
    plan = plans["workflows"][0]["canonicalPlan"]
    actions, executable = None, False
    if projection is not None:
        manifest, selection, readiness = projection
        require(target and all(item["target"] == target for item in projection) and selection["explicit"] is True
                and manifest["flowName"] == plan["flowName"] == selection["flowName"]
                and selection["planVersion"] == plan["planVersion"], "Projection belongs to a different plan or target")
        disposition = {"EXECUTABLE": "executable", "REVIEW_ONLY": "review_only", "FAIL_FAST": "blocked"}
        require(disposition.get(readiness["mode"]) == review["targetDisposition"], "Target readiness and compiler review differ")
        executable = readiness["mode"] == "EXECUTABLE" and review["exitCode"] == 0
        actions = _actions(manifest)
    elif review["targetDisposition"] in ("review_only", "executable"):
        require(False, "Compiler target preview is missing")
    rows = []
    for index, (operation, task) in enumerate(zip(scope.get("operations", [scope]), tasks), 1):
        for field in infrastructure.PLACEMENT_FIELDS.values():
            expected = operation.get(field)
            if expected is None:
                continue
            # match_candidate has already decoded and compared the exact literal input map.
            bound = operation["parameters"].get(field) == expected and field in task["inputs"]
            status, job = _projection(task, field, expected, target, actions, executable)
            rows.append(dict(operation=index, nodeId=task["id"], binding=operation["selectedBinding"],
                             role=field, expected=expected, graph="matched" if bound else "unavailable",
                             projection=status, jobId=job))
    conflict = any(r["projection"] in ("conflict", "ambiguous") for r in rows)
    complete = bool(rows) and all(r["graph"] == r["projection"] == "matched" for r in rows)
    state = "conflict" if conflict else "matched" if complete else "incomplete" if rows else "not-applicable"
    report = dict(formatVersion=1, state=state, scopeSha256=digest(canonical(scope)), graphDigest=review["graphDigest"],
                  proposalSha256=review["inputSource"]["sha256"], target=target, targetDisposition=review["targetDisposition"],
                  roles=rows, renderAuthorized=rendered)
    return report, "The target contradicts the selected placement or repeats a scoped task." if conflict else None


def inspect(directory, scope, review, *, rendered=False):
    hashes = {}

    def evidence(name):
        require(name in review["artifacts"], "Missing compiler evidence for placement review")
        data = read(directory / name)
        hashes[name] = digest(data)
        return loads(data)

    plans = evidence(PLAN)
    projection = None
    names = (MANIFEST, SELECTION, READINESS)
    if any(name in review["artifacts"] for name in names):
        projection = tuple(evidence(name) for name in names)
    report, mismatch = assess(scope, plans, review, projection, rendered=rendered)
    if report:
        report["evidenceSha256"] = hashes
    return report, mismatch
