# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Field labels and declared result types disambiguate named inputs on a checked workflow."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from source_operands import review_source_operands


class SourceOperandTests(unittest.TestCase):
    def setUp(self):
        self.dialogue = SimpleNamespace(
            actions={"load.item": {"inputs": {}, "outputs": {"path": "text", "ok": "boolean"}},
                     "format.item": {"inputs": {"pattern": "text"}, "outputs": {"status": "number", "bytes": "text", "ok": "boolean"}}},
            choices={"INSPECT": SimpleNamespace(fields={"sample": "any", "suite": "text"}, required=[]),
                     "NOTICE": SimpleNamespace(fields={"channel": "text", "to": "text"})},
            capabilities={"LOAD": {}, "FORMAT": {}, "INSPECT": {}, "NOTICE": {"category": "communication"}},
            arguments=SimpleNamespace(context={}), inputs={"userAnswers": []},
            conversation=lambda prompt, *, goal: [prompt, goal])
        self.steps = [
            {"kind": "operation", "id": "one", "capability": "LOAD", "uses": "load.item", "params": {}},
            {"kind": "operation", "id": "two", "capability": "FORMAT", "uses": "format.item", "requires": ["one"],
             "params": {"pattern": "ref:one.path", "profile": "pkg/small"}},
            {"kind": "operation", "id": "three", "capability": "INSPECT", "requires": ["two"],
             "params": {"sample": "ref:two.status", "suite": "trial-17"}}]
        self.intent = {"workflows": [{"body": self.steps}]}
        self.clauses = {"c1": "Load the input.", "c2": "Use pattern shapes/reef with profile pkg/small.",
                        "c3": "Run trial-17 over the generated text."}

    def test_named_operand_and_requested_output_correct_both_edges_without_changing_order(self):
        model = Mock(side_effect=[{"role": "requested operand"}, {"type": "text"}])
        review_source_operands(self.dialogue, self.intent, self.clauses, model)
        self.assertEqual("shapes/reef", self.steps[1]["params"]["pattern"])
        self.assertEqual("ref:two.bytes", self.steps[2]["params"]["sample"])
        self.assertEqual(["one"], self.steps[1]["requires"])
        self.assertEqual(["two"], self.steps[2]["requires"])

    def test_negative_example_and_a_requested_numeric_result_preserve_the_producers(self):
        self.clauses["c2"] = "For profile pkg/small use the loaded result. Ignore pattern shapes/reef."
        self.clauses["c3"] = "Inspect the exit status for trial-17."
        review_source_operands(self.dialogue, self.intent, self.clauses,
                               Mock(side_effect=[{"role": "excluded alternative"}, {"type": "number"}]))
        self.assertEqual("ref:one.path", self.steps[1]["params"]["pattern"])
        self.assertEqual("ref:two.status", self.steps[2]["params"]["sample"])

    def test_two_compatible_result_fields_require_disambiguation(self):
        self.dialogue.actions["format.item"]["outputs"]["copy"] = "text"
        with self.assertRaisesRegex(ValueError, "Multiple producer fields"):
            review_source_operands(self.dialogue, self.intent, self.clauses,
                                   Mock(side_effect=[{"role": "requested operand"}, {"type": "text"}]))

    def test_repeated_source_anchors_do_not_authorize_a_rewrite(self):
        self.clauses["c4"] = "For pkg/small exclude pattern shapes/reef; keep trial-17 for another run."
        model = Mock(side_effect=AssertionError("ambiguous operation instruction"))
        review_source_operands(self.dialogue, self.intent, self.clauses, model)
        self.assertEqual("ref:one.path", self.steps[1]["params"]["pattern"])
        self.assertEqual("ref:two.status", self.steps[2]["params"]["sample"])

    def test_generic_destination_and_explicit_channel_are_distinguished(self):
        for phrase, replies, field in (
                ("Send the result to survey-ops.", [{"channelWording": "Send"}, {"meaning": "action"}], "to"),
                ("Notify the channel survey-ops.", [{"channelWording": "channel"}], "channel"),
                ("Napiš do kanálu survey-ops.", [{"channelWording": "kanálu"}, {"meaning": "channel"}], "channel")):
            node = {"kind": "operation", "id": "notice", "capability": "NOTICE", "params": {"channel": "survey-ops"}}
            review_source_operands(self.dialogue, {"workflows": [{"body": [node]}]}, {"c1": phrase}, Mock(side_effect=replies))
            self.assertEqual({field: "survey-ops"}, node["params"])

    def test_words_describing_a_returned_value_do_not_become_literal_configuration(self):
        self.dialogue.capabilities["INSPECT"]["authoringAliases"] = {"sample": ["item"]}
        node = {"kind": "operation", "id": "read", "capability": "INSPECT",
                "params": {"sample": "ref:one", "area": "produced by collection", "filter": "identifier",
                           "suite": "trial-17", "note": "ivory"}}
        source = "Inspect the identifier produced by collection using trial-17 with the note ivory."
        review_source_operands(self.dialogue, {"workflows": [{"body": [node]}]}, {"c1": source},
                               Mock(return_value={"fixed": ["trial-17", "ivory"]}))
        self.assertEqual({"sample": "ref:one", "suite": "trial-17", "note": "ivory"}, node["params"])

    def test_independent_fixed_input_and_followup_survive_beside_a_producer(self):
        node = {"kind": "operation", "id": "read", "capability": "INSPECT",
                "params": {"sample": "ref:one", "detail": "produced by collection",
                           "filter": "ivory", "location": "north"}}
        self.dialogue.inputs["userAnswers"] = [{"question": "Which location?", "answer": "north"}]
        source = "Inspect the item produced by collection for ivory in the north."
        model = Mock(return_value={"fixed": ["ivory"]})
        review_source_operands(self.dialogue, {"workflows": [{"body": [node]}]}, {"c1": source}, model)
        self.assertEqual({"sample": "ref:one", "filter": "ivory", "location": "north"}, node["params"])
        model.assert_called_once()
