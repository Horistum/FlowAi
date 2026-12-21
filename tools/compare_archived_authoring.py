# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Select every failure in a pinned live archive for a fresh paired provider comparison."""
import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path
import re
import sys
import tempfile
from zipfile import ZipFile

import compare_authoring_providers as paired
from authoring_host.contracts import MAX_BYTES, canonical, digest, loads, read, require

MAX_ARCHIVE_BYTES = 8 * 1024 * 1024


def member(archive, name):
    """Only read named data members. Never unpack files or launch archived commands."""
    entry = archive.getinfo(name)
    require(entry.file_size <= MAX_BYTES, "Oversized archive member")
    return archive.read(entry)


def original_input(archive, name, request, provider):
    prefix = f"{name}/session/"
    state = loads(member(archive, prefix + "state.json"))
    attempts = paired.validate_attempts(state, provider)
    stored = member(archive, prefix + "request.json")
    key = "attempt-000/provider-request.json"
    data = member(archive, prefix + key)
    require(state["files"]["request.json"] == digest(stored) and state["files"][key] == digest(data)
            and canonical(loads(stored)) == canonical(request), "Changed archived inputs")
    return paired.initial_input(data, provider, attempts, request)


def historical_selection(archive, provider):
    names = archive.namelist()
    require(len(names) == len(set(names)), "Duplicate archive member")
    report = loads(member(archive, "report.json"))
    portfolio = member(archive, "heldout.json")
    require(report["mode"] == "live" and digest(portfolio) == report["portfolioSha256"],
            "Expected the original live portfolio")
    cases = loads(portfolio)["scenarios"]
    require(1 <= len(cases) <= 64 and all(
        re.fullmatch(r"[a-z][a-z0-9-]{0,62}", case["id"])
        and isinstance(case["goals"], list) and 1 <= len(case["goals"]) <= 16
        and not case.keys() & {"checkoutWorlds", "target", "nativeProbe", "expectedClarification"}
        for case in cases), "Only independent plan measurements can be replayed")
    expected = [(f"{case['id']}-{i}", case, goal) for case in cases for i, goal in enumerate(case["goals"], 1)]
    rows = report["trials"]
    ids = [row["id"] for row in rows]
    require(ids == report["selectedTrialIds"] == [name for name, _, _ in expected]
            and all(type(report[key]) is int for key in ("planned", "portfolioTrials"))
            and all(type(value) is int for value in report["countsByStatus"].values())
            and len(set(ids)) == len(ids) == report["planned"] == report["portfolioTrials"]
            and Counter(row["status"] for row in rows) == report["countsByStatus"], "Incomplete measurement")
    failed = {}
    for row, (name, case, goal) in zip(rows, expected, strict=True):
        if row["status"] == ("plan-simulated" if case.get("planProbe") else "plan-verified"):
            continue
        require(row["status"] in paired.MISSES and len(failed) < 6, "Invalid historical measurement")
        request = dict(userText=goal, context=case.get("context", {}), mode="DRAFT")
        failed[name] = original_input(archive, name, request, provider)
    require(failed, "No archived failures to compare")
    return portfolio, failed


def main(args):
    try:
        with args.archive.open("rb") as source:
            data = source.read(MAX_ARCHIVE_BYTES + 1)
        require(len(data) <= MAX_ARCHIVE_BYTES and digest(data) == args.sha256, "Invalid archive")
        with ZipFile(BytesIO(data)) as archive:
            portfolio, failed = historical_selection(archive, loads(read(args.config))["provider"])
        with tempfile.TemporaryDirectory() as work:
            args.portfolio = Path(work) / "portfolio.json"
            args.portfolio.write_bytes(portfolio)
            return paired.main(args, selection=frozenset(failed), expected_inputs=list(failed.values()))
    except Exception:
        # Exceptions may contain archived text or trial names.
        print("Archived comparison unavailable. Check the archive pin and evidence.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("config", "author", "base-provider", "archive", "out"):
        parser.add_argument("--" + argument, type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    sys.exit(main(parser.parse_args()))
