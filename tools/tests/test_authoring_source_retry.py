# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Source-backed limits stay local to the operation and its failure region."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_draft
from source_retry import only_retry_policy, source_retries
from staged_profile import StagedDialogue
from test_catalog_author import inputs


class SourceRetryTests(unittest.TestCase):
    def test_extract_independent_explicit_intervals_in_both_languages(self):
        clauses = {"c1": "Read the meter, up to six attempts with nine seconds between attempts.",
                   "c2": "Zkus to maximálně čtyřikrát, mezi pokusy počkej osm sekund.",
                   "c3": "Allow no more than 11 tries, 13 seconds apart."}
        self.assertEqual({"retry_c1": (6, 9), "retry_c2": (4, 8), "retry_c3": (11, 13)}, source_retries(clauses))

    def test_a_pure_retry_instruction_never_supplies_the_object_being_retried(self):
        self.assertTrue(only_retry_policy("Try at most three times with five seconds between attempts."))
        self.assertTrue(only_retry_policy("Opakuj maximálně dvakrát, mezi pokusy počkej tři sekundy."))
        self.assertFalse(only_retry_policy("Inspect the archive up to 2 attempts, 4 seconds apart."))
        self.assertFalse(only_retry_policy("Try at most three times with five seconds between attempts, then inspect."))

    def test_missing_ambiguous_or_out_of_range_limits_are_not_guessed(self):
        for clause in ("Timeout after 99 seconds.", "At most 4 attempts, timeout after 7 seconds.",
                       "At most 2 tries or up to 3 attempts with five seconds between attempts.",
                       "At most 3 attempts with 2 seconds apart or 4 seconds apart.",
                       "Up to 101 attempts with 8 seconds between attempts.",
                       "At most 9 attempts, " + "9" * 5000 + " seconds apart."):
            with self.subTest(clause=clause[:80]):
                self.assertEqual({}, source_retries({"c1": clause}))

    def test_data_alone_never_creates_a_retry_and_scopes_are_independent(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = ("Sample node-blue at most 5 times, 11 seconds apart. "
            "Sample node-red at most 7 times, 19 seconds apart. If a sample fails, deliver to observer.")
        draft = catalog_draft(StagedDialogue(payload))
        def body(source):
            return draft.read(source)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("operation", body('SAMPLE(resource="node-blue")')[0]["kind"])
        code = ('try:\n    with retry_c1():\n        SAMPLE(resource="node-blue")\n'
                'except Failure:\n    DELIVER(destination="observer")\n'
                'try:\n    with retry_c2():\n        SAMPLE(resource="node-red")\n'
                'except Failure:\n    DELIVER(destination="observer")\n    raise')
        regions = body(code)
        self.assertEqual(["recover", "propagate"], [r["disposition"] for r in regions])
        self.assertEqual([(5, 11), (7, 19)], [(r["body"][0]["maxAttempts"], r["body"][0]["delaySeconds"]) for r in regions])
        with self.assertRaises(ValueError):
            body('with retry_c1(attempts=8):\n    SAMPLE(resource="node-blue")')
