# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Independent measurement protocol checks using synthetic data and the actual job selector."""
from itertools import permutations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from compare_authoring_providers import variant_robustness
from authoring_replays import MAX_PINS, MEASUREMENT_WORKERS, PUBLIC, REGISTRY, registered, select
from authoring_host.contracts import HostError


class AuthoringMeasurementTests(unittest.TestCase):
    def test_correct_trials_and_robust_groups_have_different_denominators(self):
        cases = [dict(id=name, goals=["alpha", "beta"]) for name in ("left-1", "right", "absent")]
        portfolio = dict(scenarios=[*cases, dict(id="single", goals=["alpha"])])
        ids = ("right-2", "left-1-1", "left-1-2", "right-1")
        for outcomes in set(permutations(("correct", "correct", "ambiguity", "incorrectPlan"))):
            same_group = (outcomes[0] == "correct") == (outcomes[-1] == "correct")
            rows = [dict(id=key) for key in (*ids, "single-1")]
            result = variant_robustness(portfolio, rows, [*outcomes, "correct"])
            self.assertEqual(dict(allPassed=int(same_group), mixed=0 if same_group else 2,
                                  nonePassed=int(same_group), incomplete=1), result)
            self.assertEqual(dict(allPassed=0, mixed=0, nonePassed=0, incomplete=3),
                             variant_robustness(portfolio, rows[:2], outcomes[:2]))

    @staticmethod
    def event(lines, *, fork=False):
        repo = "other/project" if fork else "owner/project"
        return dict(pull_request=dict(body="\n".join(lines), head=dict(repo=dict(full_name=repo))))

    def matrix(self, lines, *, fork=False):
        registry = dict(formatVersion=1, python="3.12", generatorSha256="a" * 64, archives=[], batches=[])
        try:
            return select(registry, self.event(lines, fork=fork), "owner/project")
        except HostError:
            return None

    def test_real_workflow_retains_registered_inputs_without_pr_body_or_with_mirrored_pins(self):
        workflow = TOOLS.parent / ".github/workflows/live-goal-authoring.yml"
        jobs = yaml.safe_load(workflow.read_text())["jobs"]
        self.assertEqual(["coverage", "quality"], jobs["assess"]["strategy"]["matrix"]["check"])
        for job in jobs.values():
            for step in job["steps"]:
                if "run" in step:
                    subprocess.run(["bash", "-n"], input=step["run"], check=True, text=True)
        command = next(s["run"] for s in jobs["select"]["steps"] if s.get("id") == "plan")
        registry = json.loads(REGISTRY.read_bytes())
        pins = registered(registry)
        self.assertEqual(6, len(registry["archives"]))
        self.assertGreaterEqual(len(registry["batches"]), 4)
        lines = [f"Replay-{'Archive' if group == 'archive' else 'Batch'}: {index} sha256:{sha}"
                 for index, (group, sha) in pins.items()]
        for body in ([], lines, list(reversed(lines))):
            with tempfile.TemporaryDirectory() as work:
                event, output = Path(work) / "event.json", Path(work) / "output"
                event.write_text(json.dumps(self.event(body)))
                env = dict(PATH=os.environ["PATH"], GITHUB_REPOSITORY="owner/project",
                           BASE_SHA="c" * 40, GITHUB_EVENT_PATH=str(event), GITHUB_OUTPUT=str(output))
                subprocess.run(["bash", "-e", "-c", command], check=True, cwd=TOOLS.parent, env=env)
                outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
                self.assertEqual(env["BASE_SHA"], outputs["base"])
                self.assertEqual(str(MEASUREMENT_WORKERS), outputs["workers"])
                result = json.loads(outputs["suites"])
                self.assertEqual(len(pins) + 10, len(result))
                self.assertEqual(pins, {x["index"]: (x["suite"], x["digest"]) for x in result if "digest" in x})
        with self.assertRaises(HostError):
            select(registry, self.event([lines[0][:-1] + "00"]), "owner/project")
        conflict = lines[0].split(" sha256:")[0] + " sha256:" + "d" * 64
        with self.assertRaises(HostError):
            select(registry, self.event([conflict]), "owner/project")

    def test_first_wave_mixes_public_and_paired_work_without_changing_coverage(self):
        archives = [f"Replay-Archive: {i} sha256:{i:064x}" for i in range(1, 7)]
        repeats = [f"Replay-Batch: {i} sha256:{i:064x}" for i in range(7, MAX_PINS + 1)]
        public = [(suite, f"{i}/{n}") for suite, n in PUBLIC.items() for i in range(1, n + 1)]
        self.assertEqual(8, MEASUREMENT_WORKERS)
        for count in range(len(repeats) + 1):
            for pins in (archives + repeats[:count], repeats[:count] + archives):
                jobs = self.matrix(pins)
                first = jobs[:MEASUREMENT_WORKERS]
                self.assertEqual(min(4, count + 1), sum(j["suite"] in ("repeat", "heldout") for j in first))
                self.assertEqual(1, sum(j["suite"] == "heldout" for j in first))
                self.assertGreaterEqual(sum("shard" in j for j in first), 4)
                self.assertEqual(public, [(j["suite"], j["shard"]) for j in jobs if "shard" in j])
                self.assertEqual(len(jobs), len({(j["suite"], j["index"]) for j in jobs}))
                self.assertEqual(len(pins) + len(public) + 1, len(jobs))
                self.assertEqual({str(i): f"{i:064x}" for i in range(1, 7 + count)},
                                 {j["index"]: j["digest"] for j in jobs if "digest" in j})
                self.assertTrue(all(j["suite"] == "archive" for j in jobs[-len(archives):]))

    def test_archive_preparation_only_executes_the_pinned_reader(self):
        workflow = TOOLS.parent / ".github/workflows/live-goal-authoring.yml"
        jobs = yaml.safe_load(workflow.read_text())["jobs"]
        steps = jobs["measure"]["steps"]
        primary = next(step for step in steps if step.get("id") == "primary")
        self.assertTrue(all("uses" in s for s in steps[:steps.index(primary)]))
        self.assertEqual("${{ matrix.suite }}", primary["env"]["SUITE"])
        registry = json.loads(REGISTRY.read_bytes())
        row = registry["archives"][0]
        job = dict(suite="archive", index=row["id"], digest=row["sha256"])
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            scripts = root / "tools"
            (scripts / "authoring_host").mkdir(parents=True)
            data = root / ".flow-agent/evidence"
            data.mkdir(parents=True)
            files = ("authoring_replays.py", "authoring_vault.py", "authoring_host/__init__.py",
                     "authoring_host/contracts.py")
            for name in files:
                (scripts / name).write_bytes((TOOLS / name).read_bytes())
            for name in ("authoring-replays.json", "archive-origins.json"):
                (data / name).write_bytes((REGISTRY.parent / name).read_bytes())
            # Neither a sibling module nor a user site hook can run during preflight.
            for name in ("argparse.py", "sitecustomize.py"):
                (scripts / name).write_text('raise RuntimeError("unexpected import")')
            (root / "event").write_text("{}")
            (root / "gh").write_text("#!/bin/sh\necho 'HTTP 404' >&2\nexit 1\n")
            (root / "gh").chmod(0o700)
            output = root / "status"
            env = dict(PATH=str(root) + os.pathsep + os.environ["PATH"], PYTHONPATH=str(scripts),
                       RUNNER_TEMP=work, JOB_SPEC=json.dumps(job), SUITE="archive", GITHUB_OUTPUT=str(output),
                       GITHUB_REPOSITORY="Horistum/FlowAi", GITHUB_EVENT_PATH=str(root / "event"))

            def prepare():
                output.unlink(missing_ok=True)
                return subprocess.run(["bash", "-c", primary["run"]], env=env, cwd=work, timeout=10,
                                      text=True, capture_output=True)

            run = prepare()
            self.assertEqual(0, run.returncode, run.stderr)
            self.assertEqual("status=archive-missing\n", output.read_text())
            for name in files:
                with self.subTest(name=name):
                    script = scripts / name
                    original = script.read_bytes()
                    script.write_bytes(original + b"\n")
                    mutation = prepare()
                    self.assertNotEqual(0, mutation.returncode)
                    self.assertIn("FAILED", mutation.stdout)
                    self.assertFalse(output.exists())
                    script.write_bytes(original)
            self.assertFalse(list(root.glob("archive-reader.*")))

    def test_recovery_is_scoped_and_cannot_override_a_live_integrity_failure(self):
        workflow = TOOLS.parent / ".github/workflows/live-goal-authoring.yml"
        jobs = yaml.safe_load(workflow.read_text())["jobs"]
        steps = {step["id"]: step for step in jobs["measure"]["steps"] if "id" in step}
        self.assertEqual(1, workflow.read_text().count("secrets.FLOW_AUTHORING_REPLAY_KEY"))
        self.assertIn("matrix.suite == 'archive'", steps["vault"]["if"])
        self.assertIn(hashlib.sha256((TOOLS / "authoring_vault.py").read_bytes()).hexdigest(),
                      steps["vault"]["run"])
        self.assertIn("steps.vault.outcome == 'success'", steps["recovery"]["if"])
        self.assertIn("github.event.pull_request.head.repo.full_name == github.repository", steps["recovery"]["if"])
        self.assertEqual({"PRIOR_STATUS", "FLOW_AUTHORING_REPLAY_KEY"}, set(steps["recovery"]["env"]))
        self.assertEqual("python -I tools/authoring_vault.py restore", steps["recovery"]["run"])
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "output"
            for source in ("archive-missing", "archive-expired", "archive-origin", "archive-identity",
                           "archive-download", "archive-service", "batch-integrity", "ready"):
                for recovered in ("", "ready", "archive-recovery"):
                    output.unlink(missing_ok=True)
                    env = dict(PATH=os.defpath, PRIMARY=source, RECOVERED=recovered, GITHUB_OUTPUT=str(output))
                    process = subprocess.run(["bash", "-c", steps["input"]["run"]], env=env, timeout=5)
                    if recovered and source not in ("archive-missing", "archive-expired"):
                        self.assertNotEqual(0, process.returncode)
                        self.assertFalse(output.exists())
                    else:
                        self.assertEqual(0, process.returncode)
                        self.assertEqual(f"status={recovered or source}\n", output.read_text())

    def test_repeat_and_fresh_batches_can_coexist_with_every_archive(self):
        pins = [f"Replay-Archive: {i} sha256:" + str(i) * 64 for i in range(1, 7)]
        repeat = "Replay-Batch: 8 sha256:" + "a" * 64
        second = "Replay-Batch: 9 sha256:" + "b" * 64
        third = "Replay-Batch: 10 sha256:" + "c" * 64
        default = self.matrix([])
        for lines in ([repeat, *pins], [*pins, repeat]):
            matrix = self.matrix(lines)
            self.assertEqual(default, [m for m in matrix if "digest" not in m])
            self.assertEqual(1, sum(m["suite"] == "heldout" for m in matrix))
            self.assertEqual(9, sum("shard" in m for m in matrix))
            self.assertEqual(set(map(str, range(1, 7))), {m["index"] for m in matrix if m["suite"] == "archive"})
            self.assertIn(dict(suite="repeat", index="8", digest="a" * 64), matrix)
        matrix = self.matrix([*pins, repeat, second, third])
        self.assertEqual({"8": "a" * 64, "9": "b" * 64, "10": "c" * 64},
                         {m["index"]: m["digest"] for m in matrix if m["suite"] == "repeat"})
        self.assertEqual(6, sum(m["suite"] == "archive" for m in matrix))
        self.assertEqual(default, [m for m in matrix if "digest" not in m])
        self.assertIsNone(self.matrix(pins, fork=True))
        for bad in ([repeat, repeat], [repeat[:-1]], [*pins, pins[-1].replace(": 6 ", ": 7 ")],
                    [f"Replay-Batch: {i} sha256:{i:064x}" for i in range(1, MAX_PINS + 2)],
                    [repeat, repeat.replace(": 8 ", ": 11 ")]):
            self.assertIsNone(self.matrix(bad))
