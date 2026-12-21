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
    def test_object_and_result_description_cannot_exchange_roles_across_a_data_edge(self):
        from source_slots import review_result_descriptions
        from test_authoring_staged import capability

        for phrase, rule in (("the angle returned by forming", "the generated shape"),
                             ("úhlu vráceného z tváření", "vytvořeného tvaru")):
            data = inputs()
            data["input"]["capabilityCatalog"] = [
                capability("DESIGN", ["model"]),
                dict(capability("FORM", ["sample"]), optionalParams=["template", "profile"]),
                dict(capability("COMPARE", []), optionalParams=["object", "item", "angle", "mode"],
                     authoringAliases={"object": ["item"]})]
            data["input"]["request"]["userText"] = (
                f"Design jig-74. Form plate-27 using {rule}, then compare it against {phrase}.")
            draft = catalog_draft(StagedDialogue(data))
            clauses = ClauseSelection(draft.dialogue).clauses
            layout = {}
            sketch = ('a = DESIGN(model="jig-74")\nb = FORM(sample="plate-27", template=a)\n'
                      f'COMPARE(object=b, angle="{phrase}")')
            plan = draft.read(sketch, capture_layout=layout)
            original = deepcopy(plan)
            links = {"s2": "template from s1", "s3": "angle from s2"}
            for wrong in (dict(links, s3="angle from s1"), dict(links, s3="mode from s2"),
                          dict(links, s2="profile from s1"), dict(links, s3="unresolved")):
                with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                    review_result_descriptions(layout, plan, clauses, Mock(return_value=wrong))
                self.assertEqual(original, plan)
            review_result_descriptions(layout, plan, clauses, Mock(return_value=links))
            steps = plan["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(steps[:2], original["normalizedIntent"]["workflows"][0]["body"][:2])
            self.assertEqual({"object": "plate-27", "angle": "ref:s2"}, steps[2]["params"])
            self.assertEqual(["s2"], steps[2]["requires"])
            review_result_descriptions(layout, plan, clauses, Mock(side_effect=[]))

    def test_description_repair_preserves_unrelated_inputs_on_both_ends_of_the_edge(self):
        from source_slots import review_result_descriptions
        from test_authoring_staged import capability

        data = inputs()
        data["input"]["capabilityCatalog"] = [
            capability("SELECT", ["stock"]),
            dict(capability("PRINT", ["piece"]), optionalParams=["pattern", "medium", "style"]),
            dict(capability("MEASURE", ["sample"]), optionalParams=["baseline", "unit"])]
        data["input"]["request"]["userText"] = (
            "Select batch-5. Print chip-74 on glass using the generated pattern, "
            "then measure it in microns against the baseline returned by printing.")
        draft = catalog_draft(StagedDialogue(data))
        clauses = ClauseSelection(draft.dialogue).clauses
        links = {"s2": "pattern from s1", "s3": "baseline from s2"}
        for primary in ('"chip-74"', 'made'):
            layout = {}
            sketch = ('selected = SELECT(stock="batch-5")\n'
                      'made = PRINT(piece="chip-74", pattern=selected, medium="glass")\n'
                      f'MEASURE(sample={primary}, baseline="the baseline returned by printing", unit="microns")')
            plan = draft.read(sketch, capture_layout=layout)
            before = deepcopy(plan)
            for wrong in (dict(links, s2="style from s1"), dict(links, s2="medium from s1"),
                          dict(links, s3="unit from s2")):
                with self.subTest(primary=primary, wrong=wrong), self.assertRaises(ValueError):
                    review_result_descriptions(layout, plan, clauses, Mock(return_value=wrong))
                self.assertEqual(before, plan)
            review_result_descriptions(layout, plan, clauses, Mock(return_value=links))
            steps = plan["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(before["normalizedIntent"]["workflows"][0]["body"][:2], steps[:2])
            self.assertEqual({"sample": "chip-74", "baseline": "ref:s2", "unit": "microns"}, steps[2]["params"])
            self.assertEqual(["s2"], steps[2]["requires"])

    def test_a_result_review_cannot_silently_drop_an_unclaimed_description(self):
        from source_slots import review_result_descriptions
        from test_authoring_staged import capability

        data = inputs()
        data["input"]["capabilityCatalog"] = [
            capability("READ", ["object"]),
            dict(capability("GROUP", ["object"]), optionalParams=["input"]),
            dict(capability("CHECK", ["object"]), optionalParams=["left", "right"])]
        data["input"]["request"]["userText"] = (
            "Read table-2. Group batch-7 using the returned rows and "
            "check it against the generated total and the returned median.")
        draft = catalog_draft(StagedDialogue(data))
        clauses = ClauseSelection(draft.dialogue).clauses
        layout = {}
        sketch = ('first = READ(object="table-2")\n'
                  'second = GROUP(object="batch-7", input=first)\n'
                  'CHECK(object="batch-7", left="the generated total", right="the returned median")')
        plan = draft.read(sketch, capture_layout=layout)
        original = deepcopy(plan)
        for field in ("left", "right"):
            links = {"s2": "input from s1", "s3": field + " from s2"}
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "discard"):
                review_result_descriptions(layout, plan, clauses, Mock(return_value=links))
            self.assertEqual(original, plan)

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
