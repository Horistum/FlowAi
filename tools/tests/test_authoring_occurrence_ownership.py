# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Mutate repaired operations independently of their allocated IDs and retry counts."""
from copy import deepcopy
from itertools import combinations
from unittest import TestCase
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import RequestedOperations, catalog_draft
from operation_graph import Call
from source_operands import review_source_operands
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def inventory(text, *, answers=(), context=None):
    data = inputs()
    data["input"]["request"].update(userText=text, context=context or {})
    data["input"]["userAnswers"] = list(answers)
    move, send = data["input"]["capabilityCatalog"]
    move.update(capability="RELOCATE", description="Move a batch between storage areas",
                requiredParams=["origin", "destination"], optionalParams=["batch", "lot", "note"],
                authoringAliases={"batch": ["lot"]})
    send.update(capability="RELAY", description="Forward a notice", category="communication",
                requiredParams=[], optionalParams=["to", "channel"])
    return catalog_draft(StagedDialogue(data))


class OccurrenceOwnershipTests(TestCase):
    def test_handler_with_no_retry_retains_its_own_scope_and_recipient(self):
        draft = inventory("Relocate cargo-43 from left bay to rear dock. On failure relay to watch-78 and recover.")
        selection = RequestedOperations(draft.dialogue)
        clauses = ClauseSelection(draft.dialogue).clauses
        outline = {"ordinary": [{"operation": "RELOCATE", "clause": "c1"}],
                   "onFailure": [{"operation": "RELAY", "clause": "c2"}]}
        model = Mock(side_effect=[outline, {"origin": "left bay", "destination": "rear dock",
                                           "batch": "cargo-43", "note": None},
                                  {"to": "watch-78", "channel": None}])
        proposal, names = source_sequence(draft, selection, {"RELOCATE", "RELAY"}, clauses,
                                          False, model, protected=True)
        intent = proposal["normalizedIntent"]
        selection.check(intent, names)
        for mutation in ("exchange", "redirect", "outcome"):
            with self.subTest(mutation=mutation), self.assertRaisesRegex(ValueError, "source"):
                changed = deepcopy(intent)
                region, = changed["workflows"][0]["body"]
                if mutation == "exchange":
                    region["body"], region["onFailure"] = region["onFailure"], region["body"]
                elif mutation == "redirect":
                    region["onFailure"][0]["params"]["to"] = "cargo-43"
                else:
                    region["disposition"] = "propagate"
                selection.check(changed, names)
        selection.check(intent, names)

    def test_each_required_phrase_and_aliased_operand_survives_a_repair(self):
        text = "Relocate cargo-43 from left bay to rear dock with care."
        draft = inventory(text)
        selection = RequestedOperations(draft.dialogue)
        names = {"RELOCATE"}
        selection.pin_program((Call("RELOCATE", text),), names)
        intent = draft.read('RELOCATE(origin="left bay", destination="rear dock", batch="cargo-43", note="care")')[
            "normalizedIntent"]
        selection.check(intent, names)
        for a, b in combinations(("origin", "destination", "batch"), 2):
            changed = deepcopy(intent)
            params = changed["workflows"][0]["body"][0]["params"]
            params[a], params[b] = params[b], params[a]
            with self.subTest(fields=(a, b)), self.assertRaisesRegex(ValueError, "source"):
                selection.check(changed, names)
        node, = intent["workflows"][0]["body"]
        node["id"] = "moved"
        params = node["params"]
        del params["note"]  # An optional interpretation can still be corrected.
        params["lot"] = params.pop("batch")
        selection.check(intent, names)
        params["batch"] = "left bay"
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            selection.check(intent, names)

    def test_explicit_channels_do_not_move_between_failure_handlers(self):
        rows = [("crate-19", "#north"), ("case-81", "#south")]
        for order in (rows, rows[::-1]):
            draft = inventory(" ".join(f"Relocate {item} from ramp to dock up to 3 attempts 8 seconds apart. "
                                       f"On failure relay to channel {channel} and recover." for item, channel in order))
            clauses = ClauseSelection(draft.dialogue).clauses
            selection = RequestedOperations(draft.dialogue)
            answers = [{f"retry_c{i}": {"work": "RELOCATE", "workClause": f"c{i}",
                                         "onExhaustion": "RELAY", "exhaustionClause": f"c{i+1}"} for i in (1, 3)}]
            for item, channel in order:
                answers.extend([{"origin": "ramp", "destination": "dock", "batch": item, "note": None},
                                {"channel": channel, "to": None}])
            proposal, names = source_sequence(draft, selection, {"RELOCATE", "RELAY"}, clauses, False,
                                              Mock(side_effect=answers), protected=True, policies=draft.source_retries)
            intent = proposal["normalizedIntent"]
            review_source_operands(draft.dialogue, intent, clauses, Mock(side_effect=[]))
            selection.check(intent, names)
            first, second = [region["onFailure"][0] for region in intent["workflows"][0]["body"]]
            self.assertEqual([channel for _, channel in order], [node["params"]["channel"] for node in (first, second)])
            for forbidden in ({}, first["params"], {"to": order[1][1]}):
                second["params"] = forbidden
                with self.subTest(order=order, params=forbidden), self.assertRaisesRegex(ValueError, "source"):
                    selection.check(intent, names)

    def test_an_unrelated_followup_cannot_authorize_sibling_reuse(self):
        text = "Relay to team-89. Relay a summary."
        for question, answer, context, valid in (
                ("Who should it go to?", "team-89", {}, True),
                ("Which batch?", "team-89", {}, False),
                ("Which batch?", "unrelated", {}, False),
                ("Which batch?", "unrelated", {"to": "team-89"}, True),
                ("Which batch?", "unrelated", {"batch": "team-89"}, False)):
            draft = inventory(text, answers=[{"question": question, "answer": answer}], context=context)
            selection = RequestedOperations(draft.dialogue)
            names = {"RELAY"}
            selection.pin_program(tuple(Call("RELAY", s) for s in ClauseSelection(draft.dialogue).clauses.values()), names)
            intent = draft.read('RELAY(to="team-89")\nRELAY(to="team-89")')["normalizedIntent"]
            with self.subTest(question=question, answer=answer, context=context):
                if valid:
                    selection.check(intent, names)
                else:
                    with self.assertRaisesRegex(ValueError, "different source occurrence"):
                        selection.check(intent, names)
