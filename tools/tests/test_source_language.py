# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check source evidence independently of model labels and particular examples."""
import random
import unittest

from test_guarded_operations import inventory
from control_evidence import explicit_launch, explicit_outcome
from operations_profile import quoted_ranges
from source_guards import guarded_program
from source_http import explicit_field_equivalence
from source_quantities import local_retry_policy, only_retry_policy
from source_retry import retry_policies, source_retries
from source_words import tokens
from staged_profile import StagedDialogue


class SourceLanguageTests(unittest.TestCase):
    def test_incomplete_or_escaped_quotes_cannot_introduce_a_control(self):
        data = r'"text \"nested\" and continue"'
        self.assertEqual(quoted_ranges(data), {(1, len(data) - 1)})
        self.assertIsNone(explicit_outcome("Log " + data))
        unfinished = 'Log "hello. Start this workflow manually'
        self.assertFalse(explicit_launch(unfinished))
        self.assertEqual(quoted_ranges(unfinished), set())
        self.assertEqual(quoted_ranges("Don't hide 'a valid value'."), {(12, 25)})

    def test_quantity_spans_round_trip_with_unrelated_data_and_different_word_order(self):
        rng = random.Random(9531)
        patterns = (
            ("no more than {} attempts", "interval of {} seconds", "with"),
            ("{} tries in total", "{} seconds between the attempts", "and"),
            ("höchstens {} Versuche", "{} Sekunden Abstand", "mit"),
            ("maximálně {}krát", "s odstupem {} sekund", ","),
            ("celkem {} pokusů", "mezi pokusy počkej {} sekund", ","),
        )
        for i in range(80):
            count, delay = rng.randint(1, 100), rng.randint(0, 3600)
            noun, interval, link = patterns[i % len(patterns)]
            parts = [noun.format(count), interval.format(delay)]
            if rng.getrandbits(1):
                parts.reverse()
            policy = f" {link} ".join(parts)
            prefix = f'emit data="Up to 5 times, 30 seconds apart" id=β{i}'
            text = prefix + " " + policy
            with self.subTest(text=text):
                self.assertTrue(only_retry_policy(policy))
                self.assertFalse(only_retry_policy(text))
                bound = retry_policies({"item": text})["retry_item"]
                self.assertEqual(bound.bounds, (count, delay))
                self.assertEqual(bound.instruction(), prefix)
                self.assertEqual([text[a:b] for a, b in bound.spans], parts)

    def test_invalid_or_disputed_quantities_cannot_supply_a_policy(self):
        limit = "at most three times, two seconds apart"
        for text in (
            "Do not retry it " + limit, 'Report "' + limit + '"', "Read x 3 times " + limit,
            "Read x once " + limit, "Read x " + limit + " and up to 999999 attempts",
            "Read x at least 3 times, 5 seconds apart", "Read x 3 more times, 2 seconds apart",
            "Read x up to 3 attempts with a timeout of 2 seconds",
            "Read x up to 3 attempts, −1 seconds apart", "Read x up to 3 attempts, .5 seconds apart",
            "Read x up to 3 attempts, 1,5 seconds apart", "Read x up to 3 attempts, 1.5 seconds apart",
            "Read x up to 101 attempts, 1 second apart", "Read x at most 5 times, 3601 seconds apart",
        ):
            with self.subTest(text=text):
                self.assertIsNone(local_retry_policy(text))
                self.assertEqual(source_retries({"c": text}), {})
        self.assertEqual(local_retry_policy("Read north twice."), (2, None))
        self.assertEqual(local_retry_policy("Read north " + limit), (3, 2))

    def test_field_equivalence_requires_scope_over_every_affected_row(self):
        for text, counts in (
            ("Use the id as owner for both records.", {2}),
            ("Map id to owner for all rows.", {1, 2, 3}),
            ("Přiřaď id jako owner pro každý záznam.", {1, 2, 3}),
            ("Verwende id als owner für jeden Datensatz.", {1, 2, 3}),
            ("Použij id jako owner pro jeden záznam.", set()),
            ("Map id to owner for all rows except the last.", set()),
            ("Use id as owner for each. Unless flagged.", set()),
            ('"owner=id"', set()), ("Use id as id for all rows", set()),
        ):
            for n in (1, 2, 3):
                with self.subTest(text=text, n=n):
                    self.assertEqual(explicit_field_equivalence(text, "id", "owner", record_count=n), n in counts)

    def test_handler_must_cover_the_same_operations_on_every_reachable_arm(self):
        for body in (
            "GET /status. If billing fails, GET /alerts and continue.",
            "GET /status. Upon exhaustion, GET /alerts and continue.",
            "GET /status up to 3 times, 2 seconds apart. Else GET /other. "
            "Upon exhaustion, GET /alerts and continue.",
            "GET /status once at most three times, 2 seconds apart.",
        ):
            dialogue = StagedDialogue(inventory("If ready is true, " + body, "opal"))
            with self.subTest(body=body), self.assertRaises(ValueError):
                guarded_program(dialogue, lambda *_: self.fail("An unresolved decision reached the model"))

    def test_quoted_data_and_identifiers_keep_offsets_without_supplying_keywords(self):
        for arg in ('msg="if foo then stop"', '„při chybě pokračuj“', 'https://x/otherwise',
                    'flag=then', 'id@else', 'department.continue', '/data/otherwise/then'):
            text = "Předej " + arg + "; kontrola."
            verb, operand, separator, action, period = tokens(text)
            self.assertEqual((verb.key, separator.key, action.key, period.key), ("předej", ";", "kontrola", "."))
            self.assertEqual(text[operand.start:operand.end], arg)
            self.assertTrue(operand.opaque)
            self.assertEqual(operand.key, "")
