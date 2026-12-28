# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise selection, artifact provenance and both workflow decisions without using private cases."""
from collections import Counter
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import authoring_checks as checks
import authoring_replays as replay
from authoring_host.contracts import HostError, canonical, digest

RUN, BASE, HEAD = "85", "b" * 40, "c" * 40
PUBLIC = dict(suite="instruction-order", index="1", shard="1/1")
FRESH = dict(suite="heldout", index="1")
REPEAT = dict(suite="repeat", index="86", digest="f" * 64)
ARCHIVE = dict(suite="archive", index="97", digest="1" * 64)


def paired(checksum, misses=0):
    transitions = {"correct": {"correct": 6 - misses}}
    if misses:
        transitions["refusal"] = {"refusal": misses}
    outcomes = {k: sum(row.values()) for k, row in transitions.items()}
    status = {"plan-verified": 6 - misses, "provider-cannot-plan": misses}
    return dict(formatVersion=1, planned=6, selected=6, total=6, portfolioSha256=checksum,
                base=dict(commit=BASE, passed=6 - misses, countsByOutcome=outcomes,
                          countsByStatus=status, assessedPlans=6 - misses),
                candidate=dict(commit=HEAD, passed=6 - misses, countsByOutcome=outcomes,
                               countsByStatus=status, assessedPlans=6 - misses),
                transitions=transitions, pairs=dict(bothPassed=6 - misses, bothFailed=misses, gained=0, regressed=0),
                **{name: "d" * 64 for name in checks.CONDITIONS})


def public(job):
    sha, total, partition = checks.public_partition(job)
    return dict(mode="live", planned=len(partition), portfolioTrials=total, portfolioSha256=sha,
                selectedTrialIds=[name for name, _ in partition],
                trials=[dict(id=name, status=status, sessionStatus="awaiting-user") for name, status in partition],
                countsByStatus=Counter(status for _, status in partition))


class ReplayTests(unittest.TestCase):
    def test_registration_is_reproducible_pinned_and_atomic(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script, registry = folder / "fixture.py", folder / "pinned.json"
            script.write_text('import json, os, sys\nassert "GH_TOKEN" not in os.environ\n'
                              'print(json.dumps({"id": sys.argv[2]}))\n')
            registry.write_bytes(canonical(dict(formatVersion=1, python="3.12", archives=[], batches=[],
                                                generatorSha256=digest(script.read_bytes()))))
            checksum = digest(b'{"id": "85"}\n')
            # This tests the registered runtime contract even on development machines
            # with a different default Python interpreter.
            with patch.object(replay.sys, "version_info", SimpleNamespace(major=3, minor=12)), \
                    patch.dict(os.environ, {"GH_TOKEN": "private-token"}):
                replay.register(registry, RUN, checksum, generator=script)
                previous = registry.read_bytes()
                self.assertEqual({RUN: ("repeat", checksum)}, replay.registered(json.loads(previous)))
                for run, sha in ((RUN, checksum), ("88", "0" * 64), ("88", checksum), ("08", checksum)):
                    with self.assertRaises(HostError):
                        replay.register(registry, run, sha, generator=script)
                    self.assertEqual(previous, registry.read_bytes())
                script.write_text("raise SystemExit(2)")
                with self.assertRaisesRegex(HostError, "version mismatch"):
                    replay.register(registry, "90", "b" * 64, generator=script)
                self.assertEqual(previous, registry.read_bytes())
                self.assertEqual({script, registry}, set(folder.iterdir()))

    def test_archive_requires_origin_size_and_exact_bytes(self):
        payload = b"sample-only"
        sha = digest(payload)
        repo = "test/org"
        artifact = dict(id=19, name="live-heldout-1", size_in_bytes=len(payload), expired=False,
                        digest="sha256:" + sha, workflow_run={"id": 20})
        run = dict(id=20, path=".github/workflows/live-goal-authoring.yml", head_repository={"full_name": repo})

        def fetch(info, origin, content=payload):
            def download(args, **opts):
                self.assertEqual(["gh", "api", "repos/test/org/actions/artifacts/19/zip"], args)
                opts["stdout"].write(content)
                return SimpleNamespace(returncode=0)
            with tempfile.TemporaryDirectory() as root, patch.object(replay, "api", side_effect=[info, origin]), \
                    patch.object(replay.subprocess, "run", side_effect=download) as get:
                result = replay.fetch_archive(repo, "19", sha, Path(root) / "in.zip")
                return result, get.call_count

        self.assertEqual(("ready", 1), fetch(artifact, run))
        self.assertEqual(("archive-identity", 1), fetch(artifact, run, b"tamper-only"))
        self.assertEqual(("archive-expired", 0), fetch(dict(artifact, expired=True), run))
        for change in (dict(id=13), dict(name="foreign"), dict(size_in_bytes=True),
                       dict(size_in_bytes=8*1024**2 + 1), dict(digest="sha256:" + "0" * 64)):
            self.assertEqual(("archive-identity", 0), fetch(artifact | change, run))
        for change in (dict(id=41), dict(path=".github/workflows/other.yml"),
                       dict(head_repository={"full_name": "other/repo"})):
            self.assertEqual(("archive-origin", 0), fetch(artifact, run | change))
        self.assertEqual(("archive-missing", 0), fetch(FileNotFoundError(), None))
        self.assertEqual(("archive-origin", 0), fetch(artifact, FileNotFoundError()))
        self.assertEqual(("archive-origin", 0), fetch(dict(artifact, expired=True), dict(run, id=31)))
        self.assertEqual(("archive-identity", 0), fetch(dict(artifact, expired=True, digest="missing"), run))
        self.assertEqual(("archive-service", 0), fetch(HostError("unknown"), None))


class MeasurementChecks(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.folder = self.root / "measurements"
        self.folder.mkdir()

    def record(self, job, report, code, source="ready"):
        context = checks.identity(job, RUN, BASE, HEAD)
        if report is not None:
            filename = "report.json" if "shard" in job else "comparison.json"
            (self.root / filename).write_bytes(canonical(report))
        row = checks.measure(context, self.root, source, code, job.get("digest", "a" * 64), "6")
        self.save(row)
        return row

    def save(self, row):
        job = row["job"]
        folder = self.folder / f"measurement-{job['suite']}-{job['index']}"
        folder.mkdir(exist_ok=True)
        (folder / "receipt.json").write_bytes(canonical(row))

    def test_coverage_and_quality_are_independent_and_no_negative_can_promote(self):
        for missing in (True, False):
            for misses in (0, 1, 5):
                with self.subTest(missing=missing, misses=misses):
                    self.record(PUBLIC, public(PUBLIC), "0")
                    self.record(FRESH, paired("a" * 64, misses), "4" if misses else "0")
                    if missing:
                        self.record(ARCHIVE, None, "", "archive-missing")
                    else:
                        self.record(ARCHIVE, paired("2" * 64), "0")
                    verdict, summary = checks.assess([PUBLIC, FRESH, ARCHIVE], self.folder, RUN, BASE, HEAD, "success")
                    self.assertEqual(dict(coverage=not missing, quality=not misses), verdict)
                    size = 6 if missing else 12
                    self.assertIn(f"Independent measured trials passed {size - misses}/{size}", summary)
                    self.assertEqual(missing, "archive-missing" in summary)

    def test_missing_stale_duplicate_or_forged_receipt_blocks_coverage(self):
        self.record(PUBLIC, public(PUBLIC), "0")
        plan = [PUBLIC, FRESH]
        def coverage():
            return checks.assess(plan, self.folder, RUN, BASE, HEAD, "success")[0]["coverage"]
        self.assertFalse(coverage())
        valid = self.record(FRESH, paired("a" * 64), "0")
        self.assertTrue(coverage())
        for changes in (dict(version=True), dict(run="42"), dict(base=HEAD), dict(head=BASE),
                        dict(planned=True), dict(passed=5), dict(conditions={}), dict(untrusted="hello"),
                        dict(status="injected\n## user text"), dict(pairs={"bothPassed": 6})):
            self.save(valid | changes)
            self.assertFalse(coverage(), changes)
        self.save(valid)
        self.assertFalse(checks.assess(plan, self.folder, RUN, BASE, HEAD, "failure")[0]["coverage"])
        (self.folder / "extra").mkdir()
        self.assertFalse(coverage())

    def test_incomplete_or_contradictory_reports_are_never_valid_misses(self):
        self.assertEqual("archive-recovery", self.record(ARCHIVE, None, "", "archive-recovery")["status"])
        self.assertEqual("invalid-evidence", self.record(REPEAT, None, "4")["status"])
        for code, update in (("4", {}), ("0", dict(planned=7)), ("0", dict(selected=True)),
                             ("0", dict(portfolioSha256="a"*64)), ("0", dict(transitions={})),
                             ("0", dict(total=9)), ("0", dict(formatVersion=True)),
                             ("0", dict(budgetSha256="untrusted"))):
            report = paired(REPEAT["digest"]) | update
            self.assertEqual("invalid-evidence", self.record(REPEAT, report, code)["status"])
        for name in ("candidate", "base"):
            for field, value in (("commit", "a"*40), ("countsByOutcome", {"correct": True}), ("passed", 5),
                                 ("assessedPlans", 0), ("countsByStatus", {"provider-cannot-plan": 6})):
                report = paired(REPEAT["digest"])
                report[name][field] = value
                self.assertEqual("invalid-evidence", self.record(REPEAT, report, "0")["status"])
        self.assertEqual("evaluation-failed", self.record(FRESH, None, "1")["status"])
        self.assertEqual("setup-failed", self.record(FRESH, None, "")["status"])
        self.assertEqual("invalid-evidence", self.record(FRESH, paired("a" * 64, 1), "0")["status"])
        with self.assertRaises(HostError):
            checks.paired_result(paired("a"*64), checks.identity(FRESH, RUN, BASE, HEAD), "a"*64, "7")

    def test_valid_gain_and_regression_are_counted_separately(self):
        data = paired("a" * 64, 1)
        data["transitions"] = {"correct": {"correct": 4, "refusal": 1}, "refusal": {"correct": 1}}
        data["pairs"] = dict(bothPassed=4, bothFailed=0, gained=1, regressed=1)
        self.assertEqual("measured", self.record(FRESH, data, "4")["status"])
        data["transitions"] = {"correct": {"correct": 5}, "refusal": {"refusal": 1}}
        self.assertEqual("invalid-evidence", self.record(FRESH, data, "4")["status"])

    def test_cross_worker_conditions_and_duplicate_cohorts_cannot_clear_coverage(self):
        plan = [PUBLIC, FRESH, REPEAT]
        self.record(PUBLIC, public(PUBLIC), "0")
        self.record(FRESH, paired("a" * 64), "0")
        repeat = self.record(REPEAT, paired(REPEAT["digest"]), "0")
        for field in checks.CONDITIONS:
            changed = copy.deepcopy(repeat)
            changed["conditions"][field] = "7"*64
            self.save(changed)
            self.assertFalse(checks.assess(plan, self.folder, RUN, BASE, HEAD, "success")[0]["coverage"])
        self.save(repeat)
        self.record(ARCHIVE, paired(REPEAT["digest"]), "0")
        self.assertFalse(checks.assess([*plan, ARCHIVE], self.folder, RUN, BASE, HEAD, "success")[0]["coverage"])

    def test_all_public_trials_are_disjoint_and_require_the_intended_check(self):
        plan = replay.select(json.loads(replay.REGISTRY.read_bytes()), {}, "repo")
        seen = set()
        for job in (j for j in plan if "shard" in j):
            data = public(job)
            self.assertEqual("measured", self.record(job, data, "0")["status"])
            partition = {(job["suite"], name) for name in data["selectedTrialIds"]}
            self.assertFalse(partition & seen)
            seen.update(partition)
            refusal = ("clarification-mismatch" if data["trials"][0]["status"] == "clarification-verified"
                       else "provider-cannot-plan")
            for status, expected in ((refusal, "measured"), ("author-error", "invalid-evidence"),
                                     ("session-missing", "invalid-evidence"), ("invalid", "invalid-evidence")):
                data["trials"][0]["status"] = status
                data["countsByStatus"] = Counter(row["status"] for row in data["trials"])
                self.assertEqual(expected, self.record(job, data, "4")["status"])
        self.assertGreaterEqual(len(seen), 32)

    def test_unavailable_runtime_export_or_clarification_is_not_a_measured_miss(self):
        plan = replay.select(json.loads(replay.REGISTRY.read_bytes()), {}, "repo")
        covered = set()
        for job in (j for j in plan if "shard" in j):
            for i, original in enumerate(public(job)["trials"]):
                success = original["status"]
                if success == "clarification-verified":
                    cases = [("clarification-mismatch", {"sessionStatus": status}, status == "plan-ready-for-review")
                             for status in ("provider-error", "compiler-error", "provider-budget-overrun",
                                            None, "plan-ready-for-review")]
                elif success in {"checkout-verified", "native-verified"}:
                    cases = [("runtime-failed", {}, False), ("runtime-unavailable", {}, False),
                             ("runtime-failed", {"runtimeMismatch": 1}, False),
                             ("runtime-failed", {"runtimeMismatch": True}, True),
                             ("export-withheld", {"exitCode": 2}, False),
                             ("export-withheld", {"exitCode": 4}, True)]
                else:
                    continue
                covered.add(success)
                for status, fields, measured in cases:
                    data = public(job)
                    data["trials"][i] = dict(id=original["id"], status=status, **fields)
                    data["countsByStatus"] = Counter(row["status"] for row in data["trials"])
                    self.assertEqual("measured" if measured else "invalid-evidence",
                                     self.record(job, data, "4")["status"], (status, fields))
        self.assertEqual({"checkout-verified", "native-verified", "clarification-verified"}, covered)

    def test_actual_record_and_decision_commands_preserve_a_completed_negative(self):
        event, summary = self.root / "event", self.root / "summary"
        event.write_text("{}")
        plan = replay.select(json.loads(replay.REGISTRY.read_bytes()), {}, "test/repo")
        env = dict(os.environ, GITHUB_EVENT_PATH=str(event), RUNNER_TEMP=str(self.root), GITHUB_RUN_ID=RUN,
                   GITHUB_REPOSITORY="test/repo", GITHUB_STEP_SUMMARY=str(summary), BASE_SHA=BASE, HEAD_SHA=HEAD,
                   JOB_SPEC=json.dumps(FRESH), SOURCE_STATUS="ready", PORTFOLIO="a"*64, TRIALS="6", MEASURE_CODE="4",
                   SELECTED=json.dumps(plan), WORKERS="success")
        self.folder.rmdir()
        source = self.root / "live-results"
        source.mkdir()
        (source / "comparison.json").write_bytes(canonical(paired("a"*64, 1)))
        def invoke(action):
            return subprocess.run([sys.executable, TOOLS / "authoring_checks.py", action],
                                  capture_output=True, text=True, env=env)
        result = invoke("record")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("::warning title=Quality check will fail::heldout 1 · measured · candidate passed 5/6.", result.stdout)
        saved = self.folder / "measurement-heldout-1"
        saved.mkdir()
        (self.folder / "receipt.json").rename(saved / "receipt.json")
        self.record(PUBLIC, public(PUBLIC), "0")
        for action in ("quality", "coverage"):
            result = invoke(action)
            self.assertEqual(1, result.returncode)
            self.assertIn("Independent measured trials passed 5/6", result.stdout)
            self.assertIn("missing-or-invalid-receipt", result.stdout)
