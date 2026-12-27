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

    def test_quantification_requires_a_bare_generic_head(self):
        for determiner, head in (("kterákoli", "operace"), ("některý", "krok"), ("kterýkoli", "krok")):
            with self.subTest(determiner=determiner, head=head):
                self.assertTrue(global_failure(f"Pokud {determiner} {head} selže, označ soubor."))
                for subject in (determiner, f"{determiner} sklad", f"{determiner} {head} alfa",
                                f"{determiner} další {head}", f"'{determiner} {head}'"):
                    self.assertFalse(global_failure(f"Pokud {subject} selže, označ soubor."))
                self.assertFalse(global_failure(f"Pokud {determiner} {head} selže, pokračuj pouze pokud lze."))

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

    def test_a_citation_cannot_hide_a_direct_object_outside_the_quote(self):
        for verb, obj in product(("recover", "resume", "continue"), ("the next log", "table-8", "a workflow",
                                                                    "/output", "「a saved job」")):
            action = f"{verb} {obj}"
            text = f"On error, log and {action}."
            self.assertIsNone(handler_outcome({"c1": text}))
            for quote in (verb, action):
                review = Mock(return_value={"effect": "continue", "quote": quote})
                with self.subTest(text=text, quote=quote), self.assertRaises(ValueError):
                    confirm_recovery(Mock(), text, {}, review)

    def test_partial_or_complete_citations_cannot_discard_arguments_or_prerequisites(self):
        for action, short in (("resume after signoff", "resume"), ("continue to restore a backup", "continue"),
                              ("recover with a backup", "recover"), ("move on a document", "move on"),
                              ("reanuda la copia", "reanuda"), ("fortsetzen den Auftrag", "fortsetzen"),
                              ("still process the next entry pending approval", "still process the next entry")):
            text = f"On error, log and {action}."
            self.assertIsNone(handler_outcome({"c1": text}))
            for quote in (short, action):
                review = Mock(return_value={"effect": "continue", "quote": quote})
                with self.subTest(text=text, quote=quote), self.assertRaises(ValueError):
                    confirm_recovery(Mock(), text, {}, review)

    def test_complete_complements_support_short_in_place_citations(self):
        for action in ("resume after handling", "continue with the next batch", "proceed to the next shipment",
                       "pokračuj dalším souborem", "přejdi k dalšímu souboru"):
            text = f"On error, log and {action}."
            with self.subTest(action=action):
                self.assertEqual("recover", handler_outcome({"c1": text}))
                quote = action.split()[0]
                review = Mock(return_value={"effect": "continue", "quote": quote})
                self.assertEqual(quote, confirm_recovery(Mock(), text, {}, review))

    def test_relative_continuation_needs_the_same_independently_quantified_member(self):
        focus = {"h": {"protected": [{"operation": "p"}], "onFailure": [{"operation": "q"}]}}

        def verify(work, scope, action, quote, *, repeated=True, reverse=False):
            clauses = {"work": work, "scope": scope, "event": f"Upon error log and {action}."}
            if reverse:
                clauses = dict(reversed(clauses.items()))
            self.assertIsNone(handler_outcome(clauses))
            review = Mock(side_effect=[{"h": {"effect": "continue", "clause": "event"}},
                                       {"effect": "continue", "quote": quote}])
            return resolve_outcomes(Mock(), clauses, focus, review, repeated=repeated)

        for noun, verb, link in product(("cell", "orchard", "kiln"), ("continue", "proceed"), ("to", "with")):
            work = "Observe delta and sigma independently."
            scope = f"Emit one note for each {noun}."
            action = f"{verb} {link} the other {noun}"
            for determiner in ("another", "the remaining"):
                phrase = f"{verb} {link} {determiner} magnetic {noun}"
                self.assertEqual({"h": "recover"}, verify(work, f"Report every magnetic {noun} to desk.", phrase, verb))
                with self.assertRaises(ValueError):
                    verify(work, f"Report every magnetic {noun} sample.", phrase, verb)
            for citation in (verb, action):
                with self.subTest(noun=noun, action=action, citation=citation):
                    self.assertEqual({"h": "recover"}, verify(work, scope, action, citation))
                    self.assertEqual({"h": "recover"}, verify(work, scope, action, citation, reverse=True))
                    with self.assertRaises(ValueError):
                        verify(work, scope, action, citation, repeated=False)
                    for bad in (f"Name the {noun}.", f"Inspect each unrelated {noun}.", f"Set 'each {noun}'.",
                                f"Do not validate each {noun}.", f"Inspect each {noun} if ready."):
                        with self.assertRaises(ValueError):
                            verify(work, bad, action, citation)
            for bad in (action + " after approval", action + " only if ready", action + " except on Friday",
                        f"{verb} the other {noun}", f"{verb} {link} the other journal",
                        f"{verb} {link} the first {noun}", f"{verb} {link} the other '{noun}'"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    verify(work, scope, bad, verb)
            for bad in ("Observe delta and sigma.", "Observe delta and sigma independently unless busy."):
                with self.assertRaises(ValueError):
                    verify(bad, scope, action, verb)
            for constraint in ("after signoff", "only after confirmation", "before sunset", "during maintenance"):
                with self.subTest(constraint=constraint), self.assertRaises(ValueError):
                    verify(work, f"Report each {noun} {constraint}.", f"{action} {constraint}", verb)
            with self.assertRaises(ValueError):
                verify(work, scope, f"recover with the other {noun}", "recover")

    def test_event_coordination_can_only_locate_an_independently_reviewed_action(self):
        focus = {"h": {"protected": [{"operation": "p"}], "onFailure": [{"operation": "q"}]}}
        for index, (opening, noun, conjunction, verb) in product(
                range(8), (("After", "error", "or", "resume"), ("Při", "selhání", "nebo", "pokračuj"),
                           ("Bei", "Fehler", "oder", "fortfahren"))):
            names = [f"component-{index}-{i}" for i in range(3)]
            a, b, c = names
            for events in (f"{a} {noun} {conjunction} {b} {noun}",
                           f"{b} {noun}, {a} {conjunction} {c} {noun}",
                           f"{b} {noun}, {c} {noun}, {conjunction} {a} {noun}"):
                evidence = f"{opening} {events}: {verb}."
                source = {"work": f"Transform each of {a}, {b} and {c} independently.", "event": evidence}
                with self.subTest(evidence=evidence):
                    self.assertIsNone(handler_outcome(source))
                    review = Mock(side_effect=[{"h": {"effect": "continue", "clause": "event"}},
                                               {"effect": "continue", "quote": verb}])
                    self.assertEqual({"h": "recover"}, resolve_outcomes(Mock(), source, focus, review, repeated=True))
                    self.assertEqual(2, review.call_count)
                    self.assertEqual("recovery evidence review", review.call_args.args[-1])

    def test_alternatives_cannot_hide_a_choice_of_actions_or_missing_evidence(self):
        work = "Process north, west and south independently."
        focus = {"h": {"protected": [{"operation": "p"}], "onFailure": [{"operation": "q"}]}}
        events = "On north error, west or south failure"
        def verify(text, source=work, quote="continue", repeated=True):
            clauses = {"work": source, "event": text}
            review = Mock(side_effect=[{"h": {"effect": "continue", "clause": "event"}},
                                       {"effect": "continue", "quote": quote}])
            with self.subTest(text=text, source=source, quote=quote, repeated=repeated), self.assertRaises(ValueError):
                resolve_outcomes(Mock(), clauses, focus, review, repeated=repeated)

        for suffix in ("continue if allowed", "continue or wait", "do not continue",
                       "stop and continue", "rethrow the error and continue", "archive 'continue'",
                       "continue only on success", "continue only after approval", "otherwise continue"):
            verify(f"{events}, {suffix}.")
        for prefix in ("On north failure or success", "On north failure or missing error",
                       "On north failure, stop or south failure", "On north failure or if south fails",
                       "On north failure, 'west' or south error", "On north failure or continue",
                       "On north failure, continue or south failure", "On north error otherwise south failure"):
            verify(f"{prefix}, continue.", work + " Stop and continue.")
        for source in ("Process north, west and south.", "Process north, west and south independently if approved.",
                       'Process north, west and south with label "independently".',
                       "Inspect north and south independently.", 'Inspect north and south independently. Send "west".',
                       "Do not process north, west and south independently."):
            verify(f"{events}, continue.", source)
        verify(f"{events}, continue.", repeated=False)
        verify(f"{events}, continue.", quote="south failure")
        verify(f"{events}, continue.", "Process north and south independently. Never use west.")

    def test_conflicting_shared_outcomes_block_fixed_and_cited_recovery(self):
        focus = {"h": {"protected": [{"operation": "p"}], "onFailure": [{"operation": "q"}]}}
        source = {"work": "Process north and south independently.",
                  "event": "On north error or south failure log and continue."}
        for conflict, cited in product(("Never continue.", "On south failure, stop.",
                                        "On north error or south failure never continue.",
                                        "On north error or south failure continue only after approval.",
                                        "Upon error propagate the error."), ("work", "event", "fixed")):
            clauses = dict(source, other=conflict)
            if cited == "fixed":
                clauses["fixed"] = "Upon failure log and continue."
            quote = ({"effect": "independent items", "quote": "independently"} if cited == "work"
                     else {"effect": "continue", "quote": "continue"})
            review = Mock(side_effect=[{"h": {"effect": "continue", "clause": cited}}, quote])
            with self.subTest(conflict=conflict, cited=cited):
                if conflict == "Upon error propagate the error." and cited != "fixed":
                    self.assertEqual({"h": "propagate"}, resolve_outcomes(Mock(), clauses, focus, review, repeated=True))
                    review.assert_not_called()
                else:
                    with self.assertRaises(ValueError):
                        resolve_outcomes(Mock(), clauses, focus, review, repeated=True)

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
