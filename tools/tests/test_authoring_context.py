# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

from pathlib import Path
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from authoring_context import context
finally:
    sys.path.pop(0)


class AuthoringContextTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.post = ".flow-agent/route.yaml"
        self.recovery = ".flow-agent/recovery.yaml"
        self.parent = ".flow-agent/work-packages/host.yaml"
        self.package = ".flow-agent/work-packages/pairing.yaml"
        self.report = ".flow-agent/reports/pairing.md"
        self.state = ".flow-agent/release-state.yaml"
        decision = dict(nextItem="unit", activationState="active", workPackage=self.parent)
        self.docs = {
            ".flow-agent/roadmap.yaml": dict(currentDecision=dict(
                completedItem="old", nextItem="", postToolchainRoadmap=self.post)),
            self.post: dict(status="active", currentDecision=dict(decision, nextItemRoadmap=self.recovery),
                            recoveryRoadmap=dict(status="active", activationState="active",
                                                 path=self.recovery, activeItem="unit",
                                                 activeWorkPackage=self.parent)),
            self.recovery: dict(status="active", currentDecision=dict(decision, correctiveWorkPackage=self.parent),
                                authoringDevelopment=dict(status="active", selectedSlice="unit",
                                                          workPackage=self.parent, selectedFollowupSlice="pair",
                                                          selectedFollowupWorkPackage=self.package)),
            self.state: dict(
                roadmapState=dict(postToolchainRoadmap=self.post, nextRecoveryActivationState="active",
                                  nextRecoveryItem="unit", activeRecoveryWorkPackage=self.parent),
                recoveryBoundedAuthoring=dict(
                    candidate="unit", status="candidate", workPackage=self.parent,
                    report=".flow-agent/reports/host.md", liveEvaluationGate="unmeasured",
                    heldOutRenderGate="pending", recoveryClosure=False,
                    sourceGoalFidelity=dict(selectedSlice="pair", workPackage=self.package, report=self.report,
                                            baselineMain="snapshot", predecessorPullRequest=7,
                                            promotionBlocked=True, recoveryClosure=False))),
        }
        for path, version in ((self.parent, "unit"), (self.package, "pair")):
            self.docs[path] = dict(version=version, status="candidate", roadmapReference=self.recovery + "#unit")
        self.docs[self.package].update(baseline="snapshot", predecessorPullRequest=7)
        for path, data in self.docs.items():
            dest = self.root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(yaml.safe_dump(data), encoding="utf-8")
        (self.root / ".flow-agent/reports").mkdir()
        for path in (self.report, ".flow-agent/reports/host.md"):
            (self.root / path).write_text("report body", encoding="utf-8")

    def test_completed_index_leads_to_current_work(self):
        actual = context(self.root)
        self.assertEqual((actual["parent"], actual["focus"]), ("unit", "pair"))
        self.assertEqual((actual["package"], actual["report"]), (self.package, self.report))
        self.assertEqual(actual["liveEvaluationGate"], "unmeasured")
        self.assertIs(actual["promotionBlocked"], True)
        self.assertNotIn("report body", str(actual))

    def test_rejects_stale_inactive_or_malformed_authority(self):
        for path, keys, value in [
            (self.post, "currentDecision.nextItem", "elsewhere"),
            (self.recovery, "authoringDevelopment.status", "paused"),
            (self.recovery, "currentDecision.correctiveWorkPackage", self.package),
            (self.package, "version", "other"),
            (self.package, "baseline", "another"),
            (self.package, "predecessorPullRequest", 8),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.report", ".flow-agent/reports/host.md"),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.previousReport", self.report),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.selectedSlice", "old"),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.promotionBlocked", "false"),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.recoveryClosure", True),
            (self.state, "recoveryBoundedAuthoring.sourceGoalFidelity.report", ".flow-agent/evidence/private.md"),
            (self.state, "roadmapState", None),
        ]:
            with self.subTest(field=keys):
                file = self.root / path
                original = file.read_text(encoding="utf-8")
                obj = yaml.safe_load(original)
                target = obj
                *parents, field = keys.split(".")
                for key in parents:
                    target = target[key]
                target[field] = value
                file.write_text(yaml.safe_dump(obj), encoding="utf-8")
                with self.assertRaises(ValueError):
                    context(self.root)
                file.write_text(original, encoding="utf-8")

    def test_missing_and_redirected_report(self):
        report = self.root / self.report
        report.unlink()
        with self.assertRaisesRegex(ValueError, "missing or unsafe"):
            context(self.root)
        report.symlink_to(self.root / ".flow-agent/reports/host.md")
        with self.assertRaisesRegex(ValueError, "missing or unsafe"):
            context(self.root)

    def test_duplicate_keys_cannot_override_a_decision(self):
        with (self.root / self.post).open("a", encoding="utf-8") as file:
            file.write("status: active\n")
        with self.assertRaisesRegex(ValueError, "duplicate YAML key"):
            context(self.root)
