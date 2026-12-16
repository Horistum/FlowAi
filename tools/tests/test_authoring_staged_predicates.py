# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""A staged decision must use the named, non-null Boolean producer in its actual scope."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from staged_profile import ClauseSelection, StagedDialogue


class StagedPredicateTests(unittest.TestCase):
    def setUp(self):
        capability = {"capability": "VERIFY", "description": "Read status", "requiredParams": [],
                      "optionalParams": ["resource"], "requiredDesignQuestions": [], "bindingOnlyParams": []}
        self.action = {"uses": "reader.check", "capabilities": ["VERIFY"], "requiredSystemConfig": {"reader": []},
                       "inputs": {"resource": "text"}, "outputs": {"ready": "boolean", "other": "boolean", "value": "text"},
                       "requiredInputs": ["resource"], "requiredOutputs": ["ready", "value"], "additionalParams": False,
                       "sensitiveInputs": [], "literalKinds": {"text": ["text"]}, "continuity": {"provides": [], "requires": []}}
        self.payload = {"output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]},
                        "input": {"capabilityCatalog": [capability], "moduleBindings": [self.action], "userAnswers": [],
                                  "compilerFeedback": None, "previousResponse": None,
                                  "request": {"mode": "DRAFT", "userText": "Read north. Read south. Check east.", "context": {}}}}
        self.read = {"do": "reader.check", "for": "north"}

    def test_unavailable_optional_nonboolean_and_sibling_predicates_are_rejected(self):
        author = StagedDialogue(self.payload)
        for ref in ("s1.other", "s1.value", "s2.ready", "unknown.ready"):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                author.details({"manual": False, "body": [self.read, {"if": ref, "then": [self.read], "otherwise": []}]})
        with self.assertRaisesRegex(ValueError, "visible"):
            author.details({"manual": False, "body": [self.read,
                            {"if": "s1.ready", "then": [self.read], "otherwise": [
                                {"if": "s2.ready", "then": [self.read], "otherwise": []}]}]})
        del self.action["requiredOutputs"]
        author = StagedDialogue(self.payload)
        self.assertFalse(any("if" in v["properties"] for v in author.schema()["$defs"]["statement"]["oneOf"]))
        with self.assertRaisesRegex(ValueError, "optional"):
            author.details({"manual": False, "body": [self.read, {"if": "s1.ready", "then": [self.read], "otherwise": []}]})

    def test_reordered_boolean_producers_keep_their_semantic_identity(self):
        clauses = ClauseSelection(StagedDialogue(self.payload))
        layout = clauses.next({
            "c1": {"actions": ["reader.check"], "onFailure": [], "controls": []},
            "c2": {"actions": ["reader.check"], "onFailure": [], "controls": []},
            "c3": {"actions": [{"at": "1:Check", "do": "VERIFY"}], "onFailure": [], "controls": ["@branch"]}})
        fields = layout.next({"body": ["s2", "s1", {"if": "s2.ready", "then": ["s3"], "otherwise": []}]})
        reply = fields.reply({"s1": {"resource": "south"}, "s2": {"resource": "north"}, "s3": {"resource": "east"}})
        south, north, conditional = reply["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("south", south["params"]["resource"])
        self.assertEqual("north", north["params"]["resource"])
        self.assertEqual("ref:" + south["id"] + ".ready", conditional["when"])
        self.assertEqual("east", conditional["then"][0]["params"]["resource"])

    def test_general_layout_cannot_move_a_failure_handler_to_the_main_path(self):
        clauses = ClauseSelection(StagedDialogue(self.payload))
        layout = clauses.next({
            "c1": {"actions": ["reader.check"], "onFailure": [], "controls": []},
            "c2": {"actions": [], "onFailure": [{"at": "1:Read", "do": "VERIFY"}], "controls": []},
            "c3": {"actions": [{"at": "1:Check", "do": "VERIFY"}], "onFailure": [], "controls": ["@order"]}})
        with self.assertRaisesRegex(ValueError, "outside"):
            layout.next({"body": ["s1", "s2", "s3"]})
