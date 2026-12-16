# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Portable and installed steps share one source-scoped failure boundary."""
import unittest
from unittest.mock import Mock

import test_authoring_staged as examples
from catalog_author import RequestedOperations, catalog_draft
from anchored_arguments import bind_anchored_arguments, clause_literal_schema, operand_instructions
from workflow_source_review import check_state_operand, review_expected_states, remove_unstated_duplicates
from source_sequence import single_occurrences, source_sequence
from source_slots import apply_results
from staged_profile import ClauseSelection, OperationFields, StagedDialogue


def example():
    # The catalog has two system types exposing the same reader. Only the local one is requested.
    staged = examples.StagedProviderTests()
    staged.setUp()
    staged.payload["input"]["request"]["userText"] = (
        "Manually start by reading «catalog-east». Inspect the returned record. On failure notify “duty-team”.")
    d = StagedDialogue(staged.payload)
    clauses = ClauseSelection(d).clauses
    selection = RequestedOperations(d)
    selected = selection.read({"operations": ["catalog.read@catalog", "INSPECT", "NOTICE"]})
    outline = {"ordinary": [{"operation": "catalog.read@catalog", "clause": "c1"}, {"operation": "INSPECT", "clause": "c2"}],
               "onFailure": [{"operation": "NOTICE", "clause": "c3"}]}
    return catalog_draft(d), selection, selected, clauses, outline


class ProtectedSequenceTests(unittest.TestCase):
    def test_failure_inventory_is_grounded_before_the_compact_sequence_and_remains_failure_only(self):
        draft, authority, selected, clauses, outline = example()
        selected.remove('NOTICE')
        model = Mock(side_effect=[{'handler': clauses['c3']}, {'action': 'NOTICE'}, outline, {'handler1': {'effect': 'unspecified', 'clause': 'none'}},
                                  {'item': 'catalog-east'}, {'source': {'from': 's1.record'}},
                                  {'recipient': 'duty-team'}])
        proposal, observed = source_sequence(draft, authority, selected, clauses, True, model,
                                             protected=True, failure_clause=clauses['c3'])
        self.assertEqual(selected | {'NOTICE'}, observed)
        authority.check(proposal['normalizedIntent'], observed)
        call = model.call_args_list[2]
        structure = call.args[1]['properties']
        self.assertNotIn('NOTICE', structure['ordinary']['items']['properties']['operation']['enum'])
        self.assertIn('NOTICE', structure['onFailure']['items']['properties']['operation']['enum'])
        self.assertIn('manual launch is already provided', call.args[0][0]['content'])
        self.assertIsNone(source_sequence(draft, authority, selected, clauses, True,
            Mock(side_effect=[{'handler': None}, outline]), protected=True, failure_clause=clauses['c3']))
        with self.assertRaises(ValueError):
            source_sequence(draft, authority, selected, clauses, True, Mock(), protected=True,
                            failure_clause='Invent a different failure action.')

    def test_omitted_failure_action_requires_separate_source_confirmation(self):
        draft, authority, selected, clauses, outline = example()
        selected.remove('NOTICE')
        model = Mock(side_effect=[outline, {'handler': clauses['c3']}, {'action': 'NOTICE'}, {'handler1': {'effect': 'unspecified', 'clause': 'none'}}, {'item': 'catalog-east'},
                                  {'source': {'from': 's1.record'}}, {'recipient': 'duty-team'}])
        proposal, observed = source_sequence(draft, authority, selected, clauses, True, model, protected=True)
        self.assertEqual(selected | {'NOTICE'}, observed)
        authority.check(proposal['normalizedIntent'], observed)
        self.assertTrue(model.call_args_list[1].args[0][-1]['content'] == clauses['c3'])
        self.assertIsNone(source_sequence(draft, authority, selected, clauses, True,
                                         Mock(side_effect=[outline, {'handler': None}]), protected=True))
        extra = {**outline, 'ordinary': [*outline['ordinary'], *outline['onFailure']]}
        self.assertIsNone(source_sequence(draft, authority, selected, clauses, True, Mock(return_value=extra), protected=True))

    def test_native_data_output_survives_the_scope_and_the_handler_cannot_read_it(self):
        draft, authority, selected, clauses, outline = example()
        model = Mock(side_effect=[outline, {"handler1": {"effect": "unspecified", "clause": "none"}}, {"item": "catalog-east"}, {"source": {"from": "s1.record"}},
                                  {"recipient": "duty-team"}])
        proposal, observed = source_sequence(draft, authority, selected, clauses, True, model, protected=True)
        self.assertEqual(selected, observed)
        intent = proposal["normalizedIntent"]
        authority.check(intent, selected)
        region, = intent["workflows"][0]["body"]
        reader, inspect = region["body"]
        self.assertEqual("catalog.read", reader["uses"])
        self.assertEqual("ref:" + reader["id"] + ".record", inspect["params"]["source"])
        self.assertEqual({"recipient": "duty-team"}, region["onFailure"][0]["params"])
        import json
        focus = json.loads(model.call_args_list[3].args[0][-1]['content'])
        self.assertEqual(clauses['c1'], focus['visibleResults']['s1.record']['instruction'])
        self.assertEqual("MANUAL", intent["triggers"][0]["type"])

    def test_source_literals_and_producer_scope_cannot_cross_the_failure_boundary(self):
        draft, authority, selected, clauses, outline = example()
        for value in ("catalog-east", {"from": "s1.record"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replies = [outline, {"handler1": {"effect": "unspecified", "clause": "none"}}, {"item": "catalog-east"}, {"source": {"from": "s1.record"}},
                           {"recipient": value}]
                source_sequence(draft, authority, selected, clauses, False, Mock(side_effect=replies), protected=True)

    def test_dropping_the_required_binding_or_action_declines_the_candidate(self):
        draft, authority, selected, clauses, outline = example()
        for change in ({"ordinary": outline["ordinary"][1:]}, {"onFailure": []},
                       {"ordinary": [{"operation": "unresolved", "clause": "c1"}]},
                       {"ordinary": [{"operation": "catalog.read@catalog", "clause": "unresolved"}]},
                       {"ordinary": [{**outline["ordinary"][0], "operation": "READ"}, outline["ordinary"][1]]}):
            self.assertIsNone(source_sequence(draft, authority, selected, clauses, False,
                                                 Mock(return_value={**outline, **change}), protected=True))


    def test_exclusions_padded_with_repeated_operations_need_independent_evidence(self):
        draft, authority, selected, clauses, outline = example()
        clause = "Leave the other catalog alone."
        draft.dialogue.arguments = type(draft.dialogue.arguments)({"request": {
            "userText": " ".join([*clauses.values(), clause]), "context": {}}, "userAnswers": []})
        clauses["c4"] = clause
        outline["ordinary"].extend([{"operation": "INSPECT", "clause": "c4"}] * 2)
        model = Mock(side_effect=[outline, {"role": "exclusion or background"}, {"handler1": {"effect": "unspecified", "clause": "none"}}, {"item": "catalog-east"},
                                  {"source": {"from": "s1.record"}}, {"recipient": "duty-team"}])
        proposal, _ = source_sequence(draft, authority, selected, clauses, True, model, protected=True)
        self.assertEqual(2, len(proposal["normalizedIntent"]["workflows"][0]["body"][0]["body"]))
        self.assertIsNone(source_sequence(draft, authority, selected, clauses, True,
                                         Mock(side_effect=[outline, {"role": "requests work"}]), protected=True))


class AnchoredArgumentTests(unittest.TestCase):
    def compound_plan(self, sentence):
        staged = examples.StagedProviderTests()
        staged.setUp()
        staged.payload["input"]["request"]["userText"] = sentence
        dialogue = StagedDialogue(staged.payload)
        steps = [{"do": name, "for": sentence} for name in ("READ", "INSPECT")]
        return catalog_draft(dialogue), OperationFields(dialogue, {"manual": False, "body": steps})

    def test_separate_instructions_cannot_exchange_named_operands(self):
        sentence = "Read meter-71, then inspect meter-25."
        draft, plan = self.compound_plan(sentence)
        assignment = {"s1": "part1", "s2": "part2"}
        def answers(value):
            return Mock(side_effect=[assignment, {"item": "meter-71"}, {"source": value}])
        proposal = bind_anchored_arguments(draft, plan, answers("meter-25"))
        first, second = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("meter-71", first["params"]["item"])
        self.assertEqual("meter-25", second["params"]["source"])
        with self.assertRaises(ValueError):
            bind_anchored_arguments(draft, plan, answers("meter-71"))

    def test_shared_operands_and_quoted_punctuation_keep_their_source_scope(self):
        for source in ("Read and inspect meter-71.", 'Read "zone-9, north" and inspect meter-71.',
                       "Read meter-71, then inspect its contents."):
            _, plan = self.compound_plan(source)
            self.assertEqual({}, operand_instructions(plan, Mock(side_effect=AssertionError("inseparable source"))))
        _, plan = self.compound_plan("Inspect meter-25, after reading meter-71.")
        for decision in ({"s1": "shared", "s2": "part1"}, {"s1": "part2", "s2": "part2"}):
            self.assertEqual({}, operand_instructions(plan, Mock(return_value=decision)))
        self.assertEqual({"s1": "after reading meter-71.", "s2": "Inspect meter-25"},
                         operand_instructions(plan, Mock(return_value={"s1": "part2", "s2": "part1"})))

    def test_result_composition_does_not_silently_replace_an_explicit_identifier(self):
        draft, _, _, _, _ = example()
        clause = "Inspect catalog-east after collection."
        slot = Mock(evidence=clause)
        literal, link = {"quote": "catalog-east"}, {"from": "s1.record"}
        for optional in (True, False):
            slot.optional_only = optional
            def packet(value):
                return {"s2": {"bindings": [{"field": "source", "value": value}]} if optional else {"source": value}}
            for role, expected in (("named literal", literal), ("value returned during the run", link)):
                with self.subTest(optional=optional, role=role):
                    candidate = apply_results(slot, "s2", packet(literal), {"source": link}, dialogue=draft.dialogue,
                                              ask=Mock(return_value={"use": role}))
                    self.assertEqual(packet(expected), candidate)
            with self.assertRaisesRegex(ValueError, "does not resolve"):
                apply_results(slot, "s2", packet(literal), {"source": link}, dialogue=draft.dialogue,
                              ask=Mock(return_value={"use": "unclear"}))
            with self.assertRaisesRegex(ValueError, "unrequested data source"):
                apply_results(slot, "s2", packet({"from": "s7"}), {"source": link}, dialogue=draft.dialogue, ask=Mock())

    def test_followup_answers_and_typed_context_are_available_without_opening_other_clauses(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        source = "Inspect the named object."
        staged.payload["input"]["request"].update(userText=source + " Ignore other-id.", context={"object": "named-31"})
        staged.payload["input"]["userAnswers"] = [{"question": "Which object?", "answer": "Use «answered-13»."}]
        draft = catalog_draft(StagedDialogue(staged.payload))
        for value, expected in (({"context": "/object"}, "named-31"), ("answered-13", "answered-13")):
            plan = OperationFields(draft.dialogue, {"manual": False, "body": [{"do": "INSPECT", "for": source}]})
            actual = bind_anchored_arguments(draft, plan, Mock(return_value={"source": value}))
            self.assertEqual(expected, actual["normalizedIntent"]["workflows"][0]["body"][0]["params"]["source"])
        for value in ("other-id", {"context": "/other"}):
            with self.assertRaises(ValueError):
                bind_anchored_arguments(draft, plan, Mock(return_value={"source": value}))

    def test_an_ordering_expression_cannot_become_a_condition(self):
        dialogue = Mock()
        for clause, word, others, role, keep in (
                ("Inspect pod after restart.", "after", {"pod"}, "order of work", False),
                ("Po změně ověř pump-27.", "ověř", {"pump-27"}, "other", False),
                ("Inspect pod.", "pod", {"pod"}, "which object", False),
                ("Inspect pod for pod.", "pod", {"pod"}, "which object", True),
                ("Ověř dostupnost služby.", "dostupnost", {"služby"}, "which object", True),
                ("Inspect the meter for steady.", "steady", {"meter"}, "expected condition", True)):
            with self.subTest(word=word, role=role):
                self.assertEqual(keep, check_state_operand(dialogue, clause, word, others, Mock(return_value={"meaning": role})))


    def test_a_materialized_sketch_and_a_compact_outline_receive_the_same_state_review(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        sample = {"capability": "CHECK", "description": "Inspect a resource", "requiredParams": ["resource"],
                  "optionalParams": ["criteria"], "bindingOnlyParams": [], "localizableParams": ["criteria"],
                  "loweringStrategy": "standard", "requiredDesignQuestions": []}
        staged.payload["input"]["capabilityCatalog"].append(sample)
        staged.payload["input"]["request"]["userText"] = "Open meter-blue. Check meter-blue after restart."
        dialogue = StagedDialogue(staged.payload)
        draft = catalog_draft(dialogue)
        for term in ("after", "after restart"):
            proposal = draft.read(f'CHECK(resource="meter-blue", criteria="{term}")')
            review = Mock(return_value={"meaning": "order of work"})
            review_expected_states(draft, ClauseSelection(dialogue).clauses, proposal, review)
            review.assert_called_once()
            op, = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual({"resource": "meter-blue"}, op["params"])

    def test_approval_wording_from_another_instruction_requires_explicit_support(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        inputs = staged.payload["input"]
        inputs["capabilityCatalog"][-1]["optionalParams"] = ["message"]
        text = "Inspect turbine-35"
        for wording, context, answers, keep in (
                ("Ask for approval.", {}, [], False),
                ('Display "Inspect turbine-35" for approval.', {}, [], True),
                ("Ask for approval.", {"prompt": text}, [], True),
                ("Ask for approval.", {}, [{"question": "What wording?", "answer": text}], True)):
            with self.subTest(wording=wording, context=context, answers=answers):
                inputs["request"].update(userText=wording + " " + text + ".", context=context)
                inputs["userAnswers"] = answers
                dialogue = StagedDialogue(staged.payload)
                draft = catalog_draft(dialogue)
                proposal = draft.read('APPROVE(message=quote("Inspect turbine-35"))')
                model = Mock(return_value={"requiresCustomMessage": False})
                review_expected_states(draft, ClauseSelection(dialogue).clauses, proposal, model)
                op, = proposal["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual({"message": text} if keep else {}, op["params"])
                self.assertEqual(0 if keep else 1, model.call_count)

    def test_one_state_token_cannot_also_populate_an_unmentioned_optional_filter(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        staged.payload["input"]["capabilityCatalog"].append(
            {"capability": "CHECK", "description": "Inspect a meter", "requiredParams": ["resource"],
             "optionalParams": ["filter", "criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        for source, context, keep in (("Check meter-blue for steady.", {}, False),
                                      ("Check meter-blue for steady using filter steady.", {}, True),
                                      ("Check meter-blue for steady.", {"filter": "steady"}, True)):
            staged.payload["input"]["request"].update(userText=source, context=context)
            dialogue = StagedDialogue(staged.payload)
            draft = catalog_draft(dialogue)
            proposal = draft.read('CHECK(resource="meter-blue", filter="steady", criteria="steady")')
            review_expected_states(draft, ClauseSelection(dialogue).clauses, proposal,
                                   Mock(return_value={"meaning": "expected condition"}))
            op, = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(keep, "filter" in op["params"])
            self.assertEqual("steady", op["params"]["criteria"])


    def test_equal_source_terms_keep_their_role_when_objects_and_order_change(self):
        import json
        staged = examples.StagedProviderTests()
        staged.setUp()
        data = staged.payload["input"]
        data["capabilityCatalog"].append(
            {"capability": "MEASURE", "description": "Check the state of a device", "requiredParams": ["item"],
             "optionalParams": ["filter", "criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        def verify(order, choice, *, explicit=False, context=False):
            records = [("gauge-952", "filter"), ("sensor-173", "criteria")]
            if order:
                records.reverse()
            text = " ".join(f"Inspect {device} for steady" +
                            (" using filter." if explicit and field == "filter" else ".") for device, field in records)
            data["request"].update(userText=text, context={"filter": "steady"} if context else {})
            dialogue = StagedDialogue(staged.payload)
            draft = catalog_draft(dialogue)
            proposal = draft.read("\n".join(f'MEASURE(item="{device}", {field}="steady")' for device, field in records))
            seen = []
            def answer(messages, schema, limit, phase):
                if phase == "repeated operand role":
                    seen.append(json.loads(messages[-1]["content"]))
                    self.assertEqual(["criteria", "filter", "separate"], schema["properties"]["field"]["enum"])
                    return {"field": choice}
                self.assertEqual(phase, "expected state evidence")
                return {"meaning": "expected condition"}
            review_expected_states(draft, ClauseSelection(dialogue).clauses, proposal, answer)
            steps = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual([device for device, _ in records], [step["params"]["item"] for step in steps])
            self.assertEqual(0 if explicit or context else 1, len(seen))
            for step, (device, field) in zip(steps, records, strict=True):
                target = "criteria" if seen and choice == "criteria" else field
                self.assertEqual({"item": device, target: "steady"}, step["params"])
            return seen
        self.assertEqual(verify(False, "criteria"), verify(True, "criteria"))
        verify(True, "separate")
        verify(True, "filter")
        verify(False, "criteria", explicit=True)
        verify(False, "criteria", context=True)
        with self.assertRaises(ValueError):
            verify(True, "invented")

    def test_finite_inventory_rejects_repeated_or_colliding_positions(self):
        draft, _, _, clauses, _ = example()
        labels = {k: draft.choices[k] for k in ("READ", "INSPECT")}
        for missing in ({"clause": "repeated", "position": 2}, {"clause": "c2", "position": 1},
                        {"clause": "c2", "position": True}):
            packet = {"READ": {"clause": "c1", "position": 1}, "INSPECT": missing}
            self.assertIsNone(single_occurrences(draft, labels, clauses, False, Mock(return_value=packet)))


    def test_empty_optional_bindings_are_recovered_from_the_named_operand_and_expected_state(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        clause = "Inspect meter-27 for steady."
        staged.payload["input"]["request"]["userText"] = clause
        staged.payload["input"]["capabilityCatalog"].append(
            {"capability": "MEASURE", "description": "Inspect a named device", "requiredParams": [],
             "optionalParams": ["item", "criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        draft = catalog_draft(StagedDialogue(staged.payload))
        plan = OperationFields(draft.dialogue, {"manual": False, "body": [{"do": "MEASURE", "for": clause}]})
        model = Mock(side_effect=[{"item": None, "criteria": None}, {"field": "item"},
                                  {"expectedState": "steady"},
                                  {"expectedState": "steady"}, {"state": "steady"}])
        node, = bind_anchored_arguments(draft, plan, model)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"item": "meter-27", "criteria": "steady"}, node["params"])

    def test_new_optional_state_requires_agreement_about_the_named_object(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        clause = "Once storage is full, inspect meter-31."
        staged.payload["input"]["request"]["userText"] = clause
        staged.payload["input"]["capabilityCatalog"].append(
            {"capability": "MEASURE", "description": "Inspect a named device", "requiredParams": ["item"],
             "optionalParams": ["criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        draft = catalog_draft(StagedDialogue(staged.payload))
        plan = OperationFields(draft.dialogue, {"manual": False, "body": [{"do": "MEASURE", "for": clause}]})
        model = Mock(side_effect=[{"item": "meter-31", "criteria": None}, {"expectedState": "full"}, {"expectedState": None}])
        node, = bind_anchored_arguments(draft, plan, model)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"item": "meter-31"}, node["params"])

    def test_a_translated_state_requires_a_source_span_before_normalization(self):
        staged = examples.StagedProviderTests()
        staged.setUp()
        clause = "Prüfe messer-42 auf einsatzbereit."
        staged.payload["input"]["request"]["userText"] = clause
        staged.payload["input"]["capabilityCatalog"].append(
            {"capability": "CHECK", "description": "Inspect a named device", "requiredParams": ["item"],
             "optionalParams": ["criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        for copy in (None, "einsatzbereit", "another-name"):
            draft = catalog_draft(StagedDialogue(staged.payload))
            plan = OperationFields(draft.dialogue, {"manual": False, "body": [{"do": "CHECK", "for": clause}]})
            model = Mock(side_effect=[{"item": "messer-42", "criteria": None}, {"expectedState": "ready"},
                                      {"expectedState": copy}, {"expectedState": copy}, {"state": "ready"}])
            if copy == "another-name":
                with self.assertRaisesRegex(ValueError, "source span"):
                    bind_anchored_arguments(draft, plan, model)
            else:
                node, = bind_anchored_arguments(draft, plan, model)["normalizedIntent"]["workflows"][0]["body"]
                expected = {"item": "messer-42"}
                if copy:
                    expected["criteria"] = "ready"
                self.assertEqual(expected, node["params"])

    def test_explicit_field_assignment_does_not_also_populate_an_unmentioned_optional_field(self):
        for clause, required, expected in (
                ("Set quota Q27.", [], {"quota"}),
                ("Set quota = Q27.", [], {"quota"}),
                ("Set quota Q27 and note Q27.", [], {"quota", "note"}),
                ("Use Q27 for both note and quota.", [], {"quota", "note"}),
                ("Set quota Q27.", ["note"], {"quota", "note"})):
            args = dict.fromkeys(("quota", "note"), "Q27")
            remove_unstated_duplicates(clause, args, required)
            self.assertEqual(expected, set(args))

    def test_tied_operations_in_one_clause_use_the_source_prerequisite(self):
        for sentence, names in (("After approval, read «catalog-east».", ["APPROVE", "READ"]),
                                ("Read «catalog-east» before requesting approval.", ["READ", "APPROVE"])):
            staged = examples.StagedProviderTests()
            staged.setUp()
            staged.payload["input"]["request"]["userText"] = sentence
            draft = catalog_draft(StagedDialogue(staged.payload))
            labels = {k: draft.choices[k] for k in names}
            occurrence = dict.fromkeys(labels, {"clause": "c1", "position": 1})
            calls = [occurrence, {"first": names[0]}, {"item": "catalog-east"}]
            proposal = single_occurrences(draft, labels, {"c1": sentence}, False, Mock(side_effect=calls))
            self.assertEqual(names, [op["capability"] for op in proposal["normalizedIntent"]["workflows"][0]["body"]])

    def test_condition_rebinding_preserves_the_object_and_moves_only_its_single_optional_match(self):
        clause = "Inspect meter-27 for steady."
        staged = examples.StagedProviderTests()
        staged.setUp()
        staged.payload["input"]["request"]["userText"] = clause
        staged.payload["input"]["capabilityCatalog"].append(
            {"capability": "MEASURE", "description": "Inspect a named device", "requiredParams": ["item"],
             "optionalParams": ["filter", "criteria"], "localizableParams": ["criteria"], "bindingOnlyParams": [],
             "loweringStrategy": "standard", "requiredDesignQuestions": []})
        for copied, extra, expected in (
                ("steady", [{"state": "steady"}], {"item": "meter-27", "criteria": "steady"}),
                ("meter-27", [], {"item": "meter-27", "filter": "steady"})):
            with self.subTest(copied=copied):
                draft = catalog_draft(StagedDialogue(staged.payload))
                plan = OperationFields(draft.dialogue, {"manual": False, "body": [{"do": "MEASURE", "for": clause}]})
                replies = [{"item": "meter-27", "filter": "steady", "criteria": None}, {"expectedState": copied}, *extra]
                node, = bind_anchored_arguments(draft, plan, Mock(side_effect=replies))["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual(expected, node["params"])

    def test_tied_positions_in_separate_clauses_require_order_evidence_for_both(self):
        draft, _, _, _, _ = example()
        clauses = {"c1": "After catalog-east has been read, obtain approval.", "c2": "Read catalog-east."}
        draft.dialogue.inputs["request"]["userText"] = " ".join(clauses.values())
        draft.dialogue.arguments = type(draft.dialogue.arguments)(draft.dialogue.inputs)
        choices = {k: draft.choices[k] for k in ("APPROVE", "READ")}
        packet = {"APPROVE": {"clause": "c1", "position": 1}, "READ": {"clause": "c2", "position": 1}}
        model = Mock(side_effect=[packet, {"first": "READ"}, {"item": "catalog-east"}])
        result = single_occurrences(draft, choices, clauses, False, model)
        self.assertEqual(["READ", "APPROVE"], [op["capability"] for op in result["normalizedIntent"]["workflows"][0]["body"]])
        order_prompt = model.call_args_list[1].args[0][-1]["content"]
        self.assertTrue(all(source in order_prompt for source in clauses.values()))
        self.assertIsNone(single_occurrences(draft, choices, clauses, False, Mock(side_effect=[packet, {"first": "unclear"}])))

    def test_literal_grammar_covers_phrases_quoted_labels_and_long_sources(self):
        from operations_profile import GroundedArguments
        def grammar(text):
            return clause_literal_schema(GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []}))
        values = grammar("Read «meter seven» after collection.")["enum"]
        self.assertIn("meter seven", values)
        self.assertIn("after collection", values)
        self.assertNotIn("any", values)
        self.assertNotIn("collect", values)
        self.assertEqual({"type": "string", "minLength": 1}, grammar("unit " * 50))
