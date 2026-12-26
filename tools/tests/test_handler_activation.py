# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Handler activation evidence cannot move recovery across a source boundary."""
from copy import deepcopy
from itertools import product
import json
from unittest import TestCase
from unittest.mock import Mock

from test_policy_projection import fixture
from handler_activation import UnresolvedCondition, check_continuation, masked_instruction
from source_control_review import resolve_activation
from source_matching import MAX_SOURCES


class ActivationTests(TestCase):
    def setUp(self):
        _, draft, self.clauses = fixture(
            "Probe left-3 up to 6 attempts 9 seconds apart. If every attempt fails then notify zone-2.")
        self.dialogue = draft.dialogue
        self.handler = {"protected": [{"operation": "PROBE", "clause": "c1"}],
                        "onFailure": [{"operation": "NOTICE", "clause": "c2"}]}
        self.answer = {"c1": "unrelated", "c2": "entry only"}

    def decide(self, *answers, cite="c2"):
        return resolve_activation(self.dialogue, self.clauses, self.handler, cite, Mock(side_effect=answers))

    def test_vote_requires_a_unique_owned_trigger_and_the_whole_source(self):
        for text, cite in product(("If a probe fails then notify zone-2.",
                                   "Only when all attempts have failed, notify zone-2.",
                                   "Notify zone-2 only after exhaustion.",
                                   "Notify zone-2 only if all six attempts fail.",
                                   "In the event of failure, notify zone-2.",
                                   "On failure, notify zone-2.", "Po vyčerpání pokusů oznam zone-2.",
                                   "Wenn alle Versuche fehlschlagen, melde zone-2.",
                                   "Si todos los intentos fallan, avisa zone-2."), ("none", "c2")):
            with self.subTest(text=text, cite=cite):
                self.clauses["c2"] = text
                def vote(messages, schema, budget, phase):
                    self.assertEqual("handler activation review", phase)
                    self.assertEqual(self.clauses, json.loads(messages[-1]["content"]))
                    self.assertEqual(self.clauses.keys(), schema["properties"].keys())
                    self.assertEqual(64, budget)
                    return self.answer
                result = resolve_activation(self.dialogue, self.clauses, self.handler, cite, vote)
                self.assertEqual("propagate", result)

    def test_unrelated_or_ambiguous_decisions_never_authorize_recovery(self):
        for vote in (None, {}, {"c2": "entry only"}, dict(self.answer, c3="unrelated"),
                     dict(self.answer, c1="recover"), dict(self.answer, c1="propagate"),
                     dict(self.answer, c2="unrelated"), dict(self.answer, c2="recover"),
                     dict(self.answer, c2="unclear"), dict(self.answer, c2="new"),
                     dict(self.answer, c2=["entry only"])):
            with self.subTest(vote=vote), self.assertRaises(ValueError):
                self.decide(vote, {"effect": "continue", "quote": "notify"})

    def test_ownership_and_citation_are_checked_before_spending_a_turn(self):
        for cite in ("c1", "c9", None):
            with self.assertRaises(ValueError):
                self.decide(cite=cite)
        for group, clause in (("protected", "c2"), ("onFailure", "c4"), ("onFailure", "c1")):
            handler = deepcopy(self.handler)
            handler[group].append({"operation": "ANOTHER", "clause": clause})
            with self.assertRaises(ValueError):
                resolve_activation(self.dialogue, self.clauses, handler, "c2", self.fail)
        self.clauses.update({f"extra{i}": "Background." for i in range(MAX_SOURCES)})
        with self.assertRaises(ValueError):
            self.decide()

    def test_reject_a_wrong_subject_a_second_decision_and_negated_actions(self):
        for text in ("If storage fails then notify ops.", "After exhaustion of space notify ops.",
                     "If all 9 attempts fail then notify ops.", "Notify ops only if all seven attempts fail.",
                     "If all attempts never fail then notify ops.", "If a probe and storage fail, notify ops.",
                     "On failure-or-success notify ops.", "If left-4 fails, notify ops.",
                     "On failure, never notify ops.", "On error do not notify ops.",
                     "If every attempt fails then notify ops unless another action succeeds.",
                     "On failure, if ready, proceed.", "On failure, notify ops and recover only when enabled.",
                     "After exhaustion notify ops or recover.", "Send 'on failure, proceed'."):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.clauses["c2"] = text
                self.decide()
        self.clauses["c2"] = "On failure, notify ops."
        for other in ("After exhaustion notify another queue.", "On success continue.", "Recover.",
                      "If the operator approves, resume."):
            with self.subTest(other=other), self.assertRaises(UnresolvedCondition):
                self.clauses["c3"] = other
                self.decide()

    def test_masked_payloads_and_identifiers_are_neither_predicates_nor_permissions(self):
        for value in ('"continue only if ready"', '「continue」', '«recover»', '/continue', 'value=continue',
                      'recover@other', 'queue-if-6', 'continue-8'):
            with self.subTest(value=value):
                self.clauses["c2"] = "After exhaustion send " + value + " to left-5."
                check_continuation(self.clauses)
                self.assertEqual("propagate", self.decide(self.answer))
                with self.assertRaises(ValueError):
                    self.decide(dict(self.answer, c2="recover"), {"effect": "continue", "quote": "continue"})
        self.assertNotIn("continue", masked_instruction('notify 「continue」'))

    def test_positive_recovery_needs_both_its_own_vote_and_an_exact_effect_quote(self):
        self.clauses["c2"] = "If every attempt fails then notify zone-2 and proceed to the next item."
        recovery = dict(self.answer, c2="recover")
        for quote in ("notify", "zone-2", "continue", "proceed to the next request", "…"):
            with self.subTest(quote=quote), self.assertRaises(ValueError):
                self.decide(recovery, {"effect": "continue", "quote": quote})
        self.assertEqual("recover", self.decide(recovery, {"effect": "continue", "quote": "proceed"}))
        with self.assertRaises(UnresolvedCondition):
            self.decide(self.answer)
        self.clauses["c2"] = "If every attempt fails then notify zone-2 and never proceed."
        with self.assertRaises(UnresolvedCondition):
            self.decide(recovery)
        self.assertEqual("propagate", self.decide(dict(self.answer, c2="propagate")))
