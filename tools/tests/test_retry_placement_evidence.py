# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Synthetic source-order, ownership and ambiguity checks across bounded retries."""
from copy import deepcopy
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from source_control_review import review_control_policy
from source_occurrences import reconcile_occurrences, remove_copies
from source_retry import only_retry_policy, source_retries
from source_sequence import source_sequence
from staged_profile import ClauseSelection


def fixture(text):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = text
    draft = catalog.catalog_draft(catalog.StagedDialogue(data))
    return draft, ClauseSelection(draft.dialogue).clauses


class RetryPlacementTests(TestCase):
    def test_only_the_surviving_order_is_rebound_and_reviewed_by_the_catalog_author(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample point-91 up to 4 attempts, 9 seconds apart. Deliver note-71 after sample.")
        retry = 'with retry_c1():\n    SAMPLE("point-91")\n'
        sketch = retry + 'DELIVER("note-71")\n' + retry
        replies = [dict(catalog.SCOPE, **{"bounded retry": "c1"}), {"ordinary": []}, sketch,
                   {"placement": "single retried operation"}, {"s1": "c1", "s2": "c2"},
                   {"resource": "point-91"}, {"destination": "note-71", "content": None},
                   {"retry_c1": "region1"}, {"c1": "satisfied", "c2": "satisfied"}]
        model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
        result, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
        first, second = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(("retry", 4, 9), (first["kind"], first["maxAttempts"], first["delaySeconds"]))
        self.assertEqual([{"resource": "point-91"}], [item["params"] for item in first["body"]])
        self.assertEqual(("DELIVER", {"destination": "note-71"}), (second["capability"], second["params"]))
        self.assertIn("For each source clause", model.calls[-1]["messages"][0]["content"])

    def test_relative_order_selects_a_unique_placement_or_leaves_the_dispute_open(self):
        rng = Random(8821733)
        languages = (("Inspect", "Dispatch", "before", "after", "at most {} times, {} seconds apart"),
                     ("Zkontroluj", "Odešli", "před", "po", "maximálně {} pokusů, s odstupem {} sekund"),
                     ("Prüfe", "Sende", "vor", "nach", "höchstens {} Versuche, {} Sekunden Abstand"))
        for index in range(24):
            verb, other, before, after, policy = languages[index % len(languages)]
            item, target = [f"v-{rng.getrandbits(44):x}" for _ in range(2)]
            first, second = [f"OP{rng.getrandbits(32):X}" for _ in range(2)]
            data = catalog.inputs()
            read, send = data["input"]["capabilityCatalog"]
            read.update(capability=first, description=verb)
            send.update(capability=second, description=other)
            limits = (rng.randint(5, 90), rng.randint(5, 600))
            audit = f"log-{index}"
            retry = f'with retry_c1():\n    {first}("{item}")\n'
            sketch = retry + f'{second}("{target}")\n' + retry
            if index % 2:
                sketch = ('try:\n' + ''.join('    ' + line for line in sketch.splitlines(True))
                          + f'except Failure:\n    {second}("{audit}")\n    raise')
            for direction in (before, after, None):
                suffix = f" {direction} {verb.casefold()}" if direction else ""
                data["input"]["request"]["userText"] = (
                    f"{verb} {item} {policy.format(*limits)}. {other} {target}{suffix}.")
                if index % 2:
                    data["input"]["request"]["userText"] += f" On failure {other} {audit} and rethrow the error."
                draft = catalog.catalog_draft(catalog.StagedDialogue(data))
                original = draft.read(sketch)
                saved = deepcopy(original)
                ask = Mock(return_value={"placement": "single retried operation"})
                with self.subTest(case=index, direction=direction):
                    if direction is None:
                        with self.assertRaisesRegex(ValueError, "retry placement"):
                            reconcile_occurrences(original, draft.dialogue, ask)
                    else:
                        result = reconcile_occurrences(original, draft.dialogue, ask)
                        body = result["normalizedIntent"]["workflows"][0]["body"]
                        if index % 2:
                            self.assertEqual("propagate", body[0]["disposition"])
                            self.assertEqual({"destination": audit}, body[0]["onFailure"][0]["params"])
                            body = body[0]["body"]
                        repeated, ordinary = body if direction == after else reversed(body)
                        self.assertEqual(limits, (repeated["maxAttempts"], repeated["delaySeconds"]))
                        self.assertEqual({"resource": item}, repeated["body"][0]["params"])
                        self.assertEqual({"destination": target}, ordinary["params"])
                    ask.assert_called_once()
                    self.assertEqual(saved, original)

    def test_unclaimed_misplaced_and_broadened_retry_regions_are_rejected_before_mutation(self):
        draft, clauses = fixture("Sample unit-17 up to 4 attempts 11 seconds apart. Deliver note-28.")
        primary = 'SAMPLE("unit-17")\n'
        other = 'DELIVER("note-28")\n'
        retry = 'with retry(attempts=2, delay=1):\n    '
        for sketch, region in ((retry + primary + other, "available only"),
                               (primary + retry + other, "region1"),
                               (retry + primary + '    ' + other, "region1"),
                               (retry + primary + retry + other, "region1")):
            plan = draft.read(sketch)
            saved = deepcopy(plan)
            with self.subTest(sketch=sketch, alignment=region), self.assertRaisesRegex(ValueError, "retry"):
                review_control_policy(plan, draft, clauses, Mock(return_value={"retry_c1": region}))
            self.assertEqual(saved, plan)
        valid = draft.read(retry + primary + other)
        review_control_policy(valid, draft, clauses, Mock(return_value={"retry_c1": "region1"}))
        region = valid["normalizedIntent"]["workflows"][0]["body"][0]
        self.assertEqual((4, 11), (region["maxAttempts"], region["delaySeconds"]))

    def test_compact_outline_cannot_reassign_an_inline_bound_or_lock_in_extra_work(self):
        draft, clauses = fixture("Sample unit-17 up to 4 attempts 11 seconds apart. Deliver note-28.")
        for first, second in (("once", "retry_c1"), ("retry_c1", "retry_c1")):
            selection = catalog.RequestedOperations(draft.dialogue)
            ask = Mock(return_value={"ordinary": [
                {"operation": "SAMPLE", "clause": "c1", "policy": first},
                {"operation": "DELIVER", "clause": "c2", "policy": second}]})
            self.assertIsNone(source_sequence(draft, selection, {"SAMPLE", "DELIVER"}, clauses, False, ask,
                                              protected=False, policies=draft.source_retries))
            self.assertIsNone(selection.expected_program)
            ask.assert_called_once()

    def test_an_explicit_group_may_retry_together_and_display_text_is_not_a_policy(self):
        text = "Sample unit-17 and deliver note-28 together up to 4 attempts, 11 seconds apart."
        draft, clauses = fixture(text)
        plan = draft.read('with retry_c1():\n    SAMPLE("unit-17")\n    DELIVER("note-28")')
        review_control_policy(plan, draft, clauses, Mock(return_value={"retry_c1": "region1"}))
        for start, end in (('"', '"'), ('„', '“'), ('«', '»'), ('`', '`')):
            data = start + "up to 8 attempts 13 seconds apart" + end
            self.assertFalse(only_retry_policy(data))
            self.assertEqual({}, source_retries({"c1": "Display " + data}))
            self.assertEqual({"retry_c1": (4, 11)}, source_retries({"c1": "Display " + data + " " + text}))
        self.assertEqual({}, source_retries({"c1": 'Display "up to 8 attempts" 13 seconds apart.'}))

    def test_expanded_procedures_require_active_evidence_even_with_identical_bounds(self):
        draft, clauses = fixture("Sample unit-17. Sample unit-21. Try up to 4 attempts, 11 seconds apart.")
        plan = draft.read('with retry_c3():\n    SAMPLE("unit-17")\nwith retry_c3():\n    SAMPLE("unit-21")')
        active = Mock(return_value={"retry_c3": "region1"})
        with self.assertRaisesRegex(ValueError, "active source policy"):
            review_control_policy(plan, draft, clauses, active)
        with self.assertRaisesRegex(ValueError, "active source policy"):
            review_control_policy(plan, draft, clauses, Mock(return_value={"retry_c3": "available only"}),
                                  record_count=2)
        with self.assertRaisesRegex(ValueError, "active source policy"):
            review_control_policy(plan, draft, clauses, active, record_count=3)
        review_control_policy(plan, draft, clauses, active, record_count=2)

    def test_repeated_objects_do_not_establish_a_unique_source_order(self):
        draft, _ = fixture("Sample item-36 up to 4 attempts, 11 seconds apart. Deliver item-36 after sample.")
        repeated = 'with retry_c1():\n    SAMPLE("item-36")\n'
        plan = draft.read(repeated + 'DELIVER("item-36")\n' + repeated)
        with self.assertRaisesRegex(ValueError, "retry placement"):
            reconcile_occurrences(plan, draft.dialogue, Mock(return_value={"placement": "single retried operation"}))

    def test_disputed_copy_needs_a_catalog_definition_and_does_not_destroy_a_live_producer(self):
        draft, _ = fixture("Sample unit-17 up to 4 attempts 11 seconds apart. Deliver note-28.")
        retry = 'with retry_c1():\n    SAMPLE("unit-17")\n'
        repeated = draft.read(retry + retry)
        del draft.dialogue.capabilities["SAMPLE"]["description"]
        ask = Mock()
        with self.assertRaisesRegex(ValueError, "catalog"):
            reconcile_occurrences(repeated, draft.dialogue, ask)
        ask.assert_not_called()
        plan = draft.read('v = SAMPLE("unit-17")\nDELIVER("note-28", content=v)')
        producer, consumer = plan["normalizedIntent"]["workflows"][0]["body"]
        producer["id"] = "step-42"
        consumer["requires"] = ["step-42"]
        consumer["params"]["content"] = "ref:step_42"
        with self.assertRaisesRegex(ValueError, "producer explicitly"):
            remove_copies(plan, {"step-42"})
