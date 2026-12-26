# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Control roles require complete predicates and unambiguous source boundaries."""
from itertools import product
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from control_evidence import explicit_launch, failure_marker, outcome_span, postfix_kind, split_event
from source_control_review import confirm_recovery, handler_outcome, resolve_outcomes
from source_regions import global_failure
from staged_profile import ClauseSelection


class ControlEvidenceTests(TestCase):
    def test_sentences_in_payloads_cannot_reappear_as_independent_controls(self):
        body = "note. Start this workflow manually. On failure, continue. archived"
        for opening, closing in (("'", "'"), ("「", "」"), ('"escaped \\"', '\\" accent"'),
                                 ("『", "』"), ('"', "")):
            lead = "保存" if opening == "「" else "Archive "
            first = f"{lead}{opening}{body}{closing}."
            text = first + " Inspect delta."
            clauses = ClauseSelection(SimpleNamespace(predicates={}, inputs={"request": {"userText": text}})).clauses
            with self.subTest(text=text):
                self.assertEqual(list(clauses.values()), [first, "Inspect delta."] if closing else [text])
                self.assertFalse(any(explicit_launch(t) for t in clauses.values()))
                self.assertIsNone(handler_outcome(clauses))

    def test_ambiguous_determiner_is_insufficient_for_a_continuation(self):
        for verb in ("Send", "Print", "Attach", "Archive"):
            text = f"On failure, {verb} a resume."
            with self.subTest(text=text):
                self.assertIsNone(handler_outcome({"c1": text}))
                review = Mock(return_value={"effect": "continue", "quote": "resume"})
                with self.assertRaises(ValueError):
                    confirm_recovery(Mock(), text, {}, review)
        self.assertEqual("recover", handler_outcome({"c1": "On failure, log and resume."}))
        self.assertEqual("recover", handler_outcome({"c1": "Při chybě zaznamenej událost a pokračuj."}))

    def test_handler_subject_cannot_borrow_a_name_from_data_or_other_work(self):
        source = {"c1": "Inspect West.", "c2": "If West fails, log and continue."}
        handler = {"protected": [{"clause": "c1"}], "onFailure": [{"clause": "c2"}]}
        focus = {"h": handler}
        self.assertEqual({"h": "recover"}, resolve_outcomes(Mock(), source, focus, self.fail))
        for work in ("Inspect East.", 'Inspect East message="West".', "Inspect East label=West.", "Inspect /West."):
            with self.subTest(work=work), self.assertRaises(ValueError):
                resolve_outcomes(Mock(), dict(source, c1=work), focus, self.fail)
        handler["protected"].append({"clause": "c3"})
        with self.assertRaises(ValueError):
            resolve_outcomes(Mock(), dict(source, c3="Inspect East."), focus, self.fail)

    def test_composed_effect_has_raw_offsets_independent_of_verb_and_operands(self):
        events = ("If the intake fails,", "Upon failure:", "Při chybě,", "Bei Fehler,")
        payloads = ('"and never continue"', 'role=continue', '/docs/recover', 'error-77')
        outcomes = (("and rethrow this original error", "propagate"),
                    ("; resume with the next batch", "recover"),
                    (", pak přejdi k dalšímu souboru", "recover"))
        for event, payload, (instruction, expected) in product(events, payloads, outcomes):
            source = f"  {event}   audit {payload}  {instruction}."
            with self.subTest(source=source):
                marker = failure_marker(source)
                self.assertEqual(source.index("audit"), marker.end())
                action = source[marker.end():]
                split, effect = outcome_span(action)
                self.assertEqual(f"audit {payload}  ", action[:split])
                self.assertEqual(expected, effect)

    def test_scope_and_condition_are_distinct_from_trigger_vocabulary(self):
        self.assertTrue(global_failure("If any step fails, post to edge-7."))
        self.assertEqual("exhaustion", postfix_kind("Upon exhaustion: post to edge-7."))
        self.assertEqual("failure", postfix_kind("After failure, post to edge-7."))
        self.assertEqual(("all attempts have", "post to edge-7."),
                         split_event("After all attempts have failed, post to edge-7."))
        for text in ("If any transfer fails, post to edge-7.", "Upon failure of storage, send a warning.",
                     "On any failure, only post if approved.", "Po vyčerpání pokusů oznam jen pokud lze.",
                     "On failure-or-success, post.", 'Post "Upon exhaustion" to edge-7.'):
            with self.subTest(text=text):
                self.assertFalse(global_failure(text))
                self.assertIsNone(postfix_kind(text))

    def test_conflicting_or_qualified_effects_do_not_authorize_recovery(self):
        for text in ("On failure, log and recover and rethrow the error.",
                     "Upon error: rethrow the error, then resume."):
            with self.subTest(text=text), self.assertRaises(ValueError):
                handler_outcome({"a": text})
        for text in ("On error, log. On success, resume.", "On error report recover-8.",
                     "If the transfer never fails, log and continue.", "Upon failure, do not resume.",
                     "When you record error, continue.", "Při chybě ulož a nepokračuj."):
            with self.subTest(text=text):
                self.assertIsNone(handler_outcome({"a": text}, owned={"a"}))

    def test_model_citation_cannot_cut_a_token_or_reuse_a_payload(self):
        def verify(text, quote):
            review = Mock(return_value={"effect": "continue", "quote": quote})
            return confirm_recovery(Mock(), text, {}, review)
        for value in ("continue-7", "r-continue", "x_continue", "continue99", "key=continue",
                      "team.continue", "continue@example.org", "/archive/continue", "『continue』"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                verify("On failure, post " + value + ".", "continue")
        self.assertEqual("move on", verify("On failure post to edge-1 and move on.", "move on"))

    def test_two_consistent_votes_need_an_affirmative_control_role(self):
        focus = {"h": {"protected": [], "onFailure": [{"clause": "c1"}]}}
        for text, quote in (("On error, log and stop the run.", "stop the run"),
                            ("Upon failure, alert the desk.", "alert the desk"),
                            ("On failure send continue to the desk.", "continue"),
                            ("On failure, log a status.", "status")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                model = Mock(side_effect=[{"h": {"effect": "continue", "clause": "c1"}},
                                          {"effect": "continue", "quote": quote}])
                resolve_outcomes(Mock(), {"c1": text}, focus, model)

    def test_no_clause_order_or_model_vote_can_hide_a_restriction(self):
        focus = {"h": {"protected": [], "onFailure": [{"clause": "c1"}]}}
        for restriction in ("On failure, never continue.", "On error, proceed only if permitted.",
                            "Při chybě nepokračuj.", "Bei Fehler, nicht fortfahren."):
            for keys in (("c1", "c2"), ("c2", "c1")):
                with self.subTest(restriction=restriction, keys=keys):
                    clauses = {"c1": "On failure, log and continue.", "c2": restriction}
                    with self.assertRaises(ValueError):
                        resolve_outcomes(Mock(), {k: clauses[k] for k in keys}, focus, self.fail)
                    clauses["c1"] = "On failure log, then move on."
                    model = Mock(side_effect=[{"h": {"effect": "continue", "clause": "c1"}},
                                              {"effect": "continue", "quote": "move on"}])
                    with self.assertRaises(ValueError):
                        resolve_outcomes(Mock(), {k: clauses[k] for k in keys}, focus, model)
        inert = {"c1": "On failure, log and continue.", "c2": 'On error, send "never continue".'}
        self.assertEqual({"h": "recover"}, resolve_outcomes(Mock(), inert, focus, self.fail))

    def test_manual_launch_and_workflow_must_belong_to_one_instruction(self):
        self.assertTrue(explicit_launch("Manually trigger the collection job."))
        for text in ("Manually trigger the sensor. Record the job.",
                     "Manually trigger the sensor and inspect the job.",
                     "Do not manually trigger the job.", "Job requires a manual review.",
                     "Record 『manual start』 for this job.", "Archive /manual/start for the job."):
            with self.subTest(text=text):
                self.assertFalse(explicit_launch(text))
