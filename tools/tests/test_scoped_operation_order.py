# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compare projected control paths to independently enumerated legal sequences."""
from itertools import permutations
import json
from unittest import TestCase

import test_catalog_author as catalog
from operations_profile import GroundedArguments
from source_operands import check_temporal_edges


def evidence(*clauses):
    return [(text, GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []}))
            for text in clauses]


def action(index):
    return {"kind": "operation", "params": {"subject": f"unit-{index}"}}


def retry(*items):
    return {"kind": "retry", "body": list(items)}


def protected(work, handler, disposition="propagate"):
    return {"kind": "attempt", "body": work, "onFailure": handler, "disposition": disposition}


class ScopedOrderTests(TestCase):
    def test_orders_respect_reachable_paths_through_controls(self):
        source = evidence("Tag unit-1 after inspect.", "Inspect unit-0.", "Seal unit-2 after tag.",
                          "Sweep unit-3.", "Weigh unit-4.")
        # Independently enumerate the permitted projections of Inspect -> Tag -> Seal.
        legal = [order for order in permutations(range(5)) if order.index(0) < order.index(1) < order.index(2)]
        for order in permutations(range(5)):
            a, b, c, d, e = map(action, order)
            ordinary = (0, 1, 2, 4)
            failing = [(0, 1, 3), (0, 1, 2, 3)]
            for region, alternatives in (
                    (protected([retry(b, c)], [d]), failing),
                    (protected([retry(b, c)], [d], "recover"), [(*prefix, 4) for prefix in failing]),
                    ({"kind": "branch", "then": [retry(b, c)], "otherwise": [d]}, [(0, 3, 4)])):
                paths = [tuple(order[i] for i in path) for path in (ordinary, *alternatives)]
                valid = all(any(tuple(i for i in extension if i in path) == path for extension in legal)
                            for path in paths)
                with self.subTest(order=order, paths=paths):
                    if valid:
                        check_temporal_edges([a, region, e], source)
                    else:
                        with self.assertRaisesRegex(ValueError, "source dependencies"):
                            check_temporal_edges([a, region, e], source)

    def test_handler_has_its_own_order_and_a_missing_anchor_cannot_hide_a_cycle(self):
        source = evidence("Tag unit-1 after inspect.", "Inspect unit-0.")
        check_temporal_edges([protected([action(2)], [action(0), action(1)])], source)
        with self.assertRaisesRegex(ValueError, "source dependencies"):
            check_temporal_edges([protected([action(2)], [action(1), action(0)])], source)
        with self.assertRaisesRegex(ValueError, "cycle"):
            check_temporal_edges([retry(action(3))],
                                 evidence("Tag unit-1 after inspect.", "Inspect unit-0 after tag."))

    def test_propagated_handler_constrains_the_outer_handler_but_not_the_success_path(self):
        source = evidence("Tag unit-1 after inspect.", "Inspect unit-0.")
        inner = protected([action(2)], [action(1)])
        check_temporal_edges([protected([inner, action(0)], [action(3)])], source)
        with self.assertRaisesRegex(ValueError, "source dependencies"):
            check_temporal_edges([protected([inner, action(3)], [action(0)])], source)

    def test_inverted_protected_outline_permits_a_correct_repair_without_trading_arms(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample plate-47 after inspect. Inspect lamp-01. On failure deliver to vault-93 and propagate the failure.")
        entries = data["input"]["capabilityCatalog"]
        entries.append(dict(entries[0], capability="INSPECT", description="Inspect"))
        start = [dict(catalog.SCOPE, **{"failure-only work": "c3"}),
                 {"handler": "deliver to vault-93"}, {"action": "DELIVER"},
                 {"ordinary": [{"operation": "SAMPLE", "clause": "c1"}, {"operation": "INSPECT", "clause": "c2"}],
                  "onFailure": [{"operation": "DELIVER", "clause": "c3"}]}]
        sample = 'SAMPLE(resource="plate-47")'
        inspect = 'INSPECT(resource="lamp-01")'
        deliver = 'DELIVER(destination="vault-93")'

        def sketch(first, second, handler):
            return f"try:\n    {first}\n    {second}\nexcept Failure:\n    {handler}\n    raise"

        inverted = sketch(sample, inspect, deliver)
        traded = sketch('SAMPLE(resource="lamp-01")', 'INSPECT(resource="plate-47")', deliver)
        swapped = sketch(inspect, deliver, sample)
        corrected = sketch(inspect, sample, deliver)
        for last in (inverted, swapped, traded, corrected):
            replies = [*map(json.dumps, start), inverted, "Use original inputs", swapped, last,
                       json.dumps(dict.fromkeys(("c1", "c2", "c3"), "satisfied"))]
            model = catalog.Model(replies, selected=("SAMPLE", "INSPECT", "DELIVER"))
            response = catalog.CatalogAuthorTests().complete(model, 4096, data)[0]
            if last != corrected:
                self.assertEqual("cannot-plan", response["kind"])
                continue
            region, = response["normalizedIntent"]["workflows"][0]["body"]
            first, second = region["body"]
            self.assertEqual(("INSPECT", "SAMPLE", [first["id"]]),
                             (first["capability"], second["capability"], second["requires"]))
            self.assertEqual(["DELIVER"], [s["capability"] for s in region["onFailure"]])

    def test_partial_order_survives_another_occurrence_of_the_same_action_in_the_handler(self):
        from operation_graph import Call, Region
        from source_sequence import project_regions

        data = catalog.inputs()
        entries = data["input"]["capabilityCatalog"]
        entries.append(dict(entries[0], capability="INSPECT", description="Inspect"))
        clauses = dict(c1="Sample vial-72.", c2="Deliver receipt-22 after sample.", c3="Inspect tray-13.",
                       c4="On failure deliver to archive-48.")
        data["input"]["request"]["userText"] = " ".join(clauses.values())
        selection = catalog.RequestedOperations(catalog.StagedDialogue(data))
        names = ["SAMPLE", "DELIVER", "INSPECT"]
        selected = selection.read({"operations": names})
        calls = [Call(name, clauses[key], clause_id=key)
                 for name, key in zip([*names, "DELIVER"], clauses, strict=True)]
        procedure = (Region(tuple(calls[:3]), (calls[-1],), "propagate"),)
        selection.pin_program(project_regions(selection.dialogue, procedure, clauses), selected)

        def proposal(order, source="SAMPLE", destination="archive-48"):
            ids = {name: f"step{i}" for i, name in enumerate(order)}
            params = {"SAMPLE": {"resource": "vial-72"}, "INSPECT": {"resource": "tray-13"},
                      "DELIVER": {"destination": "receipt-22", "content": "ref:" + ids[source]}}
            body = [dict(kind="operation", capability=name, id=ids[name], params=params[name]) for name in order]
            handler = dict(kind="operation", capability="DELIVER", id="warn", params={"destination": destination})
            return {"workflows": [{"body": [protected(body, [handler])]}]}

        selection.check(proposal(names), selected)
        for order in permutations(names):
            if order.index("SAMPLE") < order.index("DELIVER"):
                selection.check(proposal(order), selected)
            else:
                with self.assertRaisesRegex(ValueError, "source dependencies"):
                    selection.check(proposal(order), selected)
        moved = ["INSPECT", "SAMPLE", "DELIVER"]
        with self.assertRaisesRegex(ValueError, "source-bound"):
            selection.check(proposal(moved, source="INSPECT"), selected)
        with self.assertRaisesRegex(ValueError, "different source occurrence"):
            selection.check(proposal(moved, destination="receipt-22"), selected)
