# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Mutation tests for the objects of independently retried source operations."""
from copy import deepcopy
from itertools import permutations
from random import Random
from unittest import TestCase
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import RequestedOperations, catalog_draft
from operations_profile import GroundedArguments
from source_control_review import review_control_policy
from source_identity import review_object
from source_outline import policy_anchors
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def catalog(text):
    data = inputs()
    data["input"]["request"]["userText"] = text
    inspect, send = data["input"]["capabilityCatalog"]
    inspect.update(requiredParams=[], optionalParams=["object", "target", "filter"],
                   authoringAliases={"object": ["target"]})
    send.update(category="communication", requiredParams=[], optionalParams=["to", "subject", "channel"])
    return catalog_draft(StagedDialogue(data))


class SourceIdentityTests(TestCase):
    def test_a_corrected_flat_sketch_cannot_reverse_the_bound_order(self):
        draft = catalog("Sample area-09. Deliver to group-85 after sampling.")
        dialogue = draft.dialogue
        selection = RequestedOperations(dialogue)
        clauses = ClauseSelection(dialogue).clauses
        inventory = {"SAMPLE": {"clause": "c1", "position": 1}, "DELIVER": {"clause": "c2", "position": 2}}
        answers = [inventory, {"object": "area-09", "filter": None},
                   {"subject": None, "to": "group-85", "channel": None}]
        result, observed = source_sequence(draft, selection, set(inventory), clauses, False,
                                            Mock(side_effect=answers), protected=False)
        selection.check(result["normalizedIntent"], observed)
        changed = draft.read('DELIVER(to="group-85")\nSAMPLE(object="area-09")')
        with self.assertRaisesRegex(ValueError, "selected source operation"):
            selection.check(changed["normalizedIntent"], observed)

    def test_equal_budgets_do_not_make_occurrences_interchangeable(self):
        rng = Random(231)
        forms = [
            ("Sample {} up to 3 attempts 7 seconds apart.", "After exhaustion deliver to {} and recover."),
            ("Prüfe {} höchstens 3 Versuche mit 7 Sekunden Abstand.",
             "Wenn alle Versuche scheitern, melde an {} und fahre fort."),
            ("Ověř {} nejvýše třikrát s odstupem 7 sekund.",
             "Po vyčerpání pokusů doruč na {} a pokračuj."),
        ]
        for work, handler in forms:
            rows = [(f"u-{rng.getrandbits(44):x}", f"q_{rng.getrandbits(44):x}") for _ in range(3)]
            for order in permutations(rows):
                text = " ".join(work.format(a) + " " + handler.format(b) for a, b in order)
                draft = catalog(text)
                dialogue = draft.dialogue
                selection = RequestedOperations(dialogue)
                clauses = ClauseSelection(dialogue).clauses
                anchors = {f"retry_c{i}": {"work": "SAMPLE", "workClause": f"c{i}",
                                           "onExhaustion": "DELIVER", "exhaustionClause": f"c{i+1}"}
                           for i in (1, 3, 5)}
                replies = [anchors]
                for a, b in order:
                    replies.extend([{"object": a, "filter": None}, {"subject": None, "to": b, "channel": None}])
                proposal, names = source_sequence(draft, selection, {"SAMPLE", "DELIVER"}, clauses, False,
                                                  Mock(side_effect=replies), protected=True, policies=draft.source_retries)
                intent = proposal["normalizedIntent"]
                selection.check(intent, names)
                original = intent["workflows"][0]["body"]
                self.assertEqual(list(order), [(r["body"][0]["body"][0]["params"]["object"],
                                                r["onFailure"][0]["params"]["to"]) for r in original])
                for arm, field, foreign in (("body", "object", order[0][0]), ("onFailure", "to", order[2][1])):
                    for replacement in (foreign, None, "ref:s1.result"):
                        with self.subTest(arm=arm, replacement=replacement, order=order):
                            mutant = deepcopy(intent)
                            node = mutant["workflows"][0]["body"][1][arm][0]
                            params = node["body"][0]["params"] if arm == "body" else node["params"]
                            if replacement is None:
                                del params[field]
                            else:
                                params[field] = replacement
                            with self.assertRaisesRegex(ValueError, "source"):
                                selection.check(mutant, names)
                            selection.check(intent, names)
                # Identity follows the occurrence and the installed role, not the generated ID or spelling.
                renamed = deepcopy(intent)
                step = renamed["workflows"][0]["body"][0]["body"][0]["body"][0]
                step["id"] = "new-id"
                step["params"]["target"] = step["params"].pop("object")
                selection.check(renamed, names)

    def test_shared_object_is_legal_when_the_source_repeats_it(self):
        draft = catalog("Sample unit-3 up to 2 attempts 5 seconds apart. "
                        "Sample unit-3 up to 2 attempts 5 seconds apart.")
        clauses = ClauseSelection(draft.dialogue).clauses
        outline = {"blocks": [{"ordinary": [{"operation": "SAMPLE", "clause": c, "policy": "retry_" + c}]}
                              for c in clauses]}
        selection = RequestedOperations(draft.dialogue)
        args = {"object": "unit-3", "filter": None}
        result, names = source_sequence(draft, selection, {"SAMPLE"}, clauses, False,
                                        Mock(side_effect=[outline, args, args]), protected=False,
                                        policies=draft.source_retries)
        selection.check(result["normalizedIntent"], names)
        duplicate = {"retry_c1": "region1", "retry_c2": "region1"}
        with self.assertRaisesRegex(ValueError, "same retry"):
            review_control_policy(result, draft, clauses, Mock(return_value=duplicate))

    def test_projection_cannot_borrow_a_neighbouring_policy_or_handler(self):
        draft = catalog("Sample aa-6 up to 2 attempts 5 seconds apart. On failure deliver to dst-1. "
                        "Sample bb-7 up to 2 attempts 5 seconds apart. On failure deliver to dst-2.")
        clauses = ClauseSelection(draft.dialogue).clauses
        original = {f"retry_c{i}": {"work": "SAMPLE", "workClause": f"c{i}",
                                    "onExhaustion": "DELIVER", "exhaustionClause": f"c{i+1}"}
                    for i in (1, 3)}
        for field, value in (("workClause", "c1"), ("workClause", "c2"), ("exhaustionClause", "c2"),
                             ("onExhaustion", []), ("workClause", "missing")):
            changed = deepcopy(original)
            changed["retry_c3"][field] = value
            self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries,
                                             Mock(return_value=changed)))
        original["retry_c1"]["exhaustionClause"] = "c4"
        original["retry_c3"]["exhaustionClause"] = "c2"
        self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries,
                                         Mock(return_value=original)))

    def test_recover_only_an_independently_confirmed_missing_object(self):
        def bind(text, fields, response):
            draft = catalog(text)
            ask = Mock(return_value=response)
            review_object(draft.dialogue, draft.choices["DELIVER"], text,
                          GroundedArguments(draft.dialogue.inputs), fields, ask)
            return fields, ask.call_count

        name = {"quote": "unit-a"}
        for fields in ({}, {"subject": name}):
            self.assertEqual(({"to": name}, 1), bind("Deliver to unit-a.", fields, {"role": "object"}))
        for text, args in (("Use channel unit-a.", {"channel": name}),
                           ("Use subject unit-a.", {"subject": name}),
                           ("Deliver to unit-a and copy unit-b.", {}),
                           ("Deliver to unit-a.", {"to": {"from": "s1.identity"}})):
            self.assertEqual((deepcopy(args), 0), bind(text, args, None))
        self.assertEqual(({}, 1), bind("Never deliver to unit-a.", {}, {"role": "other"}))
        for decision in ({"role": "unclear"}, {"role": "object", "value": "invented"}, None):
            with self.assertRaises(ValueError):
                bind("Deliver to unit-a.", {}, decision)
