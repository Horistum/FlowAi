# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Only runtime observations of known provenance may affect measured quality."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from authoring_host.contracts import HostError, digest
from evaluate_goal_scenarios import native_result
from probe_outcome import RuntimeMismatch
from probe_checkout_output import CheckoutPayloadMismatch, checkout_inputs
from verify_checkout_scenario import verify_substitutions


class NativeProbeOutcomes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.content = b"export"
        self.row = dict(status="exported", artifactSha256=digest(self.content))

    def test_only_a_proven_mismatch_lowers_quality(self):
        for worlds, probe in [(None, "probe_jenkins_output"), ([{}], "probe_checkout_output")]:
            for error in (HostError("invalid result"), subprocess.TimeoutExpired(["process"], 2),
                          OSError(), RuntimeError("runtime failure"), RuntimeMismatch("wrong output")):
                with self.subTest(probe=probe, error=error), patch(probe + ".probe", side_effect=error):
                    row = native_result(self.row, self.root, self.content, self.root, worlds)
                    if isinstance(error, RuntimeMismatch):
                        self.assertEqual("runtime-failed", row["status"])
                        self.assertIs(True, row["runtimeMismatch"])
                    else:
                        self.assertEqual("runtime-unavailable", row["status"])
                        self.assertNotIn("runtimeMismatch", row)
            with patch(probe + ".probe", side_effect=RuntimeMismatch("wrong output")) as called:
                row = native_result(self.row, self.root, b"other", self.root, worlds)
                self.assertEqual("runtime-unavailable", row["status"])
                called.assert_not_called()
            with patch(probe + ".probe", return_value=dict(artifactSha256=digest(b"foreign"), worlds=[{}])):
                row = native_result(self.row, self.root, self.content, self.root, worlds)
                self.assertEqual("runtime-unavailable", row["status"])

    def test_checkout_substitutions_require_observed_different_bytes(self):
        actual = b"""on: workflow_dispatch
jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
    - uses: actions/checkout@v4
      with: {repository: orchard-lab/sensors, ref: release/west}
"""
        with patch("verify_checkout_scenario.probe", side_effect=CheckoutPayloadMismatch("new diagnostic")) as run:
            verify_substitutions(actual, self.root, [])
        self.assertEqual([{"repository": "orchard-lab/sensors-archive", "ref": "release/west"},
                          {"repository": "orchard-lab/sensors", "ref": "main"}],
                         [checkout_inputs(call.args[0]) for call in run.call_args_list])
        for failure in (HostError("file bytes differ"), RuntimeMismatch("missing ref"), OSError("no runner")):
            with self.subTest(failure=failure), patch("verify_checkout_scenario.probe",
                    side_effect=[CheckoutPayloadMismatch("first"), failure]), self.assertRaises(type(failure)):
                verify_substitutions(actual, self.root, [])
        with patch("verify_checkout_scenario.probe", return_value={}), self.assertRaises(AssertionError):
            verify_substitutions(actual, self.root, [])

    def test_checkout_scores_only_known_outcomes_after_all_worlds_complete(self):
        world = dict(id="w", repositories={"test/project": {"main": "expected", "other": "different"}},
                     expectedPayload="expected")
        def observe(payload):
            def run(args, cwd, **kwargs):
                if payload is not None:
                    (cwd / "payload.txt").write_text(payload)
                return subprocess.CompletedProcess(args, 0, b"", b"")
            return run

        def evaluate(*payloads):
            callbacks = iter(map(observe, payloads))
            with patch("probe_checkout_output.native_action", return_value=self.root), \
                    patch("probe_checkout_output.checkout_inputs", return_value={"repository": "test/project", "ref": "main"}), \
                    patch("probe_checkout_output.prepare"), \
                    patch("probe_checkout_output.subprocess.run", side_effect=lambda *a, **k: next(callbacks)(*a, **k)):
                return native_result(self.row, self.root, self.content, self.root, [world] * len(payloads))["status"]

        self.assertEqual("checkout-verified", evaluate("expected"))
        self.assertEqual("runtime-failed", evaluate("different", "expected"))
        self.assertEqual("runtime-unavailable", evaluate("different", None))
        self.assertEqual("runtime-unavailable", evaluate("unrecognized"))
