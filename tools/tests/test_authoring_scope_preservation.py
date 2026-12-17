# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise clause ownership across source projections, sketches and input corrections."""
import json
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_catalog_author import inputs, Model, grammar_stub, SCOPE
from catalog_author import RequestedOperations, catalog_completion, catalog_draft
from source_control_review import review_control_policy
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def fixture(text):
    data = inputs()
    data["input"]["request"]["userText"] = text
    return catalog_draft(StagedDialogue(data))


def complete(data, replies):
    model = Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
    with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
        proposal, _, _ = catalog_completion(model, data, 4096)
    return proposal["normalizedIntent"]["workflows"][0]["body"]


class ScopePreservationTests(TestCase):
    def setUp(self):
        self.text = ("Sample reader-9 up to 3 attempts 8 seconds apart. On failure deliver to relay-3 and recover. "
                     "Sample reader-5 up to 2 attempts 5 seconds apart. On failure deliver to relay-4 and fail the run.")
        self.draft = fixture(self.text)
        self.clauses = ClauseSelection(self.draft.dialogue).clauses

    def test_partial_projection_must_leave_room_for_an_earlier_independent_command(self):
        draft = fixture("Sample plaza-9. Sample pulse-7 up to 3 attempts 8 seconds apart. "
                        "On failure deliver to relay-32 and recover.")
        clauses = ClauseSelection(draft.dialogue).clauses
        narrow = {"retry_c2": {"work": "SAMPLE", "workClause": "c2",
                               "onExhaustion": "DELIVER", "exhaustionClause": "c3"}}
        partial = {"ordinary": [{"operation": "SAMPLE", "clause": "c2", "policy": "retry_c2"}],
                   "onFailure": [{"operation": "DELIVER", "clause": "c3"}]}
        selection = RequestedOperations(draft.dialogue)
        args = draft, selection, {"SAMPLE", "DELIVER"}, clauses, False
        self.assertIsNone(source_sequence(*args, Mock(side_effect=[narrow, partial]),
                                         protected=True, policies=draft.source_retries))
        self.assertIsNone(selection.expected_program)
        partial["ordinary"].insert(0, {"operation": "SAMPLE", "clause": "c1", "policy": "once"})
        wrong = dict(partial, ordinary=[dict(partial["ordinary"][0], policy="retry_c2"),
                                        dict(partial["ordinary"][1], policy="once")])
        self.assertIsNone(source_sequence(*args, Mock(side_effect=[narrow, wrong]),
                                         protected=True, policies=draft.source_retries))
        self.assertIsNone(selection.expected_program)
        model = Mock(side_effect=[narrow, partial, {"resource": "plaza-9"}, {"resource": "pulse-7"},
                                  {"destination": "relay-32", "content": None}])
        proposal, names = source_sequence(*args, model, protected=True, policies=draft.source_retries)
        selection.check(proposal["normalizedIntent"], names)
        first, retry = proposal["normalizedIntent"]["workflows"][0]["body"][0]["body"]
        self.assertEqual("plaza-9", first["params"]["resource"])
        self.assertEqual("pulse-7", retry["body"][0]["params"]["resource"])

    def test_crossed_local_exhaustion_actions_cannot_be_frozen_by_the_full_reader(self):
        blocks = [{"ordinary": [{"operation": "SAMPLE", "clause": work, "policy": "retry_" + work}],
                   "onFailure": [{"operation": "DELIVER", "clause": action}]}
                  for work, action in (("c1", "c4"), ("c3", "c2"))]
        selection = RequestedOperations(self.draft.dialogue)
        with self.assertRaisesRegex(ValueError, "local failure"):
            source_sequence(self.draft, selection, {"SAMPLE", "DELIVER"}, self.clauses, False,
                            Mock(side_effect=[{}, {"blocks": blocks}]), protected=True, policies=self.draft.source_retries)
        self.assertIsNone(selection.expected_program)

    def test_sketch_review_restores_outcomes_only_for_the_owning_operations(self):
        for left, right in (("relay-3", "relay-4"), ("relay-4", "relay-3")):
            program = "".join(f'try:\n    with retry_{key}():\n        SAMPLE("{item}")\n'
                              f'except Failure:\n    DELIVER("{destination}")\n'
                              for key, item, destination in (("c1", "reader-9", left), ("c3", "reader-5", right)))
            proposal = self.draft.read(program)
            review = Mock(side_effect=[{"retry_c1": "region2", "retry_c3": "region4"}])
            if left != "relay-3":
                with self.assertRaisesRegex(ValueError, "local failure"):
                    review_control_policy(proposal, self.draft, self.clauses, review)
                continue
            review_control_policy(proposal, self.draft, self.clauses, review)
            regions = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(["recover", "propagate"], [region["disposition"] for region in regions])

    def test_a_confirmed_outline_survives_an_ungrounded_first_extraction(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample north-88 up to 3 attempts 5 seconds apart. On failure deliver to box-16 and recover.")
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}),
                   {"retry_c1": {"workClause": "c1", "work": "SAMPLE",
                                 "exhaustionClause": "c2", "onExhaustion": "DELIVER"}},
                   {"resource": "invented"}, {"s1": {"resource": {"quote": "north-88"}}},
                   {"s2": {"destination": {"quote": "box-16"}}}, {"c1": "satisfied", "c2": "satisfied"}]
        region, = complete(data, replies)
        repeat, = region["body"]
        self.assertEqual((3, 5, "recover"), (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))
        self.assertEqual({"resource": "north-88"}, repeat["body"][0]["params"])
        self.assertEqual({"destination": "box-16"}, region["onFailure"][0]["params"])

    def test_numeric_evidence_in_an_unfamiliar_word_order_uses_the_same_operation_tree(self):
        for text, count, delay in (("Sample reed-94 with a 7s pause and a total of 4 attempts.", 4, 7),
                                   ("Změř reed-94, limit 6 pokusů, prodleva 12 sekund.", 6, 12),
                                   ("Prüfe reed-94 mit 5 Versuchen und 14 Sekunden Pause.", 5, 14)):
            data = inputs()
            data["input"]["request"]["userText"] = text + " On failure deliver to relay-3 and recover."
            replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}),
                       {"c1": "total attempts and interval"},
                       {"retry_c1": {"workClause": "c1", "work": "SAMPLE",
                                     "exhaustionClause": "c2", "onExhaustion": "DELIVER"}},
                       {"resource": "reed-94"}, {"destination": "relay-3", "content": None},
                       {"c1": "satisfied", "c2": "satisfied"}]
            with self.subTest(text=text):
                region, = complete(data, replies)
                repeat, = region["body"]
                self.assertEqual((count, delay, "recover"),
                                 (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))

    def test_quantity_roles_cannot_invent_missing_or_conflicting_limits(self):
        from source_retry import confirm_quantities
        for source in ("Inspect sensor-23 with 3s delay.", "Inspect 2 cells for -4s.", "Wait −5s for 3.", "Wait - 5s for 3.", "Wait 3.2s for 4 readings.",
                       "Measure 8 times with 4s or 6s pauses.", "Up to 101 samples every 8s.", "Wait 3601s for 8 rows.",
                       'Send "Measure 3 times every 2s".', "Inspect /groups/2/5 after 8s.", "Inspect 5 with 8ms delay."):
            with self.subTest(source=source):
                self.assertEqual({}, confirm_quantities(self.draft.dialogue, {"a": source}, "a", Mock(side_effect=[])))
        for response in ("timeout or schedule", "extra retries", "unclear", "invented", None):
            clauses = {"a": "Sample node-7 twice and 2 more times. Timeout 8s."}
            with self.subTest(response=response):
                self.assertEqual({}, confirm_quantities(self.draft.dialogue, clauses, "a",
                                                        Mock(return_value={"a": response})))

    def test_normalizing_an_unrequested_optional_field_cannot_hide_a_duplicate(self):
        data = inputs()
        data["input"]["capabilityCatalog"][0]["optionalParams"] = ["region"]
        data["input"]["request"]["userText"] = (
            "Sample amber-4 up to 3 attempts 5 seconds apart. On failure deliver to box-16 and recover.")
        sketch = ('try:\n    with retry_c1():\n        SAMPLE("amber-4")\n'
                  '        SAMPLE(resource="amber-4", region="amber-4")\nexcept Failure:\n    DELIVER("box-16")')
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}), {}, {}, sketch,
                   {"s1": "c1", "s2": "c1", "s3": "c2"}, {"s2.region": "specified"},
                   {"placement": "single retried operation"}, {"s1": "c1", "s3": "c2"},
                   {"resource": "amber-4", "region": None}, {"destination": "box-16", "content": None},
                   {"retry_c1": "region2"}, {"c1": "satisfied", "c2": "satisfied"}]
        region, = complete(data, replies)
        repeat, = region["body"]
        action, = repeat["body"]
        self.assertEqual({"resource": "amber-4"}, action["params"])

    def test_disputed_quantity_roles_cannot_fall_through_to_an_unbounded_sketch(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample summit-6 for 3 extra retries 5s apart. On failure deliver to relay-3 and recover.")
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        for verdict in ("extra retries", "timeout or schedule", "unclear", "unrelated"):
            model = Model([json.dumps(scope), json.dumps({"c1": verdict})])
            with self.subTest(verdict=verdict), patch.dict(
                    sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
                proposal, _, _ = catalog_completion(model, data, 4096)
                self.assertEqual("cannot-plan", proposal["kind"])
                self.assertIn("total attempts and interval", proposal["reason"])
                self.assertEqual(3, len(model.calls))

    def test_equal_outcomes_cannot_merge_two_separately_protected_actions(self):
        draft = fixture(self.text.replace("fail the run", "recover"))
        selection = RequestedOperations(draft.dialogue)
        clauses = ClauseSelection(draft.dialogue).clauses
        merged = {"ordinary": [{"operation": "SAMPLE", "clause": key, "policy": "retry_" + key}
                               for key in ("c1", "c3")],
                  "onFailure": [{"operation": "DELIVER", "clause": key} for key in ("c2", "c4")]}
        with self.assertRaisesRegex(ValueError, "local failure"):
            source_sequence(draft, selection, {"SAMPLE", "DELIVER"}, clauses, False,
                            Mock(side_effect=[{}, {"blocks": [merged]}]), protected=True, policies=draft.source_retries)
        self.assertIsNone(selection.expected_program)
        code = ('try:\n    with retry_c1():\n        SAMPLE("reader-9")\n    with retry_c3():\n'
                '        SAMPLE("reader-5")\nexcept Failure:\n    DELIVER("relay-3")\n    DELIVER("relay-4")')
        with self.assertRaisesRegex(ValueError, "local failure"):
            review_control_policy(draft.read(code), draft, clauses,
                                  Mock(side_effect=[{"retry_c1": "region2", "retry_c3": "region3"}]))

    def test_a_reviewer_cannot_redirect_another_named_objects_retry_policy(self):
        from copy import deepcopy
        code = ('try:\n    with retry_c1():\n        SAMPLE("reader-9")\nexcept Failure:\n    DELIVER("relay-3")\n'
                'try:\n    with retry_c3():\n        SAMPLE("reader-5")\nexcept Failure:\n    DELIVER("relay-4")')
        proposal = self.draft.read(code)
        old = deepcopy(proposal)
        with self.assertRaisesRegex(ValueError, "policy attached"):
            review_control_policy(proposal, self.draft, self.clauses,
                                  Mock(side_effect=[{"retry_c1": "region4", "retry_c3": "region2"}]))
        self.assertEqual(old, proposal)
