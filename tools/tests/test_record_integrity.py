# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Mutation checks for source membership, multiplicity and local failure ownership."""
from itertools import permutations
import random
import unittest

from test_authoring_source_http import dialogue
from catalog_author import RequestedOperations, catalog_draft
from source_retry import source_retries


def fixture(names, *, split=False, context=None):
    text = ("Handle " + ", ".join(names) + " independently at https://plant.example.test" +
            (". Use " if split else " using ") +
            "GET /assets/{unit}/state and on failure POST /assets/{unit}/alert.")
    d = dialogue(text)
    if context:
        d.inputs["request"]["context"] = context
        d.arguments = type(d.arguments)(d.inputs)
    draft, selection = catalog_draft(d), RequestedOperations(d)
    caps = selection.read({"operations": ["INVOKE"]})
    selection.route_coverage.read(dict.fromkeys(selection.routes, "for each record"))

    def check(pairs):
        sketch = "\n".join(f'try:\n    route1("{a}")\nexcept Failure:\n    route2("{b}")' for a, b in pairs)
        selection.check(draft.read(sketch)["normalizedIntent"], caps)
    return check


class RecordIntegrityTests(unittest.TestCase):
    def test_permutations_preserve_whole_records_only(self):
        rng = random.Random(1381)
        for size in range(2, 6):
            names = rng.sample([f"asset-{i}" for i in range(1000)], size)
            check = fixture(names)
            for order in permutations(names):
                with self.subTest(order=order):
                    check(zip(order, order))
                    with self.assertRaises(ValueError):
                        check(zip(order, order[1:] + order[:1]))

    def test_missing_and_duplicate_records(self):
        names = ["kiln-7", "kiln-8", "kiln-9"]
        check = fixture(names, context={"units": [{"unit": name} for name in names]})
        pairs = list(zip(names, names))
        with self.assertRaisesRegex(ValueError, "enumeration"):
            fixture(names)(pairs[:-1])
        check(pairs)
        for mutation in (pairs[:1], pairs[:-1], pairs + pairs[:1], pairs[:2] + pairs[:1]):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check(mutation)

    def test_single_address_and_adjacent_route_declaration(self):
        names = ["rotor-8", "rotor-9"]
        fixture(names, split=True)(zip(names, names))

    def test_total_attempts_and_intervals_in_two_languages(self):
        for count, delay in [(3, 5), (11, 12), (100, 3600)]:
            for clause in (f"Try {count} times in total, waiting {delay} seconds between attempts.",
                           f"Celkem {count} pokusů s odstupem {delay} sekund."):
                self.assertEqual({"retry_c1": (count, delay)}, source_retries({"c1": clause}))

    def test_pinned_pairs_survive_repairs_with_disjoint_columns(self):
        from unittest.mock import Mock
        from record_inputs import prepare_records
        source = ("Use https://ledger.example.test with GET /items/{item} and POST /queues/{queue}. "
                  "Handle cup-7 with red, cup-4 with blue and pan-2 with yellow.")
        d = dialogue(source)
        draft, selection = catalog_draft(d), RequestedOperations(d)
        selected = selection.read({"operations": ["INVOKE"]})
        coverage = selection.route_coverage
        coverage.read(dict.fromkeys(selection.routes, "for each record"))
        rows = [dict(item="cup-7", queue="red"), dict(item="cup-4", queue="blue"), dict(item="pan-2", queue="yellow")]
        prepare_records(draft, coverage, Mock(side_effect=[{"rows": rows}, {"table": "exact"}]))

        def check(data):
            steps = ['try:\n    route1("{item}")\nexcept Failure:\n    route2("{queue}")'.format(**row) for row in data]
            selection.check(draft.read("\n".join(steps))["normalizedIntent"], selected)

        check(rows[::-1])
        swapped = [dict(row, queue=other["queue"]) for row, other in zip(rows, rows[::-1])]
        for mutation in (rows[:2], swapped, rows + rows[:1]):
            with self.assertRaises(ValueError):
                check(mutation)
        with self.assertRaises(ValueError):
            prepare_records(draft, coverage, Mock(side_effect=[{"rows": swapped}, {"table": "exact"}]))
        check(rows)

    def test_compose_retry_sequence_manual_start_and_failure_per_record(self):
        from operation_graph import Call, Region, compile_operations
        d = dialogue("Služba na https://gear.example.test. Použij get /parts/{id} a post /alerts/{id} pro ax a bx.")
        draft, selection = catalog_draft(d), RequestedOperations(d)
        selected = selection.read({"operations": ["INVOKE"]})
        selection.route_coverage.read(dict.fromkeys(selection.routes, "for each record"))

        def call(label, value):
            route = selection.routes[label]
            return Call(route.binding, arguments={"method": {"quote": route.method},
                "path": {"template": route.path, "bindings": {"id": {"quote": value}}}},
                system={route.endpoint_field: {"quote": route.address}})

        blocks = [Region((call("route1", name),), (call("route2", name),), "recover", (3, 5))
                  for name in ("ax", "bx")]
        intent = compile_operations(draft, blocks, manual=True)["normalizedIntent"]
        selection.pin_program(tuple(blocks[:1]), selected)
        selection.check(intent, selected)
        self.assertIn("triggers", intent)
        first, second = intent["workflows"][0]["body"]
        for block in (first, second):
            retry, = block["body"]
            self.assertEqual((3, 5), (retry["maxAttempts"], retry["delaySeconds"]))
            self.assertEqual("GET", retry["body"][0]["params"]["method"])
            self.assertEqual("POST", block["onFailure"][0]["params"]["method"])
        second["body"], second["onFailure"] = second["onFailure"], second["body"]
        with self.assertRaises(ValueError):
            selection.check(intent, selected)
        with self.assertRaises(ValueError):
            compile_operations(draft, [blocks[0], Call(selection.routes["route1"].binding, "ax")])

    def test_ambiguous_origins_and_invalid_totals_have_no_binding(self):
        for prefix in ("Inspect https://docs.example.test.", "API at https://a.example.test or https://b.example.test."):
            self.assertFalse(catalog_draft(dialogue(prefix + " Use GET /parts/{unit}.")).source_calls)
        for total in ("-3", "1.5", "101", "0"):
            self.assertFalse(source_retries({"c1": f"Try {total} times in total, waiting 5 seconds between attempts."}))

    def test_instruction_alignment_applies_to_repairs_without_overwriting_conflicts(self):
        from unittest.mock import Mock
        import test_authoring_staged as examples
        from source_sequence import check_instruction_order, instruction_order
        from staged_profile import StagedDialogue
        from operation_graph import Call, compile_operations

        staged = examples.StagedProviderTests()
        staged.setUp()
        inputs = staged.payload["input"]
        inputs["capabilityCatalog"].append(dict(examples.capability("WEIGH", []),
            optionalParams=["object", "item"], authoringAliases={"object": ["item"]}))
        clauses = {"c1": "Read shelf-17.", "c2": "Zvaž položku box-202."}
        inputs["request"]["userText"] = " ".join(clauses.values())
        draft = catalog_draft(StagedDialogue(staged.payload))
        selected = {"READ", "WEIGH"}
        answer = {"actions": {"c2": "WEIGH", "c1": "READ"}, "sequence": "listed order"}
        commands = instruction_order(draft, selected, clauses, {}, Mock(return_value=answer))
        self.assertEqual(["READ", "WEIGH"], [call.label for call in commands])
        for mutation in (dict(answer, sequence="explicit reordering"), dict(answer, sequence="uncertain"),
                         dict(answer, actions={"c1": "READ", "c2": "READ"})):
            self.assertFalse(instruction_order(draft, selected, clauses, {}, Mock(return_value=mutation)))
        intent = compile_operations(draft, [Call("READ", arguments={"item": {"quote": "shelf-17"}}),
                                            Call("WEIGH", arguments={})])["normalizedIntent"]
        nodes = intent["workflows"][0]["body"]
        check_instruction_order(draft, intent, commands, Mock(return_value={"role": "other"}))
        self.assertEqual({}, nodes[1]["params"])
        check_instruction_order(draft, intent, commands, Mock(return_value={"role": "object"}))
        self.assertEqual({"object": "box-202"}, nodes[1]["params"])
        nodes[1]["params"]["object"] = "shelf-17"
        with self.assertRaises(ValueError):
            check_instruction_order(draft, intent, commands, Mock(return_value={"role": "object"}))
        nodes.reverse()
        with self.assertRaisesRegex(ValueError, "order"):
            check_instruction_order(draft, intent, commands, Mock())
