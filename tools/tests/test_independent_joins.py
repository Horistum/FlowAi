# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Public controls for host admission of reviewer-authored joined operations."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from authoring_host.contracts import HostError, canonical, loads, requirements


class IndependentJoinTests(unittest.TestCase):
    def setUp(self):
        self.doc = loads((ROOT / "conformance/operation-regions/joined.requirements.json").read_bytes())
        self.request = self.doc["request"]

    def read(self, document):
        return requirements(canonical(document), self.request)

    def test_only_confirmed_reviewers_can_supply_the_private_pair(self):
        self.assertEqual(self.doc, self.read(self.doc))
        for change in (dict(formatVersion=10), dict(formatVersion=9), dict(origin="MODEL_EXTRACTED"),
                       dict(origin="SOURCE_DECLARED"), dict(confirmation="PROVISIONAL"), dict(reviewerId="")):
            with self.subTest(change=change), self.assertRaises(HostError):
                self.read(dict(self.doc, **change))
        for key, value in (("position", True), ("action", ""), ("sourceQuote", "Different source")):
            altered = deepcopy(self.doc)
            row = altered["requirements"][0]
            (row if key == "sourceQuote" else row["check"])[key] = value
            with self.assertRaises(HostError):
                self.read(altered)

    def test_invalid_join_cannot_fall_back_to_direct_or_disappear(self):
        last = self.doc["requirements"][-1]["check"]
        join = last["valueFrom"]["body"]["join"]
        left, right = join["then"], join["otherwise"]
        for invalid in (None, {}, left, dict(join=join, **left), dict(join=dict(then=left)),
                        dict(join=dict(then=right, otherwise=left)), dict(join=dict(join, then=right)),
                        dict(join=dict(join, otherwise=dict(step=3, output="ok"))),
                        dict(join=dict(join, then=dict(step=True, output="ok"))),
                        dict(join=dict(join, then=dict(left, output="json.other")))):
            last["valueFrom"] = {"body": invalid}
            with self.subTest(ref=invalid), self.assertRaises(HostError):
                self.read(self.doc)
        del last["valueFrom"]
        with self.assertRaises(HostError):
            self.read(self.doc)
        self.read(dict(self.doc, formatVersion=10))

    def test_receiver_can_enter_a_later_decision_but_cannot_escape_a_parent(self):
        first, second, last = (row["check"] for row in self.doc["requirements"])
        outer = dict(kind="condition", node=1, arm="then", condition="scheduled")
        first["regionPath"].insert(0, outer)
        second["regionPath"].insert(0, outer)
        with self.assertRaises(HostError):
            self.read(self.doc)
        last["regionPath"] = [outer, dict(outer, node=2, condition="record")]
        self.read(self.doc)
        last["regionPath"] = second["regionPath"]
        with self.assertRaises(HostError):
            self.read(self.doc)
