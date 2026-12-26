# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check evaluator isolation and property coverage without loading a provider."""
import ast
import hashlib
import subprocess
import json
from pathlib import Path
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from evaluate_goal_scenarios import scenario_trials
from heldout_authoring import portfolio, verify_separation


class HeldoutSeparationTests(unittest.TestCase):
    def test_blind_inputs_are_disjoint_and_replayable(self):
        def goals(batch):
            return {goal for task in batch["scenarios"] for goal in task["goals"]}

        batch = portfolio(12139)
        self.assertEqual(batch, portfolio(12139))
        self.assertFalse(goals(batch) & goals(portfolio(12140)))
        verify_separation(batch, TOOLS.parent / "conformance/goal-scenarios")
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "collision.json").write_text(json.dumps(batch))
            with self.assertRaisesRegex(ValueError, "duplicates"):
                verify_separation(batch, Path(folder))

    def test_independent_rules_reach_the_evaluator_only(self):
        for seed in range(19):
            batch = portfolio(seed)
            trials = list(scenario_trials(batch, {"APPROVE", "VERIFY", "NOTIFY"}))
            self.assertEqual(6, len(trials))
            for case in trials:
                request = case.criteria["request"]
                self.assertEqual({"userText", "context", "mode"}, request.keys())
                self.assertEqual({}, request["context"])
                checks = [r["check"] for r in case.criteria["requirements"]]
                self.assertIn("trigger-kinds", {rule["kind"] for rule in checks})
                if case.declared:
                    self.assertTrue({"retry-region", "failure-region"} <= {r["kind"] for r in checks})
                else:
                    self.assertEqual(2, sum(r["kind"] == "before" for r in checks))
                    self.assertEqual(2, sum(r["kind"] == "literal-parameter" for r in checks))

    def test_batch_pin_replays_exact_bytes_and_detects_a_changed_input_before_publication(self):
        command = [sys.executable, "-I", str(TOOLS / "heldout_authoring.py")]
        def generate(run, *args):
            result = subprocess.run([*command, "--run-id", str(run), *args], capture_output=True)
            return result.returncode, hashlib.sha256(result.stdout).hexdigest(), len(result.stdout)

        status, digest, size = generate(76851)
        self.assertEqual(status, 0)
        self.assertGreater(size, 0)
        self.assertEqual((0, digest, size), generate(76851, "--expect-sha256", digest))
        for changed in (0, 76852, -1):
            status, _, written = generate(changed, "--expect-sha256", digest)
            self.assertNotEqual(status, 0)
            self.assertEqual(written, 0)

    def test_provider_has_no_holdout_dependency(self):
        for path in (TOOLS.parent / "examples/goal-authoring").glob("*.py"):
            text = path.read_text()
            self.assertNotIn("heldout_authoring", text)
            self.assertNotIn("heldout.json", text)
        tree = ast.parse((TOOLS / "heldout_authoring.py").read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [row.name for row in node.names] if isinstance(node, ast.Import) else [node.module]
                self.assertTrue(all(name in sys.stdlib_module_names for name in names))
