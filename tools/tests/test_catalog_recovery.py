# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise source recovery and the distinction between inference errors and model decisions."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import test_catalog_author as catalog
from catalog_author import catalog_draft
from operation_graph import Call, compile_operations
from staged_profile import StagedDialogue


class CatalogRecoveryTests(TestCase):
    def complete(self, model, goal):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = goal
        return catalog.CatalogAuthorTests().complete(model, 4096, data)

    def test_missing_direct_operand_stays_in_the_bound_outline_with_its_result_edge(self):
        for first, last in (("beacon-77", "shelf-3"), ("probe-12", "journal-24")):
            with self.subTest(first=first):
                packets = [catalog.SCOPE, {"actions": {"c1": "SAMPLE", "c2": "DELIVER"}, "sequence": "listed order"},
                           {"resource": None}, {"destination": last, "content": {"from": "s1"}},
                           {"c1": "satisfied", "c2": "satisfied"}]
                response, usage, _ = self.complete(catalog.Model(map(json.dumps, packets)),
                                                   f"Sample {first}. Deliver its returned value to {last}.")
                producer, consumer = response["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual({"resource": first}, producer["params"])
                self.assertEqual({"destination": last, "content": "ref:" + producer["id"]}, consumer["params"])
                self.assertEqual([producer["id"]], consumer["requires"])
                self.assertEqual(30, usage["completion_tokens"])

    def test_local_recovery_requires_unique_evidence_for_each_required_input(self):
        def bind(text, *decisions):
            data = catalog.inputs()
            data["input"]["request"]["userText"] = text
            draft = catalog_draft(StagedDialogue(data))
            ask = Mock(side_effect=[{"resource": None}, *decisions])
            response = compile_operations(draft, [Call("SAMPLE", text)], ask=ask)
            return response["normalizedIntent"]["workflows"][0]["body"][0]["params"]

        self.assertEqual({"resource": "rack-22"}, bind("Sample the active rack-22.", {"field": "resource"}))
        self.assertEqual({"resource": "Q27"}, bind("Sample the active Q27.", {"field": "resource"}))
        for text, answers in (("Sample an instrument.", []),
                              ("Sample a device except rack-22.", [{"field": "unused"}]),
                              ("Sample rack-22 or rack-31.", [{"field": "resource"}] * 2),
                              ("Sample the active rack-22.", [{"field": "unknown"}])):
            with self.subTest(text=text), self.assertRaises(ValueError):
                bind(text, *answers)

    def test_missing_required_input_can_be_recovered_without_overwriting_a_visible_result(self):
        data = catalog.inputs()
        text = "Deliver its output to parcel-83."
        data["input"]["request"]["userText"] = "Sample node-blue. " + text
        draft = catalog_draft(StagedDialogue(data))
        ask = Mock(side_effect=[{"resource": "node-blue"}, {"destination": None, "content": {"from": "s1"}},
                                {"role": "object"}])
        result = compile_operations(draft, [Call("SAMPLE", "Sample node-blue."), Call("DELIVER", text)], ask=ask)
        producer, consumer = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"destination": "parcel-83", "content": "ref:" + producer["id"]}, consumer["params"])

    def test_a_review_must_confirm_the_type_of_terminal_decision(self):
        question = 'question("Which instrument should be sampled?")'
        limitation = 'limitation("This operation needs an unavailable sensor.")'
        for first, verdict, replacement, kind, expected in (
                (limitation, "essential information missing", question, "clarify", "question"),
                (question, "unsupported operation", limitation, "cannot-plan", "limitation")):
            with self.subTest(kind=kind):
                review = json.dumps({"decision": verdict})
                model = catalog.Model([first, review, "Review the requested operation.", json.dumps(catalog.SCOPE),
                                       replacement, review], selected=("SAMPLE",))
                result, usage, _ = self.complete(model, "Sample an instrument.")
                self.assertEqual(kind, result["kind"])
                self.assertEqual(35, usage["completion_tokens"])
                self.assertIn(expected, model.calls[-2]["messages"][-1]["content"])
                self.assertNotIn(first, model.calls[-2]["messages"][-1]["content"])

    def test_consistent_refusal_needs_no_redraft(self):
        model = catalog.Model(['limitation("No suitable installed instrument.")',
                               '{"decision":"unsupported operation"}'], selected=("SAMPLE",))
        result, usage, _ = self.complete(model, "Sample with an unavailable sensor.")
        self.assertEqual({"kind": "cannot-plan", "reason": "No suitable installed instrument."}, result)
        self.assertEqual(15, usage["completion_tokens"])

    def test_backend_failures_and_incomplete_receipts_cannot_be_scored_as_refusals(self):
        for failure in (ValueError("private"), KeyError("private"), RuntimeError("private"),
                        {"id": "private", "usage": {}},
                        {"id": "private", "usage": {"prompt_tokens": 1, "completion_tokens": False},
                         "choices": [{"finish_reason": "stop", "message": {"content": "private"}}]}):
            with self.subTest(error=type(failure)), self.assertRaisesRegex(OSError, "^Local inference failed"):
                self.complete(Mock(create_chat_completion=Mock(side_effect=[failure])), "Sample parcel-21.")
        with patch.object(catalog, "grammar_stub") as stub:
            stub.return_value.from_json_schema.side_effect = ValueError("private")
            with self.assertRaisesRegex(OSError, "^Local inference failed"):
                self.complete(Mock(), "Sample parcel-21.")
