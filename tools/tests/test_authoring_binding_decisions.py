# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Model decisions must remain grounded in the user's text and installed module contracts."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from binding_profile import BindingDialogue
from operations_profile import OperationDialogue, SourceOperationDialogue


class BindingDecisionTests(unittest.TestCase):
    def setUp(self):
        action = {"uses": "survey.inspect", "capabilities": ["INSPECT"], "requiredSystemConfig": {"sensor": []},
                  "inputs": {"object": "text", "labels": "map", "depth": "number"}, "requiredInputs": ["object"],
                  "sensitiveInputs": [], "additionalParams": False, "continuity": {"requires": [], "provides": []},
                  "literalKinds": {"text": ["text"], "map": ["map"], "number": ["number"]}}
        caps = [{"capability": name, "description": name, "optionalParams": [], "requiredParams": [], "bindingOnlyParams": []}
                for name in ("INSPECT", "RENEW")]
        self.payload = {"output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]},
                        "input": {"request": {"mode": "DRAFT", "userText": "Use Survey for a-4. Use Paper for b-2.",
                                              "context": {"values": {"label": "b-2"}}},
                                  "capabilityCatalog": caps, "moduleBindings": [action], "userAnswers": [],
                                  "compilerFeedback": None, "previousResponse": None}}
        self.step = {"capability": "INSPECT", "requestedModule": "Survey", "uses": "survey.inspect", "systemType": "sensor",
                     "params": {"object": "a-4"}, "after": []}

    def test_source_literals_cannot_be_overwritten_by_a_model_selection(self):
        self.payload["input"]["sourceOperation"] = {"capability": "INSPECT", "parameters": {"object": "a-4"}}
        dialogue = SourceOperationDialogue(self.payload)
        selection = {"uses": "survey.inspect", "systemType": "sensor"}
        step, = dialogue.reply(selection)["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual("a-4", step["params"]["object"])
        with self.assertRaises(ValueError):
            dialogue.reply(dict(selection, params={"object": "b-2"}))
        with self.assertRaises(ValueError):
            dialogue.reply(dict(selection, uses="paper.inspect"))
        self.payload["input"]["sourceOperation"]["parameters"] = {"unsupported": "a-4"}
        empty = SourceOperationDialogue(self.payload)
        self.assertEqual("cannot-plan", empty.reply({"unavailable": True})["kind"])

    def test_source_sequence_pins_occurrences_and_requires_every_implementation(self):
        operations = [{"capability": "INSPECT", "parameters": {"object": value}} for value in ("a-4", "b-2")]
        self.payload["input"]["sourceSequence"] = operations
        dialogue = SourceOperationDialogue(self.payload)
        action = {"uses": "survey.inspect", "systemType": "sensor"}
        selected = {"step1": action, "step2": action}
        steps = dialogue.reply(selected)["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(["a-4", "b-2"], [step["params"]["object"] for step in steps])
        self.assertEqual([[], [steps[0]["id"]]], [step["requires"] for step in steps])
        for incomplete in ({"step2": action}, dict(selected, step3=action), dict(selected, step1=dict(action, after=[]))):
            with self.assertRaises(ValueError):
                dialogue.reply(incomplete)
        operations[1]["capability"] = "RENEW"
        result = SourceOperationDialogue(self.payload).reply({"unavailable": True})
        self.assertEqual("cannot-plan", result["kind"])
        self.assertIn("RENEW", result["reason"])

    def reply(self, *steps):
        return BindingDialogue(self.payload).reply({"summary": "Review sensors.", "steps": list(steps)})

    def test_unavailable_work_wins_over_questions_even_when_it_follows_supported_work(self):
        missing = dict(self.step, params={"object": {"missing": True}})
        unsupported = {"capability": "RENEW", "requestedModule": None, "uses": None}
        for steps in [(missing, unsupported), (unsupported, missing)]:
            result = self.reply(*steps)
            self.assertEqual("cannot-plan", result["kind"])
            self.assertIn("RENEW", result["reason"])
            self.assertNotIn("normalizedIntent", result)
        self.assertEqual("clarify", self.reply(missing)["kind"])

    def test_wrong_tool_invented_name_and_configuration_have_distinct_explanations(self):
        for module, fragment in (("Paper", "No installed module action declares INSPECT with Paper"),
                                 ("Invented", "cannot be traced")):
            result = self.reply(dict(self.step, requestedModule=module))
            self.assertIn(fragment, result["reason"])
        dialogue = BindingDialogue(self.payload)
        forms = dialogue.unavailable_tools([])["oneOf"]
        words = next(form["enum"] for form in forms if "enum" in form)
        self.assertIn("Survey", words)
        self.assertNotIn("survey.inspect", words)
        result = self.reply(dict(self.step, requestedModule={"quote": "Survey"}))
        self.assertIn("normalizedIntent", result)
        self.payload["input"]["moduleBindings"][0]["requiredSystemConfig"] = {"sensor": ["endpoint"]}
        result = self.reply({"capability": "INSPECT", "requestedModule": "Survey", "uses": None})
        self.assertIn("configuration", result["reason"])

    def test_bound_tool_choice_excludes_resources_and_unrelated_implementations(self):
        self.payload["input"]["request"]["userText"] = "Inspect https://example.invalid with Survey, then use Paper."
        bound, unresolved, unimplemented = BindingDialogue(self.payload).schema()["$defs"]["step"]["oneOf"]
        self.assertEqual([None, "Survey"], bound["properties"]["requestedModule"]["enum"])
        self.assertEqual({"type": "null"}, unresolved["properties"]["uses"])
        self.assertIn("requestedModule", unresolved["required"])
        unresolved_forms = unresolved["properties"]["requestedModule"]["oneOf"]
        names = next(form["enum"] for form in unresolved_forms if "enum" in form)
        self.assertIn("Paper", names)
        self.assertNotIn("https://example.invalid", names)
        self.assertNotIn("Survey", names)
        self.assertNotIn({"type": "null"}, unresolved_forms)
        self.assertIn({"type": "null"}, unimplemented["properties"]["requestedModule"]["oneOf"])
        refused = self.reply({"capability": "INSPECT", "uses": None, "requestedModule": "https://example.invalid"})
        self.assertIn("must identify a tool", refused["reason"])
        self.payload["input"]["request"]["userText"] = "Inspect https://example.invalid."
        bound = BindingDialogue(self.payload).schema()["$defs"]["step"]["oneOf"][0]
        self.assertEqual([None], bound["properties"]["requestedModule"]["enum"])

    def test_questions_are_constrained_to_available_action_fields(self):
        dialogue = BindingDialogue(self.payload)
        question = dialogue.reply({"summary": "Inspect.", "steps": [dict(self.step, params={"object": {"missing": True}})]})
        self.assertEqual("What value should survey.inspect use for object?", question["questions"][0]["question"])
        with self.assertRaises(ValueError):
            dialogue.reply({"limitation": "The target cannot generate pipelines."})
        for params in ({"object": {"ask": "Which unrelated secret?"}}, {"other": {"missing": True}}):
            with self.assertRaises(ValueError):
                self.reply(dict(self.step, params=params))
        with self.assertRaises(ValueError):
            dialogue.reply({"summary": "Inspect.", "questions": ["Which application?"]})

    def test_canonical_literal_types_and_nested_integer_precision(self):
        ctx = self.payload["input"]["request"]["context"]
        for field, value in (("labels", "a-4"), ("object", {"context": "/values"})):
            self.assertEqual("cannot-plan", self.reply(dict(self.step, params={"object": "a-4", field: value}))["kind"])
        for number in (2**53 + 1, 2**63, "1e-800", "1.00000000000000001"):
            ctx["number"] = number
            denied = self.reply(dict(self.step, params={"object": "a-4", "depth": {"context": "/number"}}))
            self.assertEqual("cannot-plan", denied["kind"])
        ctx["values"]["samples"] = [2**53 + 1]
        step = dict(self.step, params={"object": "a-4", "labels": {"context": "/values"}})
        self.assertEqual("cannot-plan", self.reply(step)["kind"])
        ctx["values"]["samples"] = [2**53]
        reply = self.reply(step)
        self.assertEqual(ctx["values"], reply["normalizedIntent"]["workflows"][0]["steps"][0]["params"]["labels"])

    def test_stable_profile_checks_the_current_inventory_and_can_read_a_saved_v2_inventory(self):
        step = {k: v for k, v in self.step.items() if k != "requestedModule"}
        def reply(params):
            graph = {"summary": "Inspect.", "questions": [], "steps": [dict(step, params=params)]}
            return OperationDialogue(self.payload, bindings=True).reply(graph)
        self.assertEqual("cannot-plan", reply({"object": "a-4", "labels": "b-2"})["kind"])
        del self.payload["input"]["moduleBindings"][0]["literalKinds"]
        self.assertIn("normalizedIntent", reply({"object": "a-4"}))
        self.payload["input"]["request"]["context"]["depth"] = 2**53 + 1
        self.assertEqual("cannot-plan", reply({"object": "a-4", "depth": {"context": "/depth"}})["kind"])
        with self.assertRaisesRegex(ValueError, "compiler"):
            BindingDialogue(self.payload)

    def test_schema_uses_the_entire_semantic_inventory_and_validates_crossed_bindings(self):
        dialogue = BindingDialogue(self.payload)
        variants = dialogue.schema()["$defs"]["step"]["oneOf"]
        self.assertIn("RENEW", variants[-1]["properties"]["capability"]["enum"])
        self.assertEqual("null", variants[-1]["properties"]["uses"]["type"])
        self.assertEqual("cannot-plan", self.reply(dict(self.step, uses="survey.renew"))["kind"])
        with self.assertRaises(ValueError):
            self.reply(dict(self.step, systemType="absent"))
        other = copy.deepcopy(self.step)
        other.update(params={"object": "b-2"}, after=[1])
        first, second = self.reply(self.step, other)["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual([first["id"]], second["requires"])
