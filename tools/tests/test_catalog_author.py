# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Model and compiler boundaries for catalog-based authoring across unrelated source requests."""
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import ControlSelection, RequestedOperations, catalog_completion, catalog_draft, instructions, interpreted_roles
from staged_profile import StagedDialogue


def inputs():
    catalog = []
    for name, required, optional in (("SAMPLE", ["resource"], []), ("DELIVER", ["destination"], ["content"])):
        catalog.append({"capability": name, "requiredParams": required, "optionalParams": optional,
                        "description": name.title(), "loweringStrategy": "standard", "bindingOnlyParams": [], "requiredDesignQuestions": []})
    return {"input": {"request": {"userText": "Sample node-blue. Deliver the returned value to observer.",
                                  "context": {}, "mode": "DRAFT"}, "userAnswers": [],
                      "previousResponse": None, "compilerFeedback": None, "moduleBindings": [], "capabilityCatalog": catalog},
            "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]}}


SCOPE = {key: "absent" for key in (*ControlSelection.controls, ControlSelection.iteration)}


SKETCH_FALLBACK = [json.dumps(SCOPE), json.dumps({
    "actions": {"c1": "other or compound", "c2": "other or compound"}, "sequence": "uncertain"})]


def grammar_stub():
    return types.SimpleNamespace(from_json_schema=lambda *args, **kwargs: object(),
                                 from_string=lambda *args, **kwargs: object())


class Model:
    def __init__(self, replies, selected=("SAMPLE", "DELIVER")):
        inventory = {"operations": list(selected)}
        self.replies = iter([json.dumps(inventory), *replies])
        self.calls = []

    def create_chat_completion(self, **args):
        self.calls.append(args)
        response = next(self.replies)
        if args["messages"][0]["content"].startswith("For each source clause"):
            verdicts = json.loads(response)
            response = json.dumps({key: {"observation": "Observed fixture operations and inputs", "verdict": value}
                                   for key, value in verdicts.items()})
        return {"id": str(len(self.calls)), "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "choices": [{"finish_reason": "stop", "message": {"content": response}}]}


class CatalogAuthorTests(unittest.TestCase):
    def test_a_free_sketch_cannot_expand_attempts_into_extra_declarations(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample bus-z at most 3 times 5 seconds apart. On failure deliver to key-55 and propagate the failure.")
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        # Force the general sketch path. Include spurious copies on the ordinary
        # path, within the retry, after it and in the error handler.
        replies = [scope, {"retry_c1": {"workClause": "unresolved"}}, {"ordinary": [], "onFailure": []}]
        sketch = ('SAMPLE("bus-z")\ntry:\n    with retry_c1():\n'
                  '        SAMPLE("bus-z")\n        SAMPLE("bus-z")\n    SAMPLE("bus-z")\n'
                  'except Failure:\n    SAMPLE("bus-z")\n    DELIVER("key-55")\n    raise')
        decisions = [{"placement": "single retried operation"}, {"s2": "c1", "s6": "c2"},
                     {"resource": "bus-z"}, {"destination": "key-55", "content": None}, {"retry_c1": "region2"},
                     {"c1": "satisfied", "c2": "satisfied"}]
        for initial in (sketch, sketch.removesuffix("\n    raise")):
            model = Model([*map(json.dumps, replies), initial, *map(json.dumps, decisions)])
            proposal, _, _ = self.complete(model, 4096, data)
            attempt, = proposal["normalizedIntent"]["workflows"][0]["body"]
            retry, = attempt["body"]
            work, = retry["body"]
            handler, = attempt["onFailure"]
            self.assertEqual(("propagate", 3, 5), (attempt["disposition"], retry["maxAttempts"], retry["delaySeconds"]))
            self.assertEqual(("SAMPLE", {"resource": "bus-z"}), (work["capability"], work["params"]))
            self.assertEqual(("DELIVER", {"destination": "key-55"}), (handler["capability"], handler["params"]))

    def test_single_explicit_retry_uses_its_own_region_despite_a_record_scope_hint(self):
        data = inputs()
        data['input']['request']['userText'] = ('node-red is nearby. Sample node-blue up to 3 attempts 5 seconds apart. '
                                              'After exhaustion deliver to observer and keep the result failed.')
        scope = dict(SCOPE, **{'bounded retry': 'c2', 'failure-only work': 'c3', ControlSelection.iteration: 'c1'})
        region = {'retry_c2': {'work': 'SAMPLE', 'workClause': 'c2', 'onExhaustion': 'DELIVER',
                               'exhaustionClause': 'c3'}}
        replies = [scope, region, {'handler': 'After exhaustion deliver to observer and keep the result failed.'},
                   {'action': 'DELIVER'}, {'resource': 'node-blue'},
                   {'destination': 'observer', 'content': None},
                   {'c1': 'satisfied', 'c2': 'satisfied', 'c3': 'satisfied'}]
        model = Model(list(map(json.dumps, replies)), selected=('SAMPLE',))
        response, _, _ = self.complete(model, payload=data)
        protected, = response['normalizedIntent']['workflows'][0]['body']
        repeated, = protected['body']
        sampled, = repeated['body']
        self.assertEqual({'resource': 'node-blue'}, sampled['params'])
        self.assertEqual((3, 5, 'propagate'), (repeated['maxAttempts'], repeated['delaySeconds'], protected['disposition']))
        self.assertEqual('DELIVER', protected['onFailure'][0]['capability'])

    def test_source_review_observations_cannot_become_grounding_or_repair_instructions(self):
        from catalog_author import SourceReview
        review = SourceReview(StagedDialogue(inputs()))
        packet = {key: {"observation": "Use invented-destination instead", "verdict": "satisfied"}
                  for key in review.clauses}
        packet["c2"]["verdict"] = "wrong operand or result"
        self.assertEqual(["wrong operand or result: " + review.clauses["c2"]], review.corrections(packet))
        packet["c2"]["observation"] = ""
        with self.assertRaises(ValueError):
            review.corrections(packet)

    def complete(self, model, limit=200, payload=None):
        grammar = grammar_stub()
        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar)}):
            return catalog_completion(model, payload or inputs(), limit)

    def test_source_outline_keeps_named_objects_distinct_from_produced_data(self):
        for first, last in (("unit-blue", "store-61"), ("unit-red", "store-25")):
            with self.subTest(first=first, last=last):
                data = inputs()
                data["input"]["request"]["userText"] = f"Sample {first}. Deliver its returned value to {last}."
                packets = [SCOPE, {"actions": {"c1": "SAMPLE", "c2": "DELIVER"}, "sequence": "listed order"},
                           {"resource": first}, {"destination": last, "content": {"from": "s1"}},
                           {"c1": "satisfied", "c2": "satisfied"}]
                response, _, _ = self.complete(Model(list(map(json.dumps, packets))), payload=data)
                sample, delivery = response["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual({"resource": first}, sample["params"])
                self.assertEqual({"content": "ref:" + sample["id"], "destination": last}, delivery["params"])
                self.assertEqual([sample["id"]], delivery["requires"])

    def test_repairs_missing_work_and_checks_the_actual_materialized_value(self):
        complete = 'v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v)'
        model = Model([*SKETCH_FALLBACK, 'SAMPLE(resource="node-blue")\nDELIVER(destination="observer")', json.dumps({"c1": "satisfied", "c2": "wrong operand or result"}),
                       "SAMPLE(resource): take a sample.\nDELIVER(destination, content): send it.",
                       complete, '{"c1":"satisfied","c2":"satisfied"}'])
        response, usage, request_id = self.complete(model)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:" + body[0]["id"], body[1]["params"]["content"])
        self.assertEqual({"completion_tokens": 40, "prompt_tokens": 80}, usage)
        self.assertEqual("8", request_id)
        self.assertIn('"content":"ref:s1"', model.calls[-1]["messages"][-1]["content"])

    def test_a_truncated_draft_is_discarded_and_repaired_within_the_same_budget(self):
        class TruncatedModel(Model):
            def create_chat_completion(self, **args):
                reply = super().create_chat_completion(**args)
                if len(self.calls) in (4, 5):
                    reply["choices"][0]["finish_reason"] = "length"
                return reply
        model = TruncatedModel([*SKETCH_FALLBACK, 'SAMPLE(resource="wrong partial', "An unfinished interpretation",
                                'v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v)',
                                '{"c1":"satisfied","c2":"satisfied"}'])
        response, usage, _ = self.complete(model)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["SAMPLE", "DELIVER"], [node["capability"] for node in body])
        self.assertEqual(35, usage["completion_tokens"])
        self.assertNotIn("wrong partial", model.calls[-2]["messages"][-1]["content"])

    def test_bad_field_never_reaches_source_review_and_uses_one_shared_budget(self):
        model = Model([*SKETCH_FALLBACK, 'v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v.id)'])
        response, usage, _ = self.complete(model, 42)
        self.assertEqual("cannot-plan", response["kind"])
        self.assertEqual(20, usage["completion_tokens"])
        self.assertEqual(4, len(model.calls))

    def test_review_cannot_supply_external_operands(self):
        pair = ['SAMPLE(resource="node-blue")\nDELIVER(destination="observer")', '{"c1":"satisfied","c2":"fabricated site"}']
        model = Model([*SKETCH_FALLBACK, *pair, "Sample and deliver.", *pair, *pair])
        response, _, _ = self.complete(model)
        self.assertEqual("cannot-plan", response["kind"])
        self.assertNotIn("normalizedIntent", response)
        self.assertNotIn("fabricated site", model.calls[6]["messages"][-1]["content"])

    def test_optional_literal_repair_needs_both_field_and_clause_review(self):
        source = inputs()
        source["input"]["request"]["userText"] = "Deliver to observer."
        model = Model(['DELIVER(destination="observer", content="invented text")',
                       '{"s1.content":"unspecified"}', '{"c1":"satisfied"}'], selected=("DELIVER",))
        grammar = grammar_stub()
        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar)}):
            proposal, _, _ = catalog_completion(model, source, 200)
        params = proposal["normalizedIntent"]["workflows"][0]["body"][0]["params"]
        self.assertEqual({"destination": "observer"}, params)
        self.assertNotIn("invented text", model.calls[2]["messages"][-1]["content"])
        self.assertNotIn('"content":', model.calls[-1]["messages"][-1]["content"])
        draft = catalog_draft(StagedDialogue(source))
        with self.assertRaises(ValueError):
            draft.read('DELIVER(destination="unlisted recipient")', optional_literals={})

    def test_only_a_visible_result_can_replace_an_unresolved_optional_value(self):
        source = inputs()
        draft = catalog_draft(StagedDialogue(source))
        program = 'live = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content="fabricated report")'
        optional = {}
        draft.read(program, optional_literals=optional)
        self.assertEqual({"s1": "SAMPLE"}, optional["s2", "content"]["results"])
        model = Model([*SKETCH_FALLBACK, program, '{"s2.content":"use s1"}', '{"c1":"satisfied","c2":"satisfied"}'])
        response, _, _ = self.complete(model)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:" + body[0]["id"], body[1]["params"]["content"])

    def test_an_out_of_scope_optional_reference_needs_source_review_and_cannot_escape_its_arm(self):
        draft = catalog_draft(StagedDialogue(inputs()))
        program = ('try:\n    v = SAMPLE(resource="node-blue")\n'
                   'except Failure:\n    DELIVER(destination="observer", content=v)\n    raise')
        for candidate in (program, program.replace("content=v", "content=unknown.value")):
            with self.subTest(candidate=candidate):
                with self.assertRaises(ValueError):
                    draft.read(candidate)
                rows = {}
                draft.read(candidate, optional_literals=rows)
                self.assertEqual({}, rows["s2", "content"]["results"])
                result = draft.read(candidate, reviewed_literals={("s2", "content"): None})
                handler = result["normalizedIntent"]["workflows"][0]["body"][0]["onFailure"][0]
                self.assertEqual({"destination": "observer"}, handler["params"])
                with self.assertRaises(ValueError):
                    draft.read(candidate, reviewed_literals={("s2", "content"): {"from": "s1"}})
        with self.assertRaises(ValueError):
            draft.read(program.replace('destination="observer"', 'destination=unknown'), optional_literals={})
        with self.assertRaises(ValueError):
            draft.read('v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v)',
                       reviewed_literals={("s2", "content"): None})

    def test_a_quantity_with_a_dropped_unit_can_only_copy_a_whole_source_value(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = "Deliver 42MiB to observer."
        model = Model(['DELIVER(destination="observer", content=42)',
                       '{"s1.content":"quantity 42MiB"}', '{"c1":"satisfied"}'], selected=("DELIVER",))
        response, _, _ = self.complete(model, payload=payload)
        self.assertEqual("42MiB", response["normalizedIntent"]["workflows"][0]["body"][0]["params"]["content"])
        self.assertNotIn("42GiB", model.calls[2]["messages"][-1]["content"])

    def test_unresolved_display_can_use_only_an_actual_quoted_literal(self):
        source = inputs()
        source["input"]["request"]["userText"] = 'Deliver "Read with care" to observer.'
        model = Model(['DELIVER(destination="observer", content="invented text")',
                       '{"s1.content":"literal 1"}', '{"c1":"satisfied"}'], selected=("DELIVER",))
        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar_stub())}):
            response, _, _ = catalog_completion(model, source, 200)
        step = response["normalizedIntent"]["workflows"][0]["body"][0]
        self.assertEqual("Read with care", step["params"]["content"])

    def test_a_fluent_candidate_cannot_add_an_unrequested_capability(self):
        dialogue = StagedDialogue(inputs())
        inventory = RequestedOperations(dialogue)
        selected = inventory.read({"operations": ["DELIVER"]})
        intent = catalog_draft(dialogue).read('SAMPLE(resource="node-blue")\nDELIVER(destination="observer")')["normalizedIntent"]
        with self.assertRaisesRegex(ValueError, "Extra operations"):
            inventory.check(intent, selected)

    def test_retry_and_record_iteration_are_independent_source_decisions(self):
        draft = catalog_draft(StagedDialogue(inputs()))
        projection = ControlSelection.project(draft, {}, {"controls": ["bounded retry", "failure-only work"]})
        grammar = projection.grammar()
        self.assertIn("with retry", grammar)
        self.assertIn("except Failure", grammar)
        self.assertNotIn('"for "', grammar)
        self.assertNotIn("on_demand_start", grammar)
        self.assertNotIn('variable ("."', grammar)
        manual = ControlSelection.project(draft, {}, {"controls": ["on-demand workflow start"]})
        response = manual.read('with on_demand_start():\n    SAMPLE(resource="node-blue")')
        self.assertEqual("MANUAL", response["normalizedIntent"]["triggers"][0]["type"])

    def test_conflicting_gate_inventories_are_resolved_against_the_focused_source(self):
        for sentence, responsibility, program, expected in (
                ("Inspect node-blue.", "automatic workflow operation", 'SAMPLE(resource="node-blue")', ["SAMPLE"]),
                ("With operator sign-off, inspect node-blue.", "human authorization to continue",
                 'SIGN_OFF()\nSAMPLE(resource="node-blue")', ["SIGN_OFF", "SAMPLE"])):
            with self.subTest(sentence=sentence):
                payload = inputs()
                payload["input"]["request"]["userText"] = sentence
                payload["input"]["capabilityCatalog"].append({"capability": "SIGN_OFF", "requiredParams": [],
                    "optionalParams": [], "description": "Authorize the operation", "loweringStrategy": "approval-gate",
                    "bindingOnlyParams": [], "requiredDesignQuestions": []})
                model = Model(['{"SIGN_OFF":"c1"}', json.dumps({"responsibility": responsibility}), program,
                               '{"c1":"satisfied"}'], selected=("SAMPLE",))
                response, _, _ = self.complete(model, payload=payload)
                self.assertEqual(expected, [step["capability"] for step in response["normalizedIntent"]["workflows"][0]["body"]])
                self.assertEqual(sentence, model.calls[2]["messages"][-1]["content"])

    def test_unary_shorthand_uses_a_declared_role_and_rechecks_values_and_duplicates(self):
        payload = inputs()
        cap = payload["input"]["capabilityCatalog"][1]
        cap.update(requiredParams=[], optionalParams=["destination", "recipient", "content"],
                   authoringAliases={"destination": ["recipient"]})
        draft = catalog_draft(StagedDialogue(payload))
        def body(program):
            return draft.read(program)["normalizedIntent"]["workflows"][0]["body"]
        rows = body('v = SAMPLE("node-blue")\nDELIVER("observer", content=v)')
        self.assertEqual({"resource": "node-blue"}, rows[0]["params"])
        self.assertEqual({"destination": "observer", "content": "ref:s1"}, rows[1]["params"])
        for program in ('SAMPLE("node-red")', 'DELIVER("observer", destination="observer")',
                        'DELIVER("observer", "node-blue")'):
            with self.subTest(program=program), self.assertRaises(ValueError):
                body(program)
        cap.pop("authoringAliases")
        with self.assertRaises(ValueError):
            catalog_draft(StagedDialogue(payload)).read('DELIVER("observer")')

    def test_an_existing_compiler_denial_can_request_a_catalog_decision_or_use_supplied_evidence(self):
        payload = inputs()
        payload["input"]["compilerFeedback"] = {"semanticAcceptance": "rejected", "diagnostics": [
            {"code": "SAFETY_SAMPLE_REQUIRES_COMPARTMENT", "severity": "ERROR", "message": "A compartment rule is required."}]}
        cap = payload["input"]["capabilityCatalog"][0]
        cap["requiredDesignQuestions"] = ["Which compartment should the sample use?"]
        cap["optionalParams"] = ["compartment"]
        payload["input"]["request"]["userText"] = "Sample node-blue."
        model = Model(['{"decision":"ask 1"}'], selected=("SAMPLE",))
        response, _, _ = self.complete(model, payload=payload)
        self.assertEqual("Which compartment should the sample use?", response["questions"][0]["question"])
        payload["input"]["request"]["userText"] += " Use sealed-zone as the compartment."
        model = Model(['{"decision":"c2"}', 'SAMPLE("node-blue", compartment="sealed-zone")',
                       '{"s1.compartment":"specified"}', '{"c1":"satisfied","c2":"satisfied"}'], selected=("SAMPLE",))
        response, _, _ = self.complete(model, payload=payload)
        self.assertEqual("sealed-zone", response["normalizedIntent"]["workflows"][0]["body"][0]["params"]["compartment"])

    def test_competing_operands_are_rebound_to_their_own_source_occurrences(self):
        model = Model([*SKETCH_FALLBACK, 'SAMPLE(resource="node-blue")\nDELIVER(destination="node-blue")',
                       '{"s1":"c1","s2":"c2"}', '{"source":"both kinds of data"}', '{"s1":"content"}',
                       '{"s1":{"resource":"node-blue"}}',
                       '{"s2":{"destination":"observer","content":{"from":"s1"}}}',
                       '{"c1":"satisfied","c2":"satisfied"}'])
        response, _, _ = self.complete(model)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"destination": "observer", "content": "ref:s1"}, body[1]["params"])
        self.assertEqual(["s1"], body[1]["requires"])
        self.assertNotIn("node-blue", model.calls[5]["messages"][-1]["content"])

    def test_a_requested_runtime_result_cannot_be_filled_with_a_description_of_that_result(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = "Sample node-blue. Record the returned reading."
        payload["input"]["capabilityCatalog"][1].update(capability="RECORD", requiredParams=["reading"],
                                                      optionalParams=[], description="Record an observation.")
        model = Model([*SKETCH_FALLBACK, 'SAMPLE(resource="node-blue")\nRECORD(reading="node-blue")',
                       '{"s1":"c1","s2":"c2"}', '{"source":"runtime result"}', '{"s1":"reading"}',
                       '{"s1":{"resource":"node-blue"}}', '{"c1":"satisfied","c2":"satisfied"}'],
                      selected=("SAMPLE", "RECORD"))
        response, _, _ = self.complete(model, payload=payload)
        second = response["normalizedIntent"]["workflows"][0]["body"][1]
        self.assertEqual({"reading": "ref:s1"}, second["params"])
        self.assertEqual(["s1"], second["requires"])

    def test_named_target_and_returned_observation_bind_to_different_inputs(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = (
            "Sample site-blue. Inspect site-blue against the value returned from sampling.")
        target = payload["input"]["capabilityCatalog"][1]
        target.update(capability="INSPECT", requiredParams=[], optionalParams=["object", "item", "expected"],
                      authoringAliases={"object": ["item"]})
        model = Model([*SKETCH_FALLBACK, 'v = SAMPLE(resource="site-blue")\nINSPECT(object=v)',
                       '{"s1":"c1","s2":"c2"}', '{"source":"runtime result"}', '{"s1":"expected"}',
                       '{"s1":{"resource":"site-blue"}}',
                       '{"s2":{"bindings":[{"field":"object","value":{"quote":"site-blue"}}]}}',
                       '{"clause":"c2"}',
                       '{"c1":"satisfied","c2":"satisfied"}'], selected=("SAMPLE", "INSPECT"))
        response, _, _ = self.complete(model, payload=payload)
        observed = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"object": "site-blue", "expected": "ref:" + observed[0]["id"]}, observed[1]["params"])

    def test_an_unselected_producer_needs_a_verifiable_literal_in_the_consumers_own_clause(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = "Sample node-blue. Afterwards deliver to courier-42."
        model = Model([*SKETCH_FALLBACK, 'SAMPLE(resource="node-blue")\nDELIVER(destination="node-blue")',
                       '{"s1":"c1","s2":"c2"}', '{"source":"runtime result"}', '{"s1":"unused"}',
                       '{"s1":{"resource":"node-blue"}}', '{"s2":{"destination":"courier-42"}}',
                       '{"c1":"satisfied","c2":"satisfied"}'])
        response, _, _ = self.complete(model, payload=payload)
        second = response["normalizedIntent"]["workflows"][0]["body"][1]
        self.assertEqual({"destination": "courier-42"}, second["params"])
        self.assertEqual(["s1"], second["requires"])

    def test_clause_scoping_keeps_ordinary_order_without_granting_a_value_edge(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = "Sample node-blue. Afterwards deliver to observer."
        model = Model([*SKETCH_FALLBACK, 'SAMPLE(resource="node-blue")\nDELIVER(destination="node-blue")',
                       '{"s1":"c1","s2":"c2"}', '{"source":"supplied operands"}',
                       '{"s1":{"resource":"node-blue"}}', '{"s2":{"destination":"observer"}}',
                       '{"c1":"satisfied","c2":"satisfied"}'])
        response, _, _ = self.complete(model, payload=payload)
        second = response["normalizedIntent"]["workflows"][0]["body"][1]
        self.assertEqual({"destination": "observer"}, second["params"])
        self.assertEqual(["s1"], second["requires"])

    def test_overlapping_operand_forms_are_resolved_without_rewriting_neighboring_work(self):
        model = Model([*SKETCH_FALLBACK, 'v = SAMPLE("node-blue")\nDELIVER(v, destination="observer")',
                       '{"operand":"named operand"}', '{"c1":"satisfied","c2":"satisfied"}'])
        payload = inputs()
        payload["input"]["request"]["userText"] = "Sample node-blue. Afterwards deliver to observer."
        response, _, _ = self.complete(model, payload=payload)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "node-blue"}, body[0]["params"])
        self.assertEqual({"destination": "observer"}, body[1]["params"])
        self.assertEqual(["s1"], body[1]["requires"])

    def test_review_checks_actual_nested_controls_against_source_selection(self):
        plan = catalog_draft(StagedDialogue(inputs())).read(
            'try:\n    with retry(attempts=2, delay=1):\n        SAMPLE("node-blue")\n'
            'except Failure:\n    DELIVER("observer")\n    raise')["normalizedIntent"]
        scope = {"controls": ["bounded retry", "failure-only work"]}
        ControlSelection.check(plan, scope)
        for expected in ([], ["bounded retry"], [*scope["controls"], "on-demand workflow start"]):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                ControlSelection.check(plan, {"controls": expected})

    def test_completion_conditions_and_unavailable_business_predicates_remain_distinct(self):
        dialogue = StagedDialogue(inputs())
        selection = RequestedOperations(dialogue)
        selection.read({"operations": ["SAMPLE", "DELIVER"]})
        clauses = {"c1": "Collect the sample.", "c2": "Deliver only after collection succeeds."}
        key = "returned boolean branch"
        packet = {**SCOPE, key: "c2"}
        for meaning, expected in (("previous operation succeeded", []),
                                  ("value returned by an operation", [key]), ("unclear", [key])):
            def decide(messages, *_):
                self.assertEqual(clauses["c2"], messages[-1]["content"])
                return {"condition": meaning}
            self.assertEqual(expected, ControlSelection.resolve_controls(packet, clauses, dialogue, selection, decide)["controls"])
        dialogue.predicates["native.measure"] = ["valid"]
        selection.bindings = {"native.measure"}
        # A Boolean output's availability does not turn success sequencing into a data condition.
        for meaning, expected in (("previous operation succeeded", []), ("value returned by an operation", [key])):
            self.assertEqual(expected, ControlSelection.resolve_controls(packet, clauses, dialogue, selection,
                             lambda *_: {"condition": meaning})["controls"])

    def test_approval_alone_does_not_require_manually_launching_the_entire_workflow(self):
        dialogue = StagedDialogue(inputs())
        selected = RequestedOperations(dialogue)
        packet = dict.fromkeys([*ControlSelection.controls, ControlSelection.iteration], "absent")
        control = "on-demand workflow start"
        packet[control] = "c1"
        for clause, evidence, expected in (
                ("Seek approval before changing the account.", None, []),
                ("Start this workflow manually and seek approval.", "Start this workflow manually", [control])):
            with self.subTest(evidence=evidence):
                result = ControlSelection.resolve_controls(packet, {"c1": clause}, dialogue, selected,
                                                           lambda *_: {"launchMechanism": evidence}, ["c1"])
                self.assertEqual(expected, result["controls"])
        with self.assertRaisesRegex(ValueError, "must occur"):
            ControlSelection.resolve_controls(packet, {"c1": "Ask for approval."}, dialogue, selected,
                                              lambda *_: {"launchMechanism": "press Start"}, ["c1"])

    def test_default_stop_is_distinct_from_requested_failure_work(self):
        dialogue = StagedDialogue(inputs())
        selected = RequestedOperations(dialogue)
        packet = dict.fromkeys([*ControlSelection.controls, ControlSelection.iteration], "absent")
        control = "failure-only work"
        packet[control] = "c1"
        for clause, phrase, expected in (
                ("Stop on collection failure.", None, []),
                ("On error, send a notice and propagate the failure.", "send a notice", [control]),
                ("Recover and continue with the next item.", "Recover and continue", [control])):
            result = ControlSelection.resolve_controls(packet, {"c1": clause}, dialogue, selected,
                                                       lambda *_: {"handler": phrase})
            self.assertEqual(expected, result["controls"])

    def test_control_selection_requires_a_source_clause_for_each_active_control(self):
        clauses = {"c1": "Stop on failure.", "c2": "On error report to observer."}
        packet = {**SCOPE, "failure-only work": "c2"}
        self.assertEqual({"controls": ["failure-only work"]}, ControlSelection.from_evidence(packet, clauses))
        with self.assertRaises(ValueError):
            ControlSelection.from_evidence({**packet, "bounded retry": "c9"}, clauses)

    def test_optional_details_do_not_force_an_unnecessary_clarification(self):
        model = Model(['question("What optional display text should be included?")',
            '{"decision":"plan with supplied data"}', "Deliver to observer.", json.dumps(SCOPE),
            'DELIVER(destination="observer")', '{"c1":"satisfied"}'], selected=("DELIVER",))
        payload = inputs()
        payload["input"]["request"]["userText"] = "Deliver to observer."
        response, _, _ = self.complete(model, payload=payload)
        self.assertEqual({"destination": "observer"}, response["normalizedIntent"]["workflows"][0]["body"][0]["params"])
        model = Model(['question("Which instrument should be sampled?")', '{"decision":"essential information missing"}'],
                      selected=("SAMPLE",))
        payload["input"]["request"]["userText"] = "Sample an instrument."
        response, _, _ = self.complete(model, payload=payload)
        self.assertEqual("clarify", response["kind"])
        self.assertIn("Which instrument", response["questions"][0]["question"])

    def test_only_a_unique_binding_with_a_supplied_public_endpoint_is_selected(self):
        payload = inputs()
        data = payload["input"]
        data["request"]["userText"] = "Read https://instruments.example.test/day and observe node-blue."
        data["capabilityCatalog"][0]["optionalParams"] = ["endpoint"]
        binding = {"uses": "meter.sample", "capabilities": ["SAMPLE"], "inputs": {"resource": "text", "endpoint": "text"},
                   "requiredInputs": ["resource"], "outputs": {"reading": "text"}, "requiredOutputs": [],
                   "requiredSystemConfig": {"meter": []}, "publicSystemInputs": {"meter": {"endpoint": "text"}},
                   "literalKinds": {"text": ["text"]}, "sensitiveInputs": [], "additionalParams": False,
                   "continuity": {"requires": [], "provides": []}}
        data["moduleBindings"] = [binding]
        def operation(program):
            draft = catalog_draft(StagedDialogue(payload))
            return draft.read(program)["normalizedIntent"]["workflows"][0]["body"][0]
        anchored = 'SAMPLE(resource="node-blue", endpoint="https://instruments.example.test/day")'
        self.assertEqual("meter.sample", operation(anchored)["uses"])
        restricted = catalog_draft(StagedDialogue(payload))
        restricted.choices = {"SAMPLE": restricted.choices["SAMPLE"]}
        self.assertEqual("meter.sample", restricted.read(anchored)["normalizedIntent"]["workflows"][0]["body"][0]["uses"])
        self.assertNotIn("uses", operation('SAMPLE(resource="node-blue")'))
        binding["publicSystemInputs"]["meter"]["site"] = "text"
        public = operation('SAMPLE(resource="node-blue", site="https://instruments.example.test/day")')
        self.assertEqual("meter.sample", public["uses"])
        self.assertNotIn("site", public["params"])
        with self.assertRaisesRegex(ValueError, "Conflicting public configuration"):
            operation('SAMPLE(resource="node-blue", site="node-blue", system=using(site="https://instruments.example.test/day"))')
        data["moduleBindings"].append({**binding, "uses": "second.sample"})
        self.assertNotIn("uses", operation(anchored))

    def test_installed_signatures_are_selected_from_custom_catalog(self):
        draft = catalog_draft(StagedDialogue(inputs()))
        self.assertEqual({"SAMPLE", "DELIVER"}, set(draft.choices))
        self.assertIn("DELIVER(destination, content?)", instructions(draft))
        self.assertEqual({}, interpreted_roles(draft, "DELIVER(content): publish.\nMADE_UP(secret): unknown."))
        roles = interpreted_roles(draft, "1. DELIVER(content): publish.")
        self.assertEqual({"DELIVER": {"content"}}, roles)
        self.assertIn("DELIVER(destination, content?)", instructions(draft, roles))
        self.assertEqual({"DELIVER": {"destination", "content"}}, interpreted_roles(draft, "DELIVER(observer): send it."))
        self.assertNotIn("SAMPLE(resource)", instructions(draft, roles))
        self.assertEqual({"SAMPLE", "DELIVER"}, set(draft.choices))
