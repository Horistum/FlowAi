# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Contract and literal grounding for the optional local operation-graph profile."""
import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "examples/goal-authoring/operations_profile.py"
SPEC = importlib.util.spec_from_file_location("operations_profile", SCRIPT)
PROFILE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROFILE)


class OperationsProfileTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]},
            "input": {"request": {"mode": "DRAFT", "userText": "Inspect Café-42 and the extended sample.",
                                  "context": {"a/b~c": [{"count": 2, "active": False}]}},
                      "userAnswers": [{"question": "Which site?", "answer": "Use east-9."}],
                      "previousResponse": {"generated": "made-up"}, "compilerFeedback": {"note": "compiler-only"},
                      "capabilityCatalog": [{"capability": "EXAMINE", "description": "Inspect the selected object.",
                                             "requiredParams": ["object"], "optionalParams": ["rules", "site", "system"],
                                             "bindingOnlyParams": ["system"], "requiredDesignQuestions": []}]}}
        self.dialogue = PROFILE.OperationDialogue(self.payload)

    def graph(self, *arguments, edges=()):
        return {"summary": "Inspect the named objects.", "questions": [],
                "steps": [{"capability": "EXAMINE", "params": params} for params in arguments],
                "dependencies": list(edges)}

    def test_catalog_limits_each_object_and_a_question_withholds_the_entire_graph(self):
        step = self.dialogue.schema()["$defs"]["step"]["oneOf"][0]["properties"]
        self.assertEqual("EXAMINE", step["capability"]["const"])
        self.assertEqual(["object"], step["params"]["required"])
        self.assertEqual({"object", "rules", "site"}, set(step["params"]["properties"]))
        result = self.dialogue.reply(self.graph({"object": "Café-42"}, {"object": {"ask": "Which object?"}}))
        self.assertEqual({"kind": "clarify", "questions": [{"id": "decision-1", "question": "Which object?"}]}, result)
        with self.assertRaises(ValueError):
            self.dialogue.reply(self.graph({"object": "Café-42", "system": "Café-42"}))

    def test_names_phrases_prior_answers_and_typed_context_preserve_exact_values(self):
        result = self.dialogue.reply(self.graph(
            {"object": "Café-42", "rules": {"context": "/a~1b~0c/0"}, "site": "east-9"},
            {"object": {"quote": "extended sample"}}, {"object": "Café-42"}, edges=[{"from": 1, "to": 3}]))
        nodes = result["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual({"object": "Café-42", "rules": {"count": 2, "active": False}, "site": "east-9"}, nodes[0]["params"])
        self.assertEqual("extended sample", nodes[1]["params"]["object"])
        self.assertEqual([[], [], [nodes[0]["id"]]], [node["requires"] for node in nodes])

    def test_only_one_missing_decision_is_presented_per_operations_turn(self):
        choices = self.dialogue.schema()["oneOf"]
        self.assertEqual(1, choices[0]["properties"]["questions"]["maxItems"])
        with self.assertRaises(ValueError):
            self.dialogue.reply({"summary": "Missing decisions.", "questions": ["Which object?", "Which site?"]})
        reply = self.dialogue.reply(self.graph({"object": {"ask": "Which object?"}, "site": {"ask": "Which site?"}}))
        self.assertEqual(["Which object?"], [q["question"] for q in reply["questions"]])

    def test_generated_values_and_partial_resource_names_cannot_supply_evidence(self):
        for ref in ("made-up", {"quote": "compiler-only"}, {"quote": "Café"}, {"context": "/absent"}):
            with self.subTest(ref=ref):
                result = self.dialogue.reply(self.graph({"object": ref}))
                self.assertEqual("cannot-plan", result["kind"])
                self.assertNotIn("normalizedIntent", result)

    def test_invalid_edges_are_never_dropped_or_inferred(self):
        for edge in ({"from": 2, "to": 1}, {"from": True, "to": 2}, {"from": 1, "to": 3}):
            with self.subTest(edge=edge), self.assertRaises(ValueError):
                self.dialogue.reply(self.graph({"object": "Café-42"}, {"object": "east-9"}, edges=[edge]))
        with self.assertRaises(ValueError):
            self.dialogue.reply({"summary": "Stop here", "questions": ["Which site?"], "steps": [], "dependencies": []})

    def test_literal_context_cannot_introduce_intent_references_or_expressions(self):
        self.payload["input"]["request"]["context"]["values"] = {"nested": ["secret:key"]}
        result = PROFILE.OperationDialogue(self.payload).reply(self.graph({"object": {"context": "/values"}}))
        self.assertEqual("cannot-plan", result["kind"])

    def test_catalog_of_bound_only_operations_still_allows_questions_and_limitations(self):
        self.payload["input"]["capabilityCatalog"][0]["requiredParams"].append("system")
        grammar = PROFILE.OperationDialogue(self.payload).schema()
        self.assertFalse(any("steps" in option["properties"] for option in grammar["oneOf"]))

    def test_examples_never_become_caller_history_or_evidence_for_an_argument(self):
        messages = self.dialogue.messages()
        self.assertEqual(["system", "user", "assistant", "user"], [m["role"] for m in messages])
        self.assertIn(self.payload["input"]["request"]["userText"], messages[1]["content"])
        self.assertEqual("Use east-9.", messages[-1]["content"])
        self.assertNotIn("<first value>", self.dialogue.arguments.atoms)
        self.assertNotIn("<operation>", self.dialogue.catalog)

    def module_dialogue(self, **overrides):
        binding = {"uses": "sensor.inspect", "capabilities": ["EXAMINE"],
                   "requiredSystemConfig": {"sensor": [], "remoteSensor": ["endpoint"]},
                   "inputs": {"object": "text", "count": "number", "active": "boolean", "credential": "secret"},
                   "continuity": {"requires": [], "provides": []},
                   "requiredInputs": ["object"], "sensitiveInputs": ["credential"], "additionalParams": False}
        self.payload["input"]["moduleBindings"] = [dict(binding, **overrides)]
        self.payload["input"]["request"]["userText"] += " Use 12 readings with active false."
        return PROFILE.OperationDialogue(self.payload, bindings=True)

    def test_boolean_fields_cannot_decode_an_unrelated_word_as_an_option(self):
        dialogue = self.module_dialogue()
        definitions = dialogue.schema()["$defs"]
        step = definitions["step"]["oneOf"][0]["properties"]["params"]["properties"]
        self.assertEqual({"$ref": "#/$defs/booleanArgument"}, step["active"])
        forms = definitions["booleanArgument"]["oneOf"]
        self.assertEqual(["false"], forms[0]["enum"])
        self.assertEqual(["/a~1b~0c/0/active"], forms[2]["properties"]["context"]["enum"])
        self.assertIn("ask", forms[-1]["properties"])
        self.payload["input"]["request"].update(userText="Keep it local.", context={})
        schema = PROFILE.OperationDialogue(self.payload, bindings=True).schema()
        choices = schema["$defs"]["booleanArgument"]["oneOf"]
        self.assertEqual(1, len(choices))
        self.assertIn("ask", choices[0]["properties"])

    def test_model_selects_declared_action_system_type_and_typed_arguments_on_each_step(self):
        dialogue = self.module_dialogue()
        graph = self.graph({"object": "Café-42", "count": "12", "active": "false"},
                           {"object": "east-9"}, edges=[{"from": 1, "to": 2}])
        del graph["dependencies"]
        for index, step in enumerate(graph["steps"]):
            step.update(uses="sensor.inspect", systemType="sensor", after=[1] if index else [])
        reply = dialogue.reply(graph)["normalizedIntent"]
        first, second = reply["workflows"][0]["steps"]
        self.assertEqual(["sensor", "sensor"], [s["type"] for s in reply["systems"]])
        self.assertEqual([s["name"] for s in reply["systems"]], [first["params"]["system"], second["params"]["system"]])
        self.assertEqual("sensor.inspect", first["uses"])
        self.assertEqual([first["id"]], second["requires"])
        self.assertIs(first["params"]["active"], False)
        self.assertEqual(12, first["params"]["count"])
        graph["steps"][1]["params"]["count"] = "east-9"
        self.assertEqual("cannot-plan", dialogue.reply(graph)["kind"])

    def test_binding_choices_exclude_unconfigured_systems_secrets_and_crossed_selectors(self):
        dialogue = self.module_dialogue()
        props, = [row["properties"] for row in dialogue.schema()["$defs"]["step"]["oneOf"]]
        self.assertEqual({"object", "count", "active"}, set(props["params"]["properties"]))
        self.assertEqual(["object"], props["params"]["required"])
        graph = self.graph({"object": "east-9"})
        step = graph["steps"][0]
        del graph["dependencies"]
        step.update(uses="sensor.inspect", systemType="sensor", after=[])
        for key, value in (("uses", "sensor.delete"), ("systemType", "remoteSensor"), ("capability", "DELETE")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                dialogue.reply(dict(graph, steps=[dict(step, **{key: value})]))
        for after in ([1], [True], None, "1"):
            with self.subTest(after=after), self.assertRaises(ValueError):
                dialogue.reply(dict(graph, steps=[dict(step, after=after)]))
        for params in ({}, {"object": "east-9", "credential": "east-9"}):
            with self.assertRaises(ValueError):
                dialogue.reply(dict(graph, steps=[dict(step, params=params)]))
        self.assertEqual("clarify", dialogue.reply(dict(graph, steps=[dict(step, params={"object": {"ask": "Which object?"}})]))["kind"])
        for overrides in ({"capabilities": []}, {"requiredInputs": ["credential"]}, {"requiredSystemConfig": {"remote": ["token"]}}):
            with self.subTest(overrides=overrides):
                schema = self.module_dialogue(**overrides).schema()
                self.assertFalse(any("steps" in option["properties"] for option in schema["oneOf"]))

    def test_other_host_protocols_require_the_full_profile(self):
        self.payload["output_schema"] = {"properties": {}}
        with self.assertRaisesRegex(ValueError, "draft goal dialogue"):
            PROFILE.OperationDialogue(self.payload)

    def test_scoped_repeated_action_keeps_each_steps_values_and_output_reference(self):
        self.module_dialogue(outputs={"name": "text"}, requiredOutputs=["name"])
        literal = dict(requiredCapability="EXAMINE", selectedBinding="sensor.inspect", parameters={"object": "Café-42"})
        reference = dict(requiredCapability="EXAMINE", selectedBinding="sensor.inspect", parameters={},
                         valueFrom={"object": {"step": 1, "output": "name"}})
        self.payload["input"]["infrastructureScope"] = {**literal, "operations": [literal, reference]}
        dialogue = PROFILE.SourceOperationDialogue(self.payload)
        choice = {"uses": "sensor.inspect", "systemType": "sensor"}
        result = dialogue.reply({"step1": choice, "step2": choice})["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(result[0]["params"]["object"], "Café-42")
        self.assertEqual(result[1]["params"]["object"], "ref:step_1.name")
        self.assertEqual(result[1]["requires"], [result[0]["id"]])
        binding = self.payload["input"]["moduleBindings"][0]
        for changes in ({"requiredOutputs": []}, {"requiredOutputs": "name"}, {"sensitiveOutputs": ["name"]},
                        *({"outputs": {"name": kind}} for kind in ("any", "secret", "unknown", "number"))):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "public output"):
                self.payload["input"]["moduleBindings"] = [dict(binding, **changes)]
                PROFILE.SourceOperationDialogue(self.payload).reply({"step1": choice, "step2": choice})
        self.payload["input"]["moduleBindings"] = [binding]
        del binding["requiredOutputs"]
        with self.assertRaisesRegex(ValueError, "guaranteed"):
            PROFILE.SourceOperationDialogue(self.payload).reply({"step1": choice, "step2": choice})
        binding["requiredOutputs"] = ["name"]
        reference["regionPath"] = ["otherwise"]
        dialogue = PROFILE.SourceOperationDialogue(self.payload)
        self.assertEqual(dialogue.reply({"unavailable": True})["kind"], "cannot-plan")
