# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Synthetic archive checks. Never consult a saved independent request."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_archived_authoring as archived
from authoring_host.contracts import canonical, digest


class ArchiveComparisonTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        self.args = SimpleNamespace(archive=root / "archive.zip", config=root / "config", out=root / "result")
        self.provider = dict(id="synthetic", model="model", version="v1")
        self.args.config.write_bytes(canonical(dict(provider=self.provider)))
        self.case = dict(id="private-test", goals=["private beta", "private gamma", "private delta"],
                         context={"tag": "private context"}, counts={"OBSERVE": 1}, checks={"synthetic": {}})
        self.portfolio = dict(formatVersion=1, scenarios=[self.case])
        ids = ["private-test-1", "private-test-2", "private-test-3"]
        statuses = ["properties-failed", "plan-verified", "provider-cannot-plan"]
        self.report = dict(mode="live", planned=3, portfolioTrials=3, selectedTrialIds=ids,
                           trials=[dict(id=name, status=status) for name, status in zip(ids, statuses, strict=True)],
                           countsByStatus=dict.fromkeys(statuses, 1))
        self.expected = []
        self.files = {}
        for i in (0, 2):
            request = dict(userText=self.case["goals"][i], context=self.case["context"], mode="DRAFT")
            packet = dict(model="model", input=dict(request=request, capabilityCatalog=["public"]))
            self.expected.append(digest(canonical(packet)))
            initial = canonical(dict(packet, effect_id=ids[i]))
            identity = {k: self.provider[k] for k in ("id", "model")}
            attempts = [dict(kind="initial", id=ids[i], requestSha256=digest(initial), provider=identity)]
            if i:
                attempts.append(dict(kind="repair", provider=identity.copy()))
            files = {"request.json": canonical(request), "attempt-000/provider-request.json": initial}
            state = dict(provider=self.provider.copy(), attempts=attempts, evidenceKind="live",
                         files={k: digest(v) for k, v in files.items()}, repairCount=len(attempts) - 1,
                         answers=[], requirementsFile=None)
            self.files[ids[i]] = {**files, "state.json": state}

    def pack(self):
        with ZipFile(self.args.archive, "w") as archive:
            data = canonical(self.portfolio)
            archive.writestr("heldout.json", data)
            archive.writestr("report.json", canonical({"portfolioSha256": digest(data), **self.report}))
            for name, files in self.files.items():
                for key, value in files.items():
                    archive.writestr(f"{name}/session/{key}", canonical(value) if isinstance(value, dict) else value)
        self.args.sha256 = digest(self.args.archive.read_bytes())

    def test_selects_all_failures_in_portfolio_order_and_forwards_the_paired_exit_code(self):
        self.pack()
        contents = []
        def capture(args, **kwargs):
            contents.append(args.portfolio.read_bytes())
            return 4
        with patch.object(archived.paired, "main", side_effect=capture) as compare:
            self.assertEqual(4, archived.main(self.args))
            compare.assert_called_once_with(self.args, selection=frozenset(self.files), expected_inputs=self.expected)
        self.assertEqual([canonical(self.portfolio)], contents)
        self.assertFalse(self.args.portfolio.exists())

    def test_rejects_mismatches_before_dispatch_without_exposing_any_evidence(self):
        def reject():
            stream = StringIO()
            with patch.object(archived.paired, "main") as compare, redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(1, archived.main(self.args))
                compare.assert_not_called()
            self.assertNotIn("private", stream.getvalue())
            self.assertFalse(self.args.out.exists())
        self.pack()
        self.args.sha256 = "0" * 64
        reject()
        session = self.files["private-test-3"]
        state = session["state.json"]
        success = [dict(id=name, status="plan-verified") for name in self.report["selectedTrialIds"]]
        for obj, change in (
            (self.report, dict(mode="recheck")), (self.report, dict(portfolioSha256="bad")),
            (self.report, dict(planned=2)), (self.report, dict(portfolioTrials=2)),
            (self.report, dict(trials=self.report["trials"][:-1])), (self.report, dict(countsByStatus={})),
            (self.report, dict(selectedTrialIds=self.report["selectedTrialIds"][::-1])),
            (self.report, dict(trials=success, countsByStatus={"plan-verified": 3})),
            (self.case, dict(id="../private-test")), (self.case, dict(planProbe="synthetic")),
            (self.case, dict(target="synthetic")), (self.case, dict(goals=["private other", "b", "c"])),
            (state, dict(provider=dict(self.provider, version="v2"))), (state, dict(evidenceKind="recheck")),
            (state, dict(answers=[1])), (state, dict(repairCount=0)),
            (state["attempts"][1]["provider"], dict(model="private other")),
            (state["attempts"][0], dict(id="private other")), (state["attempts"][0], dict(requestSha256="bad")),
            (session, {"request.json": b"{}"}), (session, {"attempt-000/provider-request.json": b"{}"}),
        ):
            with self.subTest(field=next(iter(change))), patch.dict(obj, change):
                self.pack()
                reject()
        with patch.dict(session, {}, clear=True):
            self.pack()
            reject()
