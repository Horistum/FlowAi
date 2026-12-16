# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Source-backed duplicate resolution never repoints data or removes independent error paths."""
import sys
import unittest
from copy import deepcopy
from itertools import product
from unittest.mock import Mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_draft
from record_integrity import occurrences
from source_occurrences import reconcile_occurrences
from staged_profile import StagedDialogue
from test_catalog_author import inputs


class SourceOccurrenceTests(unittest.TestCase):
    def setUp(self):
        self.request()

    def request(self, text=None):
        data = inputs()
        if text:
            data["input"]["request"]["userText"] = text
        self.dialogue = StagedDialogue(data)
        self.draft = catalog_draft(self.dialogue)

    def revise(self, program, *answers):
        packets = iter(answers)
        original = self.draft.read(program)
        result = reconcile_occurrences(original, self.dialogue, lambda *args: next(packets))
        return result["normalizedIntent"]["workflows"][0]["body"]

    def test_removing_a_redundant_operation_splices_only_its_ordering_edge(self):
        source = 'SAMPLE("node-blue")\nSAMPLE("node-blue")\nDELIVER("observer")'
        body = self.revise(source, {"occurrences": "1"}, {"occurrence1": "s1"})
        self.assertEqual(["s1", "s3"], [node["id"] for node in body])
        self.assertEqual(["s1"], body[1]["requires"])
        body = self.revise(source, {"occurrences": "2"})
        self.assertEqual(["s1", "s2", "s3"], [node["id"] for node in body])

    def test_a_referenced_producer_and_a_handler_do_not_disappear(self):
        source = 'SAMPLE("node-blue")\nv = SAMPLE("node-blue")\nDELIVER("observer", content=v)'
        with self.assertRaisesRegex(ValueError, "producer explicitly"):
            self.revise(source, {"occurrences": "1"}, {"occurrence1": "s1"})
        body = self.revise('try:\n    SAMPLE("node-blue")\nexcept Failure:\n    SAMPLE("node-blue")')
        self.assertEqual("attempt", body[0]["kind"])
        self.assertEqual(1, len(body[0]["onFailure"]))

    def test_an_uncertain_count_does_not_authorize_deletion(self):
        with self.assertRaisesRegex(ValueError, "clarification or correction"):
            self.revise('SAMPLE("node-blue")\nSAMPLE("node-blue")', {"occurrences": "different or unclear"})

    def test_duplicate_expansions_preserve_order_and_the_actual_retry(self):
        self.request("Sample other-26. Sample node-blue at most 4 times, 9 seconds apart. "
                     "On failure deliver to observer and propagate the error. Then deliver to receiver.")
        for first, repeat, last, failed in product((0, 1), (1, 2, 6), (0, 1), (0, 1)):
            sample = 'SAMPLE("node-blue")\n'
            source = ('SAMPLE("other-26")\n' + sample * first + 'try:\n'
                      '    with retry(attempts=4, delay=9):\n' + ('        ' + sample) * repeat +
                      ('    ' + sample) * last + 'except Failure:\n' + ('    ' + sample) * failed +
                      '    DELIVER("observer")\n    raise\nDELIVER("receiver")')
            original = self.draft.read(source)
            before = deepcopy(original)
            ask = Mock(return_value={"placement": "single retried operation"})
            result = reconcile_occurrences(original, self.dialogue, ask)
            self.assertEqual(before, original)
            self.assertEqual(int(first + repeat + last + failed > 1), ask.call_count)
            calls = list(occurrences(result["normalizedIntent"]))
            self.assertEqual([{"resource": "other-26"}, {"resource": "node-blue"},
                              {"destination": "observer"}, {"destination": "receiver"}],
                             [c.node["params"] for c in calls])
            self.assertEqual((("attempt", "body", "propagate", None, None),
                              ("retry", "body", None, 4, 9)), calls[1].scope)
            self.assertEqual((("attempt", "onFailure", "propagate", None, None),), calls[2].scope)
            self.assertEqual((), calls[3].scope)
            for call in calls[1:]:
                self.assertEqual([calls[0].node["id"]], call.node["requires"])

    def test_a_containing_group_disappears_only_when_all_its_work_is_redundant(self):
        repeat = 'with retry(attempts=3, delay=1):\n    SAMPLE("node-blue")\n'
        single = {"placement": "single retried operation"}
        self.assertEqual(1, len(self.revise(repeat * 2, single)))
        separate = {"placement": "independent operations"}
        self.assertEqual(2, len(self.revise(repeat * 2, separate, {"occurrences": "2"})))
        with self.assertRaisesRegex(ValueError, "independent source"):
            self.revise(repeat * 3, separate, {"occurrences": "2"})
        orphan = ('try:\n    with retry(attempts=3, delay=1):\n        SAMPLE("node-blue")\n'
                  'except Failure:\n    SAMPLE("node-blue")')
        for source in (orphan, repeat + repeat.replace("delay=1", "delay=4"),
                       repeat + 'DELIVER("observer")\n' + repeat,
                       'v = SAMPLE("node-blue")\n' + repeat + 'DELIVER("observer", content=v)'):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "retry placement"):
                self.revise(source, single)

    def test_source_evidence_cannot_change_the_input_or_combine_distinct_calls(self):
        self.request("Sample node-blue at most twice. Then sample node-red.")
        repeat = 'with retry(attempts=2, delay=3):\n    SAMPLE("node-blue")\n'
        self.assertEqual(2, len(self.revise(repeat + 'SAMPLE("node-red")')))
        for answer in ({"placement": "unclear"}, {"placement": "single retried operation", "id": "s2"},
                       {"placement": "delete"}, None):
            with self.subTest(answer=answer), self.assertRaisesRegex(ValueError, "clarification or correction"):
                self.revise(repeat + 'SAMPLE("node-blue")', answer)

    def test_cartesian_search_has_a_hard_bound(self):
        self.request("Sample each twice. " + " ".join(f"node-{i}" for i in range(7)))
        source = 'with retry(attempts=2, delay=3):\n' + ''.join(
            f'    SAMPLE("node-{i}")\n' * 2 for i in range(7))
        with self.assertRaisesRegex(ValueError, "Too many possible retry placements"):
            self.revise(source, *([{"placement": "single retried operation"}] * 7))
