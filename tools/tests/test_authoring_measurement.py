# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Independent measurement protocol checks using synthetic data and the actual job selector."""
from itertools import permutations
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

    def matrix(self, lines, *, fork=False):
        workflow = TOOLS.parent / ".github/workflows/live-goal-authoring.yml"
        command = yaml.safe_load(workflow.read_text())["jobs"]["select"]["steps"][0]["run"]
        with tempfile.TemporaryDirectory() as work:
            event, output = Path(work) / "event.json", Path(work) / "output"
            repo = "other/project" if fork else "owner/project"
            pr = dict(body="\n".join(lines), head=dict(repo=dict(full_name=repo)))
            event.write_text(json.dumps(dict(pull_request=pr)))
            proc = subprocess.run(["bash", "-e", "-c", command], capture_output=True,
                                  env=dict(PATH=os.environ["PATH"], GITHUB_REPOSITORY="owner/project",
                                           GITHUB_EVENT_PATH=str(event), GITHUB_OUTPUT=str(output)))
            if proc.returncode:
                self.assertFalse(output.exists())
                return None
            return json.loads(output.read_text().removeprefix("suites="))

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
                    [*pins, repeat, second, third, repeat.replace(": 8 ", ": 11 ")]):
            self.assertIsNone(self.matrix(bad))
