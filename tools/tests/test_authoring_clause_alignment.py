# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Clause identity survives duplicate wording, slot renaming and sketch repair."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import catalog_draft
from record_integrity import occurrences
from source_sequence import rebind_reconciled
from source_slots import align_instructions, bind_source_slots
from staged_profile import ClauseSelection, StagedDialogue


class ClauseAlignmentTests(TestCase):
    def setUp(self):
        data = inputs()
        data["input"]["capabilityCatalog"][0].update(
            capability="SENSE", optionalParams=["item"], authoringAliases={"resource": ["item"]})
        data["input"]["request"]["userText"] = (
            "Sense plaza-7 at most 5 times 8 seconds apart. On failure deliver to pier-9 and recover. " * 2)
        self.draft = catalog_draft(StagedDialogue(data))
        self.clauses = ClauseSelection(self.draft.dialogue).clauses
        layout = {}
        sketch = ('try:\n    with retry(attempts=5, delay=8):\n        SENSE("plaza-7")\n'
                  'except Failure:\n    DELIVER("pier-9")\n')
        self.proposal = self.draft.read(sketch * 2, capture_layout=layout)
        self.plan = layout["plan"]
        self.positions = {"s1": "c1", "s2": "c2", "s3": "c3", "s4": "c4"}

    def test_equal_sentences_support_separate_operations_in_both_binders(self):
        work, handler = {"resource": "plaza-7"}, {"destination": "pier-9"}
        responses = [{key: value} for key, value in zip(self.positions, [work, handler] * 2, strict=True)]
        bound = bind_source_slots(self.draft, self.plan, self.clauses,
                                  Mock(side_effect=[self.positions, *responses]))
        self.assertEqual(self.proposal, bound)

        # A previous sketch can retain non-consecutive IDs and use an alias.
        changed = deepcopy(self.proposal)
        calls = list(occurrences(changed["normalizedIntent"]))
        calls[2].node["id"] = "previous-16"
        calls[2].node["params"] = {"item": "plaza-7"}
        anchors = {call.node["id"]: key for call, key in zip(calls, self.clauses, strict=True)}
        ask = Mock(side_effect=[anchors, *([work, dict(handler, content=None)] * 2)])
        self.assertEqual(self.proposal, rebind_reconciled(self.draft, changed, self.clauses, ask))

    def test_reusing_either_source_position_cannot_authorize_another_identical_call(self):
        for field, position in (("s3", "c1"), ("s4", "c2")):
            with self.subTest(field=field):
                turn = self.positions | {field: position}
                self.assertIsNone(bind_source_slots(self.draft, self.plan, self.clauses, Mock(side_effect=[turn])))
                with self.assertRaisesRegex(ValueError, "own source instruction"):
                    rebind_reconciled(self.draft, self.proposal, self.clauses, Mock(side_effect=[turn]))

    def test_different_operations_can_share_a_clause_with_a_confirmed_position(self):
        names = {"x": "SENSE", "y": "DELIVER"}
        clause = "Sense sky-88 and deliver to relay-32."
        positions = {"c1": clause}
        ask = Mock(return_value={"x": "c1"})
        aligned = align_instructions(self.draft.dialogue, names, positions, {"y": "c1"}, ask)
        self.assertEqual({"x": clause, "y": clause}, aligned)
        self.assertEqual({"x"}, ask.call_args.args[1]["properties"].keys())
        self.assertIsNone(align_instructions(self.draft.dialogue, dict(names, y="SENSE"),
                                            positions, {"y": "c1"}, ask))

    def test_incomplete_or_unresolved_evidence_stops_before_binding(self):
        for decision in ("unresolved", "c99", None, ["c1"]):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                ask = Mock(side_effect=[dict(self.positions, s2=decision)])
                rebind_reconciled(self.draft, self.proposal, self.clauses, ask)
        for known in ({"x": "c99"}, {"foreign": "c1"}):
            with self.subTest(known=known), self.assertRaises(ValueError):
                align_instructions(self.draft.dialogue, {"x": "SENSE"}, self.clauses, known,
                                   Mock(side_effect=AssertionError("invalid confirmed evidence")))
