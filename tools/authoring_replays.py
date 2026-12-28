# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Select immutable regression cohorts and verify data identities before live measurement."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from authoring_host.contracts import HostError, canonical, digest, integer, keys, loads, read, require
from authoring_vault import origins

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / ".flow-agent/evidence/authoring-replays.json"
GENERATOR = ROOT / "tools/heldout_authoring.py"
PUBLIC = {"instruction-order": 1, "portfolio": 4, "authoring-transfer": 2, "authoring-generalization": 2}
# Bound simultaneous CPU jobs separately from total replay work.
MEASUREMENT_WORKERS = 8
MAX_PINS = 16
MAX_ARCHIVES = 6
PIN = re.compile(r"Replay-(Archive|Batch): ([1-9][0-9]{0,18}) sha256:([a-f0-9]{64})")


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value) is not None


def valid_hash(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def registered(registry):
    keys(registry, ("formatVersion", "python", "generatorSha256", "archives", "batches"))
    integer(registry["formatVersion"], 1, 1)
    require(registry["python"] == "3.12" and valid_hash(registry["generatorSha256"]), "Invalid generator identity")
    pins = {}
    for kind, suite in (("archives", "archive"), ("batches", "repeat")):
        require(isinstance(registry[kind], list), "Invalid replay group")
        for entry in registry[kind]:
            keys(entry, ("id", "sha256"))
            index, checksum = entry["id"], entry["sha256"]
            require(valid_id(index) and valid_hash(checksum) and index not in pins, "Invalid replay reference")
            pins[index] = (suite, checksum)
    check_limits(pins)
    return pins


def check_limits(pins):
    require(len(pins) <= MAX_PINS and sum(s == "archive" for s, _ in pins.values()) <= MAX_ARCHIVES,
            "Replay matrix exceeds the bounded job count")
    require(len(set(pins.values())) == len(pins), "A cohort cannot count twice")


def select(registry, event, repository):
    pins = registered(registry)
    pr = event.get("pull_request")
    if pr is not None:
        require(pr["head"]["repo"]["full_name"] == repository, "Replays require a same-repository branch")
        seen = set()
        for line in (pr.get("body") or "").splitlines():
            if not line.lstrip().startswith(("Replay-Archive:", "Replay-Batch:")):
                continue
            match = PIN.fullmatch(line)
            require(match is not None, "Malformed replay reference")
            kind, index, checksum = match.groups()
            item = ("archive" if kind == "Archive" else "repeat", checksum)
            require(index not in seen and pins.setdefault(index, item) == item, "Conflicting replay reference")
            seen.add(index)
        check_limits(pins)
    # Give public checks room in the first wave alongside the longest paired
    # comparisons. Preserve the order of public partitions and each replay kind.
    public = [dict(suite=suite, shard=f"{i}/{total}", index=str(i))
              for suite, total in PUBLIC.items() for i in range(1, total + 1)]
    paired = [dict(suite="heldout", index="1")]
    archives = []
    for index, (suite, checksum) in pins.items():
        cohort = dict(suite=suite, index=index, digest=checksum)
        if suite == "archive":
            archives.append(cohort)
        else:
            paired.append(cohort)
    half = MEASUREMENT_WORKERS // 2
    return public[:half] + paired[:half] + public[half:] + paired[half:] + archives


def generate(registry, run, expected, output, *, generator=GENERATOR):
    """Use only the checked-out generator. Keep all private bytes in the runner's temp directory."""
    require(valid_id(run) and (expected is None or valid_hash(expected)), "Invalid batch identity")
    require(f"{sys.version_info.major}.{sys.version_info.minor}" == registry["python"]
            and hashlib.sha256(generator.read_bytes()).hexdigest() == registry["generatorSha256"],
            "Generator version mismatch")
    argv = [sys.executable, "-I", str(generator), "--run-id", run]
    if expected is not None:
        argv.extend(["--expect-sha256", expected])
    with output.open("xb") as target:
        result = subprocess.run(argv, stdout=target, stderr=subprocess.DEVNULL, timeout=60,
                                env={"PATH": os.defpath, "LANG": "C.UTF-8"})
    require(result.returncode == 0, "Batch generation failed")
    checksum = digest(read(output))
    require(expected is None or checksum == expected, "Batch digest mismatch")
    return checksum


def register(path, run, checksum, *, generator=GENERATOR):
    """Admit a reviewed run ID and digest only after reproducing the batch locally."""
    original = path.read_bytes()
    registry = loads(original)
    pins = registered(registry)
    require(valid_id(run) and valid_hash(checksum) and run not in pins, "Invalid or duplicate batch")
    registry["batches"].append(dict(id=run, sha256=checksum))
    registered(registry)
    with tempfile.TemporaryDirectory() as work:
        generate(registry, run, checksum, Path(work) / "batch.json", generator=generator)
    with tempfile.TemporaryDirectory(dir=path.parent) as work:
        pending = Path(work) / "registry.json"
        pending.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")
        require(path.read_bytes() == original, "Replay registry changed during verification")
        pending.replace(path)


def api(endpoint):
    proc = subprocess.run(["gh", "api", endpoint], capture_output=True, timeout=60)
    if proc.returncode:
        # A 404 can also mean the caller lacks access. Never claim an archive was deleted.
        if b"HTTP 404" in proc.stderr:
            raise FileNotFoundError
        raise HostError("Archive service unavailable")
    return loads(proc.stdout)


def fetch_archive(repository, index, checksum, output, *, origin=None):
    """Inspect trusted metadata first. Pass no credentials to model or compiler jobs."""
    require(valid_id(index) and valid_hash(checksum), "Invalid archive pin")
    if origin is not None:
        if origin["repository"] != repository:
            return "archive-origin"
        if origin["id"] != index or origin["sha256"] != checksum:
            return "archive-identity"
    endpoint = f"repos/{repository}/actions/artifacts/{index}"
    try:
        try:
            artifact = api(endpoint)
        except FileNotFoundError as error:
            return "archive-missing" if error.filename is None else "archive-service"
        if (str(artifact["id"]) != index or artifact["name"] != "live-heldout-1"
                or type(artifact["expired"]) is not bool or artifact["digest"] != f"sha256:{checksum}"
                or type(artifact["size_in_bytes"]) is not int or not 0 < artifact["size_in_bytes"] <= 8 * 1024**2):
            return "archive-identity"
        run_id = str(artifact["workflow_run"]["id"])
        require(valid_id(run_id), "Invalid source run")
        # A self-consistent API response cannot override a registered source,
        # even when the artifact has expired and cannot be downloaded.
        if origin is not None:
            if run_id != origin["run"]:
                return "archive-origin"
            if artifact["size_in_bytes"] != origin["size"]:
                return "archive-identity"
        try:
            run = api(f"repos/{repository}/actions/runs/{run_id}")
        except FileNotFoundError as error:
            # Missing workflow provenance cannot authorize backup recovery.
            return "archive-origin" if error.filename is None else "archive-service"
        if (str(run["id"]) != run_id or run["path"] != ".github/workflows/live-goal-authoring.yml"
                or run["head_repository"]["full_name"] != repository):
            return "archive-origin"
        if artifact["expired"]:
            return "archive-expired"
        with output.open("xb") as target:
            proc = subprocess.run(["gh", "api", endpoint + "/zip"], stdout=target,
                                  stderr=subprocess.DEVNULL, timeout=90)
        if proc.returncode:
            return "archive-download"
        if output.stat().st_size != artifact["size_in_bytes"] or digest(output.read_bytes()) != checksum:
            return "archive-identity"
        return "ready"
    except (OSError, ValueError, TypeError, KeyError, HostError, subprocess.SubprocessError):
        return "archive-service"


def emit(name, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        print(f"{name}={value}", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("select")
    sub.add_parser("prepare")
    admission = sub.add_parser("register")
    admission.add_argument("--run-id", required=True)
    admission.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.action == "register":
        register(REGISTRY, args.run_id, args.sha256)
        return
    registry = loads(read(REGISTRY))
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    repo = os.environ["GITHUB_REPOSITORY"]
    plan = select(registry, event, repo)
    if args.action == "select":
        emit("suites", canonical(plan).decode().strip())
        emit("workers", MEASUREMENT_WORKERS)
        return
    job = loads(os.environ["JOB_SPEC"].encode())
    require(job in plan, "Unplanned cohort")
    root = Path(os.environ["RUNNER_TEMP"])
    if job["suite"] == "archive":
        index = job["index"]
        origin = origins(ROOT)[index] if any(row["id"] == index for row in registry["archives"]) else None
        status = fetch_archive(repo, index, job["digest"], root / "archive.zip", origin=origin)
    elif job["suite"] == "repeat" or job["suite"] == "heldout":
        run = job["index"] if job["suite"] == "repeat" else os.environ["GITHUB_RUN_ID"]
        try:
            checksum = generate(registry, run, job.get("digest"), root / "heldout.json")
        except (HostError, OSError, subprocess.SubprocessError):
            status = "batch-integrity"
        else:
            emit("portfolio", checksum)
            # Bind the denominator independently of both providers and their reports.
            scenarios = loads(read(root / "heldout.json"))["scenarios"]
            require(isinstance(scenarios, list) and 1 <= len(scenarios) <= 64
                    and all(isinstance(s["goals"], list) and 1 <= len(s["goals"]) <= 16 for s in scenarios),
                    "Invalid portfolio cardinality")
            emit("trials", sum(len(s["goals"]) for s in scenarios))
            status = "ready"
    else:
        status = "ready"
    emit("status", status)


if __name__ == "__main__":
    try:
        main()
    except (HostError, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        sys.exit("Replay selection or preparation failed. Check the registry, runtime and input references.")
