# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host.contracts import HostError, canonical, digest, loads
from replay_authoring_failures import failure_counts, replay


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.args = SimpleNamespace(archive=self.root / "archive.zip", config=self.root / "source.json",
                                    author=self.root / "flow-author")
        self.config = dict(formatVersion=1,
            provider=dict(id="local-gguf", model="model", version="engine", evidenceKind="live",
                          credentialEnv=[], argv=[sys.executable]),
            compiler=dict(argv=[sys.executable], commit="a" * 40, contracts=str(self.root)),
            budget=dict(maxCalls=3, maxRepairs=1, maxInputTokensPerCall=100, maxOutputTokensPerCall=100,
                        maxTotalTokens=600, maxCostMicrousd=0, inputMicrousdPerMillionTokens=0,
                        outputMicrousdPerMillionTokens=0))
        self.args.config.write_bytes(canonical(self.config))
        self.rows = {"first-1": "properties-failed", "second-1": "plan-verified", "third-1": "provider-cannot-plan"}
        self.archive()

    def archive(self, *, incomplete=False, **overrides):
        cases = [{"id": name.removesuffix("-1"), "goals": [name], **overrides} for name in self.rows]
        if incomplete:
            cases[-1]["goals"].append("another formulation")
        portfolio = canonical({"formatVersion": 1, "scenarios": cases})
        report = dict(mode="live", selectedTrialIds=list(self.rows), planned=len(self.rows), portfolioTrials=len(cases),
                      portfolioSha256=digest(portfolio), countsByStatus=Counter(self.rows.values()),
                      trials=[dict(id=name, status=status) for name, status in self.rows.items()])
        with ZipFile(self.args.archive, "w") as archive:
            archive.writestr("heldout.json", portfolio)
            archive.writestr("report.json", canonical(report))
            for name in self.rows:
                for path, data in self.session(name, "old").items():
                    archive.writestr(f"{name}/session/{path}", canonical(data))
        self.args.sha256 = digest(self.args.archive.read_bytes())

    @staticmethod
    def session(name, dispatch, instructions="original", attempts=1):
        request = {"userText": name}
        return {"request.json": request,
                "attempt-000/provider-request.json": dict(effect_id=dispatch, instructions=instructions,
                                                         input=dict(request=request)),
                "state.json": dict(provider={"id": "local-gguf"}, evidenceKind="live", attempts=[{}] * attempts)}

    def evaluate(self, command, *, stdout, stderr, **mutation):
        self.assertEqual((stdout, stderr), (subprocess.DEVNULL, subprocess.DEVNULL))
        output = command[command.index("--out") + 1]
        budget = loads(command[command.index("--config") + 1].read_bytes())["budget"]
        self.assertEqual((budget["maxCalls"], budget["maxRepairs"]), (1, 0))
        selected = [command[i + 1] for i, arg in enumerate(command) if arg == "--trial"]
        self.assertEqual(selected, ["first-1", "third-1"])
        for name in selected:
            session = output / name / "session"
            for path, data in self.session(name, "new", **mutation).items():
                (session / path).parent.mkdir(parents=True, exist_ok=True)
                (session / path).write_bytes(canonical(data))
        portfolio = command[command.index("--portfolio") + 1].read_bytes()
        rows = [dict(id="first-1", status="plan-verified"), dict(id="third-1", status="provider-cannot-plan")]
        (output / "report.json").write_bytes(canonical(dict(mode="live", portfolioSha256=digest(portfolio), trials=rows)))
        return SimpleNamespace(returncode=4)

    def test_only_failed_trials_are_remeasured_and_a_refusal_still_counts(self):
        output = StringIO()
        with patch("replay_authoring_failures.subprocess.run", side_effect=self.evaluate), redirect_stdout(output):
            self.assertEqual(replay(self.args, self.root), {"selected": 2, "passed": 1, "failed": 1})
        self.assertEqual(loads(output.getvalue()), {"failureCounts": {"refusal-other": 1}})
        self.assertEqual(self.args.config.read_bytes(), canonical(self.config))

    def test_only_fixed_categories_are_emitted_and_repeated_diagnostics_count_once(self):
        rows = [dict(status="provider-cannot-plan", reason=reason) for reason in (
            "The generated argument does not reference a supplied literal.",
            "The number of declarations around a retry needs clarification or correction.",
            "The generated argument does not reference a supplied literal. PRIVATE",
            {"unexpected": "PRIVATE"})]
        rows.extend([dict(status="PRIVATE"), dict(status="compiler-error", reason="PRIVATE"),
                     dict(status="provider-error", detail="PRIVATE"), dict(status="plan-simulated")])
        for name, code in (("x-1", "FIDELITY_AMBIGUOUS_OPERATION"), ("y-1", "PRIVATE")):
            rows.append(dict(id=name, status="properties-failed", unmet=["PRIVATE"]))
            (self.root / name).mkdir()
            review = dict(requirements=[dict(code=code, id="PRIVATE")] * 2)
            (self.root / name / "review.json").write_bytes(canonical(review))
        self.assertEqual(failure_counts(rows, self.root),
                         {"refusal-missing-literal": 1, "refusal-operation-count": 1, "refusal-other": 2,
                          "compiler-error": 1, "provider-error": 1, "other": 1,
                          "ambiguous-match": 1, "properties-failed": 1})

    def test_rejects_changed_provider_input_and_multiple_dispatches(self):
        for mutation in ({"instructions": "changed"}, {"attempts": 2}):
            def evaluate(*args, **kwargs):
                return self.evaluate(*args, **kwargs, **mutation)
            output = StringIO()
            with self.subTest(mutation=mutation), patch("replay_authoring_failures.subprocess.run", side_effect=evaluate):
                with self.assertRaises(HostError), redirect_stdout(output):
                    replay(self.args, self.root)
                self.assertEqual(output.getvalue(), "")

    def test_tampering_and_native_execution_are_refused_before_dispatch(self):
        with patch("replay_authoring_failures.subprocess.run") as run:
            self.args.sha256 = "0" * 64
            with self.assertRaises(HostError):
                replay(self.args, self.root)
            self.archive(incomplete=True)
            with self.assertRaises(HostError):
                replay(self.args, self.root)
            self.archive(target="target")
            with self.assertRaises(HostError):
                replay(self.args, self.root)
            run.assert_not_called()
