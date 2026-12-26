# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Use the requested failure extent even when other operations use the same signature."""
from copy import deepcopy
from itertools import product
import json
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from catalog_diagnostics import Phase, _PHASE
from source_control_review import review_control_policy
from source_outline import Block, Step
from source_regions import local_exhaustion, separate_regions
from source_sequence import build_program, resolve_blocks, source_sequence
from operation_graph import Call, Region
from test_policy_projection import fixture, projection


class RegionTests(TestCase):
    def test_collective_references_require_the_attached_attempt_group(self):
        for count, detached, trigger in product(
                (2, 4, 7), (False, True), ("If they all fail,", "Wenn sie alle fehlschlagen,",
                                          "Pokud ony všechny selžou,")):
            policy = f"up to {count} attempts 8 seconds apart."
            source = {"work": "Collect north-12." if detached else "Collect north-12 " + policy}
            if detached:
                source["limit"] = policy
            source["action"] = trigger + " archive and propagate the failure."
            work = Step("COLLECT", "work", "retry_limit" if detached else "retry_work")
            block = Block((work,), (Step("ARCHIVE", "action"),), None)
            with self.subTest(count=count, detached=detached, trigger=trigger):
                result, = resolve_blocks(None, [block], source, self.fail)
                self.assertEqual("propagate", result.disposition)

    def test_plural_does_not_borrow_a_policy_or_widen_its_scope(self):
        step = Step("COLLECT", "work", "retry_limit")
        notice = Step("ARCHIVE", "action")

        def verify(subject, *, count=3, between=None, work=(step,), policy=None):
            source = {"work": "Collect north-12.", "limit": policy or f"Try up to {count} times 7 seconds apart."}
            if between:
                source["between"] = between
            source["action"] = f"If {subject} fail, archive and continue."
            return resolve_blocks(None, [Block(work, (notice,), None)], source, self.fail)[0].disposition

        for subject in ("both attempts", "they both"):
            self.assertEqual("recover", verify(subject, count=2))
            with self.assertRaises(ValueError):
                verify(subject, count=3)
        for subject in ("they", "they all north", "they both all", "they all all", "they all 7", "they never all"):
            with self.subTest(subject=subject), self.assertRaises(ValueError):
                verify(subject)
        for changes in ({"between": "Inspect another resource."}, {"work": (step, step)},
                        {"work": (Step("COLLECT", "work"),)}, {"work": (Step("COLLECT", "work", "retry_other"),)},
                        {"policy": "Try north-44 up to 3 times 7 seconds apart."}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify("they all", **changes)

    def test_activation_scope_is_independent_of_position_and_disposition(self):
        forms = ("Only on exhaustion, warn hub-8.", "Po vyčerpání pokusů oznam hub-8.",
                 "Nach Ausschöpfung aller Versuche melde hub-8.")
        for prefix, repeated, suffix, trigger, disposition in product(
                range(3), range(1, 4), range(3), forms, ("propagate", "recover")):
            work = tuple(Step("OP", f"c{i}", "retry_c3" if prefix <= i < prefix + repeated else "once")
                         for i in range(prefix + repeated + suffix))
            handler = (Step("REPORT", "cx"),)
            blocks = separate_regions(None, [Block(work, handler, disposition)], {"cx": trigger}, self.fail)
            program = build_program(blocks, {"retry_c3": (8, 41)}, lambda s, _: Call(s.label, clause_id=s.clause))
            self.assertEqual(prefix + 1 + suffix, len(program))
            main = program[prefix]
            self.assertIsInstance(main, Region)
            self.assertEqual(disposition, main.disposition)
            self.assertEqual((Call("REPORT", clause_id="cx"),), main.failure)
            retry, = main.body
            self.assertEqual((8, 41), retry.retry)
            self.assertEqual(repeated, len(retry.body))
            calls = program[:prefix] + list(retry.body) + program[prefix + 1:]
            self.assertEqual([s.clause for s in work], [c.clause_id for c in calls])

    def test_quoted_partial_and_qualified_markers_are_not_scope_proofs(self):
        for text in ('Send "After exhaustion" to hub-8.', "After exhaustion of space, stop.",
                     "After exhaustion-or-error inform ops.", "After exhaustion or delay inform ops.",
                     "After exhaustion inform ops only if allowed.", "On exhaustion, when available, warn."):
            self.assertFalse(local_exhaustion(text), text)

    def test_global_scope_requires_evidence_and_scoped_outcome_sees_only_its_work(self):
        _, draft, clauses = fixture("Sample north-8. Sample south-7 up to 3 attempts 7 seconds apart. "
                                    "On failure deliver to desk-A.")
        first, retry = Step("SAMPLE", "c1"), Step("SAMPLE", "c2", "retry_c2")
        block = Block((first, retry), (Step("DELIVER", "c3"),), None)
        def resolve(vote):
            return separate_regions(draft.dialogue, [block], clauses, Mock(return_value=vote))
        for vote in ({}, None, {"protect": "unclear"}, {"protect": "retry_c1"}, {"protect": "all", "extra": 1}):
            with self.assertRaises(ValueError):
                resolve(vote)
        self.assertEqual([block], resolve({"protect": "all"}))
        split = resolve({"protect": "retry_c2"})
        def outcome(messages, schema, limit, phase):
            goal = json.loads(messages[-1]["content"])
            key, = goal["handlers"]
            self.assertEqual([{"operation": "SAMPLE", "clause": "c2"}], goal["handlers"][key]["protected"])
            return {key: {"effect": "unspecified", "clause": "none"}}
        result = resolve_blocks(draft.dialogue, split, clauses, outcome)
        self.assertIsNone(result[0].disposition)
        self.assertEqual("propagate", result[1].disposition)
        clauses["c3"] = "On any failure deliver to desk-A."
        self.assertEqual([block], separate_regions(None, [block], clauses, self.fail))

    def test_wider_sketch_fails_before_changing_a_single_bound(self):
        _, draft, clauses = fixture("Sample north-8. Sample south-7 up to 5 attempts 6 seconds apart. "
                                    "After exhaustion deliver to desk-A.")
        plan = draft.read('try:\n    SAMPLE("north-8")\n    with retry(attempts=2, delay=1):\n'
                          '        SAMPLE("south-7")\nexcept Failure:\n    DELIVER("desk-A")')
        original = deepcopy(plan)
        model = Mock(side_effect=[{"retry_c2": "region2"}])
        with self.assertRaisesRegex(ValueError, "exhaustion handler"):
            review_control_policy(plan, draft, clauses, model)
        self.assertEqual(original, plan)

    def test_unresolved_outcome_keeps_corroborated_actions_and_requires_fresh_review(self):
        _, draft, clauses = fixture("Sample mark-9 up to 5 attempts 6 seconds apart. After exhaustion deliver to amber-6.")
        requested = catalog.RequestedOperations(draft.dialogue)
        replies = [projection("retry_c1", "c1", "c2"), {"handler": "deliver to amber-6"}, {"action": "DELIVER"},
                   {"handler1": {"effect": "conditional", "clause": "c2"}},
                   {"c1": "unrelated", "c2": "unclear"}]
        with self.assertRaisesRegex(ValueError, "conditional"):
            source_sequence(draft, requested, {"SAMPLE"}, clauses, False, Mock(side_effect=replies),
                            protected=True, policies=draft.source_retries)
        self.assertEqual({"SAMPLE", "DELIVER"}, requested.confirmed_operations)
        self.assertIsNone(requested.expected_program)
        pending = requested.pending_program
        self.assertIsNone(pending[0].disposition)
        code = ('try:\n    with retry_c1():\n        SAMPLE("mark-9")\n'
                'except Failure:\n    DELIVER(destination="amber-6")')
        bad = draft.read(code + '\nDELIVER(destination="amber-6")')
        with self.assertRaises(ValueError):
            requested.complete_pending(bad["normalizedIntent"], requested.confirmed_operations, {})
        self.assertIs(pending, requested.pending_program)
        verified = draft.read(code)
        with self.assertRaisesRegex(ValueError, "reviewed outcome"):
            requested.complete_pending(verified["normalizedIntent"], requested.confirmed_operations, {})
        with self.assertRaisesRegex(ValueError, "reviewed outcome"):
            requested.check(verified["normalizedIntent"], requested.confirmed_operations)
        outcomes = review_control_policy(verified, draft, clauses, Mock(side_effect=[
            {"retry_c1": "region2"}, {"region1": {"effect": "unspecified", "clause": "none"}}]))
        requested.complete_pending(verified["normalizedIntent"], requested.confirmed_operations, outcomes)
        self.assertIsNone(requested.pending_program)
        self.assertEqual("propagate", requested.expected_program[0].disposition)
        with self.assertRaises(ValueError):
            requested.check(draft.read(code)["normalizedIntent"], requested.confirmed_operations)

    def test_private_counters_reuse_the_existing_host_vocabulary(self):
        self.assertEqual(Phase.RETRY, _PHASE["source declaration census"])
        for name in ("workflow launch evidence", "failure boundary evidence"):
            self.assertEqual(Phase.CONTROL, _PHASE[name])

    def test_full_repair_rechecks_unresolved_effect_and_cannot_drop_the_new_handler(self):
        data, _, clauses = fixture("Sample zone-9 up to 5 attempts 6 seconds apart. After exhaustion deliver to amber-6.")
        scope = dict(catalog.SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        answers = [scope, projection("retry_c1", "c1", "c2"), {"handler": "deliver to amber-6"},
                   {"action": "DELIVER"}, {"handler1": {"effect": "conditional", "clause": "c2"}},
                   {"c1": "unrelated", "c2": "unclear"}]
        sketch = ('try:\n    with retry_c1():\n        SAMPLE(resource="zone-9")\n'
                  'except Failure:\n    DELIVER(destination="amber-6")')
        review = [{"retry_c1": "region2"}, {"region1": {"effect": "unspecified", "clause": "none"}},
                  dict.fromkeys(clauses, "satisfied")]
        model = catalog.Model([*map(json.dumps, answers), sketch, *map(json.dumps, review)], selected=("SAMPLE",))
        result, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
        handler, = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("propagate", handler["disposition"])
        self.assertEqual("zone-9", handler["body"][0]["body"][0]["params"]["resource"])
        self.assertEqual("amber-6", handler["onFailure"][0]["params"]["destination"])
