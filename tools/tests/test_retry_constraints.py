# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Retry placement is a source constraint, independent from numeric suggestions in a sketch."""
from copy import deepcopy
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from catalog_diagnostics import Decision, observe_catalog
from source_control_review import review_control_policy
from source_guards import _instruction
from source_occurrences import reconcile_occurrences
from staged_profile import ClauseSelection


def fixture(text, names=("SAMPLE", "DELIVER")):
    data = catalog.inputs()
    for entry, name in zip(data["input"]["capabilityCatalog"], names, strict=True):
        entry["capability"] = name
    data["input"]["request"]["userText"] = text
    draft = catalog.catalog_draft(catalog.StagedDialogue(data))
    return draft, ClauseSelection(draft.dialogue).clauses


def repeated(call, attempts=2, delay=1):
    return f'with retry(attempts={attempts}, delay={delay}):\n    {call}\n'


def reconcile(draft, sketch):
    ask = Mock(return_value={"placement": "single retried operation"})
    return reconcile_occurrences(draft.read(sketch), draft.dialogue, ask)["normalizedIntent"]["workflows"][0]["body"]


def limits(region):
    return region["maxAttempts"], region["delaySeconds"]


class RetryConstraintTests(TestCase):
    def test_declaration_uncertainty_is_distinct_from_placement_ambiguity(self):
        draft, _ = fixture("Sample cell-41 at most 5 times, 7 seconds apart. Deliver package-8.")
        sketch = repeated('SAMPLE("cell-41")') * 2 + 'DELIVER("package-8")'
        unresolved = {"c1": "unclear", "c2": "other"}
        for replies, expected in (([{"placement": "unclear"}, unresolved], Decision.RETRY_COUNT_UNCLEAR),
                                  ([{"placement": "independent operations"}, {"occurrences": "different or unclear"}, unresolved],
                                   Decision.RETRY_COUNT_CONFLICT)):
            with self.subTest(expected=expected), observe_catalog() as trace:
                with self.assertRaises(ValueError):
                    reconcile_occurrences(draft.read(sketch), draft.dialogue, Mock(side_effect=replies))
                self.assertEqual({expected: 1}, trace.events)

    def test_incomplete_guard_policy_uses_an_active_conflict_counter(self):
        for source in ("Inspect cell-41 at most 5 times", "Inspect cell-41 7 seconds apart",
                       "Inspect cell-41 at most 3 times up to 5 attempts 7 seconds apart"):
            with self.subTest(source=source), observe_catalog() as trace:
                with self.assertRaisesRegex(ValueError, "unambiguous total"):
                    _instruction(source)
                self.assertEqual({Decision.RETRY_CONFLICT: 1}, trace.events)

    def test_one_valid_region_cannot_hide_a_second_missing_direct_policy(self):
        draft, clauses = fixture("Sample cell-41 at most 5 times, 7 seconds apart. "
                                 "Deliver package-8 at most 3 times, 4 seconds apart.")
        plan = draft.read('SAMPLE("cell-41")\n' + repeated('DELIVER("package-8")', 3, 4))
        original = deepcopy(plan)
        ask = Mock(return_value={"retry_c1": "available only", "retry_c2": "region1"})
        with self.assertRaisesRegex(ValueError, "direct retry"):
            review_control_policy(plan, draft, clauses, ask)
        self.assertEqual(original, plan)

    def test_normalize_only_a_proven_local_policy_before_comparing_survivors(self):
        rng = Random(860319)
        templates = ("Inspect {} at most {} times, {} seconds apart.",
                     "Zkontroluj {} maximálně {} pokusů, s odstupem {} sekund.",
                     "Prüfe {} höchstens {} Versuche, {} Sekunden Abstand.")
        for i in range(48):
            names = tuple(f"X{rng.getrandbits(42):X}" for _ in range(2))
            item, recipient = (f"id-{rng.getrandbits(32):x}" for _ in range(2))
            bounds = (rng.randint(5, 95), rng.randint(8, 3200))
            sentence = templates[i % len(templates)].format(item, *bounds)
            draft, _ = fixture(f"{sentence} Dispatch {recipient}.", names)
            first, second = names
            work = f'{first}("{item}")'
            send = f'{second}("{recipient}")\n'
            a, b = repeated(work), repeated(work, 3, 5)
            for left, right in ((a, b), (b, a)):
                with self.subTest(case=i, order=left[:29]), observe_catalog() as trace:
                    source = draft.read(left + right + send)
                    initial = deepcopy(source)
                    ask = Mock(return_value={"placement": "single retried operation"})
                    plan = reconcile_occurrences(source, draft.dialogue, ask)
                    region, last = plan["normalizedIntent"]["workflows"][0]["body"]
                    operation, = region["body"]
                    self.assertEqual((first, {"resource": item}), (operation["capability"], operation["params"]))
                    self.assertEqual((second, {"destination": recipient}), (last["capability"], last["params"]))
                    self.assertEqual(bounds, limits(region))
                    self.assertEqual({Decision.RETRY_RESOLVED: 1}, trace.events)
                    ask.assert_called_once()
                    self.assertEqual(initial, source)
                with self.subTest(case=i, order="unresolved"), observe_catalog() as trace:
                    with self.assertRaisesRegex(ValueError, "retry placement"):
                        reconcile(draft, left + send + right)
                    self.assertEqual({Decision.RETRY_PLACEMENT_AMBIGUOUS: 1}, trace.events)

    def test_distinct_coverage_eliminates_a_region_that_would_repeat_unrelated_work(self):
        draft, clauses = fixture("Sample unit-3 at most 5 times, 11 seconds apart. "
                                 "Deliver bin-7 at most 4 times, 18 seconds apart.")
        # Preserving the first SAMPLE would leave two direct policies and
        # only one retry region enclosing both operations.
        sketch = repeated('SAMPLE("unit-3")\n    DELIVER("bin-7")') + repeated('SAMPLE("unit-3")')
        a, b = reconcile(draft, sketch)
        self.assertEqual([("DELIVER", (4, 18)), ("SAMPLE", (5, 11))],
                         [(x["body"][0]["capability"], limits(x)) for x in (a, b)])
        original = draft.read(sketch)
        invalid = deepcopy(original)
        model = Mock()
        with self.assertRaisesRegex(ValueError, "active source policy"):
            review_control_policy(invalid, draft, clauses, model)
        self.assertEqual(original, invalid)
        model.assert_not_called()

    def test_ownership_edge_must_be_forced_across_all_complete_matchings(self):
        text = ("Sample cell-41 at most 5 times, 7 seconds apart. Deliver package-8. "
                "Try at most 3 times, 4 seconds apart.")
        first = repeated('SAMPLE("cell-41")')
        second = repeated('SAMPLE("cell-41")', 8, 6)
        other = repeated('DELIVER("package-8")', 3, 4)
        draft, _ = fixture(text)
        # Both regions could use the detached policy but only one can
        # claim it. The direct policy must therefore belong to SAMPLE.
        direct, detached = reconcile(draft, first + second + other)
        self.assertEqual(((5, 7), (3, 4)), (limits(direct), limits(detached)))
        alternatives = (text + " Try at most 9 times, 6 seconds apart.",
                        "Sample cell-41. Try at most 5 times, 7 seconds apart. "
                        "Deliver package-8. Try at most 3 times, 4 seconds apart.")
        for source in alternatives:
            draft, _ = fixture(source)
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "retry placement"):
                reconcile(draft, first + second + other)

    def test_preflight_cannot_merge_different_arms_or_delete_a_required_producer(self):
        draft, _ = fixture("Sample cell-41 at most 5 times, 7 seconds apart. Deliver package-8.")
        copy = repeated('SAMPLE("cell-41")')
        sketch = ('v = SAMPLE("cell-41")\n' + copy + 'DELIVER("package-8", content=v)')
        with observe_catalog() as trace, self.assertRaisesRegex(ValueError, "retry placement"):
            reconcile(draft, sketch)
        self.assertEqual({Decision.RETRY_INFEASIBLE: 1}, trace.events)
        arm = ''.join('    ' + line for line in copy.splitlines(True))
        # Neither the ordinary nor the error path may be erased to favor a placement.
        with self.assertRaisesRegex(ValueError, "retry placement"):
            reconcile(draft, 'try:\n' + arm + 'except Failure:\n' + arm)

    def test_recovered_copy_still_requires_independent_source_review(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = "Sample port-9 at most 5 times, 10 seconds apart. Deliver leaf-6."
        work = 'SAMPLE("port-9")'
        sketch = repeated(work) + repeated(work, 3, 4) + 'DELIVER("leaf-6")'
        replies = [dict(catalog.SCOPE, **{"bounded retry": "c1"}), {"ordinary": []}, sketch,
                   {"placement": "single retried operation"}, {"s1": "c1", "s3": "c2"},
                   {"resource": "port-9"}, {"destination": "leaf-6", "content": None},
                   {"retry_c1": "region1"}, {"c1": "satisfied", "c2": "satisfied"}]
        model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
        result, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
        first, last = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual((5, 10), limits(first))
        self.assertEqual({"destination": "leaf-6"}, last["params"])
        self.assertIn("Candidate Intent:", model.calls[-1]["messages"][-1]["content"])

    def test_scoped_row_policies_cover_exactly_one_column_each(self):
        draft, clauses = fixture("Sample item-1. Deliver package-1. Sample item-2. Deliver package-2. "
                                 "Try at most 5 times, 10 seconds apart. Try at most 3 times, 7 seconds apart.")
        code = ''.join(repeated(f'SAMPLE("item-{i}")') + repeated(f'DELIVER("package-{i}")') for i in (1, 2))
        plan = draft.read(code)
        saved = deepcopy(plan)
        with self.assertRaisesRegex(ValueError, "same retry"):
            review_control_policy(plan, draft, clauses, Mock(return_value={"retry_c5": "region1", "retry_c6": "region3"}),
                                  record_count=2)
        self.assertEqual(saved, plan)
        review_control_policy(plan, draft, clauses, Mock(return_value={"retry_c5": "region3", "retry_c6": "region2"}),
                              record_count=2)
        rows = plan["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([(5, 10), (3, 7)] * 2, list(map(limits, rows)))
        invalid = deepcopy(plan)
        invalid["normalizedIntent"]["workflows"][0]["body"][2:] = [rows[3], rows[2]]
        ask = Mock()
        with self.assertRaisesRegex(ValueError, "boundary"):
            review_control_policy(invalid, draft, clauses, ask, record_count=2)
        ask.assert_not_called()

    def test_failed_outcome_validation_leaves_all_original_bounds_unchanged(self):
        draft, clauses = fixture("Sample unit-3 up to 5 attempts 6 seconds apart. On failure deliver to rack-9.")
        proposal = draft.read('try:\n    with retry(attempts=3, delay=1):\n        SAMPLE("unit-3")\n'
                              'except Failure:\n    DELIVER("rack-9")')
        saved = deepcopy(proposal)
        ask = Mock(side_effect=[{"retry_c1": "region2"}, {"region1": {"effect": "conditional", "clause": "c2"}}])
        with self.assertRaisesRegex(ValueError, "conditional"):
            review_control_policy(proposal, draft, clauses, ask)
        self.assertEqual(saved, proposal)

    def test_guarded_instruction_preserves_the_original_quoted_data(self):
        for start, end in (('"', '"'), ('„', '“'), ('«', '»'), ('「', '」')):
            data = "Send " + start + "up to 8 attempts, 9 seconds apart" + end
            with self.subTest(data=data):
                value = _instruction(data)
                self.assertEqual((data, None), (value.text, value.retry))
                value = _instruction(data + " up to 3 attempts, 4 seconds apart")
                self.assertEqual((data, (3, 4)), (value.text, value.retry))
                value = _instruction(data + " up to 4 attempts with 7 seconds between attempts")
                self.assertEqual((data, (4, 7)), (value.text, value.retry))
                with self.assertRaisesRegex(ValueError, "unambiguous"):
                    _instruction(data + " up to 3 attempts")
