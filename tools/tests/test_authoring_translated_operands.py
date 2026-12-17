# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Repeat a source phrase with distinct owners, translations and competing roles."""
import json
from unittest import TestCase

from test_catalog_author import inputs
from catalog_author import catalog_draft
from source_operands import review_source_operands
from staged_profile import ClauseSelection, StagedDialogue
from workflow_source_review import review_expected_states, review_literal_assignments


class TranslatedOperandTests(TestCase):
    def review(self, rows, *, role="criteria", context=None, reject=None, field="criteria"):
        data = inputs()
        data["input"]["request"].update(userText=" ".join(text for _, text, _ in rows), context=context or {})
        data["input"]["capabilityCatalog"][0].update(optionalParams=[field, "filter"], localizableParams=[field])
        draft = catalog_draft(StagedDialogue(data))
        proposal = draft.read("\n".join(f'SAMPLE(resource="{label}", {argument})' for label, _, argument in rows))
        clauses = ClauseSelection(draft.dialogue).clauses
        intent = proposal["normalizedIntent"]
        terms = dict(draft.terms)
        roles, questions = [], []

        def ask(messages, schema, limit, phase):
            goal = messages[-1]["content"]
            if phase == "repeated operand role":
                roles.append(json.loads(goal))
                self.assertEqual(sorted((field, "filter")) + ["separate"], schema["properties"]["field"]["enum"])
                return {"field": role}
            self.assertEqual("expected state evidence", phase)
            questions.append(goal)
            return {"meaning": "order of work" if reject and reject in goal else "expected condition"}

        review_source_operands(draft.dialogue, intent, clauses, ask)
        review_literal_assignments(draft.dialogue, intent)
        review_expected_states(draft, clauses, proposal, ask)
        self.assertEqual(terms, draft.terms)
        return [op["params"] for op in intent["workflows"][0]["body"]], roles, questions

    def test_each_translated_occurrence_keeps_its_own_state_and_is_independently_reviewed(self):
        for term, meaning in (("bereit", "ready"), ("v dobrém stavu", "in good condition")):
            rows = [(device, f"Test {device} {term}.", f'criteria=term("{term}", "{meaning}")')
                    for device in ("kühl-7", "prüf-3", "turm-8", "čidlo-5")]
            for order in (rows, rows[::-1]):
                with self.subTest(term=term, first=order[0]):
                    params, roles, questions = self.review(order, reject="prüf-3")
                    self.assertEqual([], roles)
                    self.assertEqual(len(order), len(questions))
                    for (label, source, _), args, question in zip(order, params, questions, strict=True):
                        self.assertIn(f"Sentence: {source}\nWord: {term}\n", question)
                        expected = {} if label == "prüf-3" else {"criteria": meaning}
                        self.assertEqual({"resource": label, **expected}, args)

    def test_a_translated_state_and_an_explicitly_named_object_can_have_the_same_value(self):
        rows = [(device, f"Prüfe resource {device} auf bereit.", 'criteria=term("bereit", "ready")')
                for device in ("turm-5", "ready")]
        for order in (rows, rows[::-1]):
            params, roles, questions = self.review(order)
            self.assertEqual([{"resource": name, "criteria": "ready"} for name, _, _ in order], params)
            self.assertEqual([], roles)
            self.assertEqual(2, len(questions))
            self.assertTrue(all("Word: bereit\n" in question for question in questions))

    def test_different_spellings_with_one_meaning_are_not_interchanged(self):
        rows = [(device, f"Test {device} {word}.", f'criteria=term("{word}", "ready")')
                for device, word in (("pump-7", "bereit"), ("valve-6", "připraven"), ("tank-9", "listo"))]
        params, _, questions = self.review(rows)
        self.assertEqual([{"resource": name, "criteria": "ready"} for name, _, _ in rows], params)
        self.assertEqual(["bereit", "připraven", "listo"], [q.splitlines()[1].split(": ")[1] for q in questions])

    def test_the_recipient_is_not_a_duplicate_of_the_translated_state(self):
        data = inputs()
        data["input"]["request"]["userText"] = "Melde ready falls bereit."
        data["input"]["capabilityCatalog"][0].update(category="communication", requiredParams=[],
                                                     optionalParams=["to", "criteria"], localizableParams=["criteria"])
        draft = catalog_draft(StagedDialogue(data))
        proposal = draft.read('SAMPLE(to="ready", criteria=term("bereit", "ready"))')
        questions = []

        def ask(messages, schema, limit, phase):
            questions.append(phase)
            return {"meaning": "expected condition"}

        clauses = ClauseSelection(draft.dialogue).clauses
        intent = proposal["normalizedIntent"]
        review_source_operands(draft.dialogue, intent, clauses, ask)
        review_literal_assignments(draft.dialogue, intent)
        review_expected_states(draft, clauses, proposal, ask)
        op, = intent["workflows"][0]["body"]
        self.assertEqual({"to": "ready", "criteria": "ready"}, op["params"])
        self.assertEqual(["expected state evidence"], questions)

    def test_competing_assignments_are_reviewed_in_the_original_language(self):
        for term in ("bereit", "v dobrém stavu"):
            rows = [("flow-53", f"Test flow-53 {term}.", f'criteria=term("{term}", "ready")'),
                    ("lock-25", f"Test lock-25 {term}.", f'filter="{term}"')]
            for order in (rows, rows[::-1]):
                params, roles, questions = self.review(order)
                self.assertEqual([{"resource": name, "criteria": "ready"} for name, _, _ in order], params)
                decision, = roles
                self.assertEqual(term, decision["phrase"])
                self.assertEqual(sorted(text for _, text, _ in rows), decision["instructions"])
                self.assertEqual(2, len(questions))
                self.assertTrue(all(f"Word: {term}\n" in question for question in questions))

    def test_a_declared_semantic_field_does_not_need_a_specific_name(self):
        rows = [(label, f"Test {label} libre.", 'desired=term("libre", "available")')
                for label in ("press-8", "bench-4")]
        params, _, _ = self.review(rows, field="desired")
        self.assertEqual([{"resource": name, "desired": "available"} for name, _, _ in rows], params)

    def test_no_overwrite_of_an_explicit_or_independently_supplied_role(self):
        for role, source, context, reviews in (
                ("separate", "Test lock-25 bereit.", {}, 1),
                ("filter", "Test lock-25 bereit.", {}, 1),
                ("criteria", "Test lock-25 filter bereit.", {}, 0),
                ("criteria", "Test lock-25 bereit.", {"filter": "bereit"}, 0),
                ("criteria", "Test lock-25 bereit. Wait for lock-25.", {}, 0),
                ("criteria", 'Test lock-25 "bereit heute".', {}, 0),
                ("criteria", 'Test lock-25 "bereit".', {}, 0)):
            with self.subTest(role=role, source=source, context=context):
                rows = [("flow-53", "Test flow-53 bereit.", 'criteria=term("bereit", "ready")'),
                        ("lock-25", source, 'filter="bereit"')]
                params, roles, _ = self.review(rows, role=role, context=context)
                self.assertEqual(reviews, len(roles))
                self.assertEqual([{"resource": "flow-53", "criteria": "ready"},
                                  {"resource": "lock-25", "filter": "bereit"}], params)

    def test_no_reuse_from_a_sibling_ambiguous_clause_or_identifier_fragment(self):
        for source in ("Test lock-25.", "Test lock-25 bereit-später.", "Test lock-25 bereit bereit.",
                       'Test lock-25 "bereit".', 'Test lock-25 "bereit jetzt".',
                       "Test lock-25 bereit. Wait for lock-25."):
            with self.subTest(source=source):
                rows = [("flow-53", "Test flow-53 bereit.", 'criteria=term("bereit", "ready")'),
                        ("lock-25", source, 'criteria=term("bereit", "ready")')]
                params, roles, _ = self.review(rows)
                self.assertEqual([{"resource": "flow-53", "criteria": "ready"}, {"resource": "lock-25"}], params)
                self.assertEqual([], roles)

    def test_an_object_cannot_supply_its_own_translation(self):
        rows = [("flow-53", "Test flow-53 bereit.", 'criteria=term("bereit", "ready")'),
                ("bereit", "Test bereit.", 'criteria=term("bereit", "ready")')]
        params, _, _ = self.review(rows)
        self.assertEqual({"resource": "bereit"}, params[1])

    def test_multiple_source_spellings_in_one_instruction_remain_ambiguous(self):
        rows = [("flow-53", "Test flow-53 bereit.", 'criteria=term("bereit", "ready")'),
                ("lock-25", "Test lock-25 bereit oder fertig.", 'criteria=term("fertig", "ready")')]
        params, _, _ = self.review(rows)
        self.assertEqual({"resource": "lock-25"}, params[1])
