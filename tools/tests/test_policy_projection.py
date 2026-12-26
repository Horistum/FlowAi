# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""A projected retry and its exhaustion handler cannot consume other source commands."""
from copy import deepcopy
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from source_outline import policy_anchors, read_blocks
from staged_profile import ClauseSelection


def fixture(source, names=("SAMPLE", "DELIVER")):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = source
    for row, name in zip(data["input"]["capabilityCatalog"], names, strict=True):
        row["capability"] = name
    draft = catalog.catalog_draft(catalog.StagedDialogue(data))
    return data, draft, ClauseSelection(draft.dialogue).clauses


def projection(key, work, handler, names=("SAMPLE", "DELIVER")):
    return {key: {"workClause": work, "work": names[0],
                  "exhaustionClause": handler, "onExhaustion": names[1]}}


def read(draft, clauses, ask, *, protected=True, manual=False):
    labels = {key: choice.row() for key, choice in draft.choices.items()}
    return read_blocks(draft, clauses, labels, labels, protected, draft.source_retries, False, manual, ask)


class PolicyProjectionTests(TestCase):
    def test_two_declarations_of_one_capability_cannot_collapse_to_one_anchor(self):
        rng = Random(231407)
        forms = (("Read", "up to 4 attempts, 9 seconds apart.", "After exhaustion notify"),
                 ("Prüfe", "höchstens 4 Versuche, 9 Sekunden Abstand.", "Bei Fehler melde"),
                 ("Ověř", "maximálně 4 pokusy, s odstupem 9 sekund.", "Po vyčerpání pokusů oznam"))
        for i in range(24):
            names = tuple(f"X{rng.getrandbits(44):x}" for _ in range(2))
            verb, limits, recovery = forms[i % len(forms)]
            item, other, recipient = (f"id-{rng.getrandbits(38):x}" for _ in range(3))
            pair = [f"{verb} {item} {limits}", f"{recovery} {recipient}."]
            for prior in (True, False):
                work, handler = ("c2", "c3") if prior else ("c1", "c2")
                packet = projection("retry_" + work, work, handler, names)
                for extra in (other, item):
                    with self.subTest(case=i, before=prior, repeated=extra == item):
                        sentences = pair.copy()
                        sentences.insert(0 if prior else 2, f"{verb} {extra}.")
                        _, draft, clauses = fixture(" ".join(sentences), names)
                        self.assertEqual({"retry_" + work: (4, 9)}, draft.source_retries)
                        self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries,
                                                         Mock(return_value=packet)))

    def test_anchor_cannot_borrow_a_direct_command_or_discard_an_extra_handler(self):
        source = ("Sample alpha-8 up to 5 attempts, 6 seconds apart. "
                  "After exhaustion deliver to amber-6. On failure deliver to teal-9.")
        _, draft, clauses = fixture(source)
        for target in ("c1", "c2", "c3"):
            ask = Mock(return_value=projection("retry_c1", "c1", target))
            self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries, ask))
            spec = ask.call_args.args[1]["properties"]["retry_c1"]["properties"]
            self.assertNotIn("c1", spec["exhaustionClause"]["enum"])
            self.assertEqual(["c1", "unresolved"], spec["workClause"]["enum"])

    def test_a_full_outline_must_preserve_multiplicity_before_pinning_an_order(self):
        _, draft, clauses = fixture("Sample edge-1. Sample edge-1. Sample node-4 up to 3 attempts 7 seconds apart.")
        original = {"ordinary": [{"operation": "SAMPLE", "clause": key,
                                  "policy": "retry_c3" if key == "c3" else "once"} for key in clauses]}
        blocks = read(draft, clauses, Mock(return_value=original), protected=False)
        self.assertEqual(["c1", "c2", "c3"], [step.clause for step in blocks[0].ordinary])
        for index in (0, 1, 2):
            for duplicate in (True, False):
                changed = deepcopy(original)
                if duplicate:
                    changed["ordinary"].append(original["ordinary"][index])
                else:
                    changed["ordinary"].pop(index)
                self.assertIsNone(read(draft, clauses, Mock(return_value=changed), protected=False))

    def test_confirmed_controls_and_background_do_not_fund_work(self):
        source = ("Manual workflow launch. hub-8 is nearby. Never sample hub-9. Sample jet-8. "
                  "Try at most 5 times, 6 seconds apart. After exhaustion deliver to board-6.")
        _, draft, clauses = fixture(source)
        packet = projection("retry_c5", "c4", "c6")
        ask = Mock(return_value=packet)
        block, = read(draft, clauses, ask, manual=True)
        self.assertEqual(["c4"], [step.clause for step in block.ordinary])
        self.assertEqual(["c6"], [step.clause for step in block.handlers])
        self.assertEqual(1, ask.call_count)

    def test_short_labels_need_independent_evidence_and_cannot_create_a_trigger(self):
        source = ("Area zone-7. Launch job-4. Sample jet-8 up to 5 attempts, 6 seconds apart. "
                  "After exhaustion deliver to board-6.")
        _, draft, clauses = fixture(source)
        draft.dialogue.inputs["previousResponse"] = {"summary": "an earlier suggestion"}
        packet = projection("retry_c3", "c3", "c4")
        proof = {"c1": "background only", "c2": "manual trigger only"}
        ask = Mock(side_effect=[packet, proof])
        block, = read(draft, clauses, ask, manual=True)
        self.assertEqual(["c3"], [step.clause for step in block.ordinary])
        self.assertEqual(2, ask.call_count)
        messages, schema, _, _ = ask.call_args.args
        self.assertEqual({"c1": "Area zone-7.", "c2": "Launch job-4."}, json.loads(messages[1]["content"]))
        self.assertEqual({"c1", "c2"}, schema["properties"].keys())
        self.assertNotIn("earlier suggestion", str(messages))
        self.assertNotIn("retry_c3", str(messages))
        self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries,
                                         Mock(side_effect=[packet, proof])))

    def test_a_rejected_omission_cannot_be_reclassified_by_the_full_outline(self):
        _, draft, clauses = fixture("Check ground-8. Sample jet-8 up to 5 attempts, 6 seconds apart. "
                                    "After exhaustion deliver to board-6.")
        packet = projection("retry_c2", "c2", "c3")
        short = {"ordinary": [{"operation": "SAMPLE", "clause": "c2", "policy": "retry_c2"}],
                 "onFailure": [{"operation": "DELIVER", "clause": "c3"}]}
        for answer in (None, {}, {"c1": "requested work"}, {"c1": "unclear"}, {"c1": ["background only"]},
                       {"c1": "background only", "c2": "requested work"}):
            with self.subTest(answer=answer):
                ask = Mock(side_effect=[packet, answer, short])
                self.assertIsNone(read(draft, clauses, ask))
                self.assertEqual(3, ask.call_count)
        complete = deepcopy(short)
        complete["ordinary"].insert(0, {"operation": "SAMPLE", "clause": "c1", "policy": "once"})
        repaired, = read(draft, clauses, Mock(side_effect=[packet, {"c1": "requested work"}, complete]))
        self.assertEqual(["c1", "c2"], [step.clause for step in repaired.ordinary])

    def test_projection_declines_omitted_longer_commands_with_the_same_action(self):
        _, draft, clauses = fixture("Sample the current location. Sample node-4 up to 3 attempts 7 seconds apart. "
                                    "After exhaustion deliver to amber-6.")
        packet = projection("retry_c2", "c2", "c3")
        self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries, Mock(return_value=packet)))

    def test_qualifier_words_inside_identifiers_and_quoted_data_do_not_suppress_commands(self):
        for value in ("no-7", "if-4", "ne-42", "nicht-1", "tag-without-x", '"never sample"'):
            with self.subTest(value=value):
                source = (f"Sample {value}. Sample node-4 up to 3 attempts 7 seconds apart. "
                          "After exhaustion deliver to amber-6.")
                _, draft, clauses = fixture(source)
                ask = Mock(return_value=projection("retry_c2", "c2", "c3"))
                self.assertIsNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries, ask))
                self.assertEqual(1, ask.call_count)
        _, draft, clauses = fixture("Avoid no-7. Sample node-4 up to 3 attempts 7 seconds apart. "
                                    "After exhaustion deliver to amber-6.")
        ask = Mock(return_value=projection("retry_c2", "c2", "c3"))
        self.assertIsNotNone(policy_anchors(draft, clauses, draft.choices, draft.source_retries, ask))
        self.assertEqual(1, ask.call_count)

    def test_full_catalog_repairs_an_incomplete_projection_before_binding_or_review(self):
        source = ("Sample alpha-8. Sample beta-9 up to 5 attempts 6 seconds apart. "
                  "After exhaustion deliver to amber-6 and propagate the failure.")
        data, _, clauses = fixture(source)
        scope = dict(catalog.SCOPE, **{"bounded retry": "c2", "failure-only work": "c3"})
        anchor = projection("retry_c2", "c2", "c3")
        complete = {"ordinary": [{"operation": "SAMPLE", "clause": "c1", "policy": "once"},
                                 {"operation": "SAMPLE", "clause": "c2", "policy": "retry_c2"}],
                    "onFailure": [{"operation": "DELIVER", "clause": "c3"}]}
        replies = [scope, anchor, complete, {"resource": "alpha-8"}, {"resource": "beta-9"},
                   {"destination": "amber-6", "content": None}, dict.fromkeys(clauses, "satisfied")]
        model = catalog.Model(list(map(json.dumps, replies)))
        proposal, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
        initial, protected = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(("SAMPLE", {"resource": "alpha-8"}), (initial["capability"], initial["params"]))
        self.assertEqual(("attempt", "propagate"), (protected["kind"], protected["disposition"]))
        retry, = protected["body"]
        self.assertEqual(("retry", 5, 6), (retry["kind"], retry["maxAttempts"], retry["delaySeconds"]))
        sampled, = retry["body"]
        self.assertEqual(("SAMPLE", {"resource": "beta-9"}), (sampled["capability"], sampled["params"]))
        handler, = protected["onFailure"]
        self.assertEqual(("DELIVER", {"destination": "amber-6"}), (handler["capability"], handler["params"]))
