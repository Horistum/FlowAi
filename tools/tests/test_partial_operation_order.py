# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check source precedence against independently constructed valid operation sequences."""
from itertools import permutations
import json
from random import Random
from string import ascii_lowercase
from unittest import TestCase

import test_catalog_author as catalog
from operation_graph import Call
from operations_profile import GroundedArguments
from source_operands import check_temporal_edges
from source_identity import bare_identifier
from source_sequence import temporal_order


def evidence(clauses):
    return [(text, GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []}))
            for text in clauses]


def operation(value=None):
    return {"kind": "operation", "params": {} if value is None else {"asset": value}}


class PartialOrderTests(TestCase):
    def test_a_marked_word_preserves_the_operand_and_order_without_translating_either(self):
        for verb, value in (("लेखो", "मण्डी-45"), ("حَدِّد", "مَسْقَط-93"), ("ope\u0301rer", "e\u0301-12")):
            with self.subTest(verb=verb):
                self.assertEqual(value, bare_identifier(f"{verb} 「{value}」."))
                self.assertIsNone(bare_identifier(f'{verb} "{value}.'))
                self.assertIsNone(bare_identifier(f"Never {value}."))
                clauses = [f"Review badge-07 after {verb}.", f"{verb} {value}."]
                incorrect = [operation("badge-07"), operation(value)]
                with self.assertRaisesRegex(ValueError, "source dependencies"):
                    check_temporal_edges(incorrect, evidence(clauses))
                check_temporal_edges(incorrect[::-1], evidence(clauses))
                check_temporal_edges(incorrect, evidence([*clauses, f"{verb} another-21."]))

    def test_projected_dependencies_match_all_permitted_linearizations(self):
        random = Random(621505)
        orders = list(permutations(range(4)))
        for language in (("before", "after"), ("před", "po"), ("vor", "nach"), ("antes de", "después de")):
            for edges in ((), ((0, 1),), ((0, 1), (2, 3)), ((0, 1), (1, 2)), ((0, 1), (1, 0))):
                legal = [order for order in orders if all(order.index(a) < order.index(b) for a, b in edges)]
                for direction in (0, 1):
                    verbs = ["".join(random.choices(ascii_lowercase, k=8)) for _ in range(4)]
                    values = [f"v-{random.getrandbits(44):x}" for _ in verbs]
                    clauses = [f"{verb.title()} {value}" for verb, value in zip(verbs, values, strict=True)]
                    for a, b in edges:
                        owner, target = (b, a) if direction else (a, b)
                        clauses[owner] += f" {language[direction]} {verbs[target].upper()}"
                    random.shuffle(clauses)
                    source = evidence([text + "." for text in clauses])
                    for hidden in (set(), {1}, {2, 3}):
                        def visible(order):
                            return tuple(i for i in order if i not in hidden)
                        permitted = {visible(order) for order in legal}
                        for order in orders:
                            body = [operation(None if i in hidden else values[i]) for i in order]
                            with self.subTest(source=clauses, order=order, hidden=hidden):
                                if visible(order) in permitted:
                                    check_temporal_edges(body, source)
                                else:
                                    with self.assertRaises(ValueError):
                                        check_temporal_edges(body, source)

    def test_independent_roots_neither_mask_cycles_nor_get_an_invented_order(self):
        independent = [Call("X", "Unpack box-82."), Call("Y", "Inspect ticket-41.")]
        edge = Call("A", "Tag bench-53 after measure.")
        self.assertIsNone(temporal_order([edge, *independent, Call("B", "Measure part-23.")]))
        with self.assertRaisesRegex(ValueError, "cycle"):
            temporal_order([*independent, edge, Call("B", "Measure part-23 after tag.")])

    def test_only_unique_affirmative_references_constrain_an_order(self):
        a, b = operation("pin-13"), operation("box-51")
        for text in ("Wrap pin-13 if ready after seal.", "Wrap pin-13 ‘after seal’.",
                     "Wrap pin-13 after seal-extra.", "Wrap pin-13 after seals."):
            check_temporal_edges([a, b], evidence([text, "Seal box-51."]))
        request = ["Wrap pin-13 after seal.", "Seal box-51."]
        # An absent literal on the other invocation cannot resolve which one is intended.
        check_temporal_edges([a, b, operation()], evidence([*request, "Seal another batch."]))
        for other in (operation(), dict(operation("bag-17"), uses="vendor.read")):
            source = evidence([*request, "Read bag-17.", "Read bag-18."])
            with self.assertRaisesRegex(ValueError, "source dependencies"):
                check_temporal_edges([a, other, b], source)
            check_temporal_edges([b, other, a], source)

    def test_evidence_tracks_operation_identity_across_inventory_reordering(self):
        dialogue = catalog.StagedDialogue(catalog.inputs())
        selected = catalog.RequestedOperations(dialogue)
        first = Call("SAMPLE", "Observe plane-73.")
        last = Call("DELIVER", "Report alert-15 after observe.")
        # A proposed inventory may have omitted another equally plausible target.
        inventory = [first.evidence, last.evidence, "Observe plane-04."]
        self.assertIsNone(temporal_order([last, first], inventory=inventory, selection=selected))
        self.assertFalse(selected.precedence)
        for calls in ((first, last), (last, first)):
            self.assertEqual(["SAMPLE", "DELIVER"], [c.label for c in temporal_order(calls, selection=selected)])
        original = selected.precedence
        with self.assertRaisesRegex(ValueError, "original source dependencies"):
            temporal_order([first, Call("DELIVER", "Report alert-15 before observe.")], selection=selected)
        self.assertEqual(original, selected.precedence)

    def test_moving_a_free_operation_preserves_the_source_and_output_of_a_data_edge(self):
        data = catalog.inputs()
        entries = data["input"]["capabilityCatalog"]
        entries.append(dict(entries[0], capability="INSPECT", description="Inspect"))
        data["input"]["request"]["userText"] = "Sample node-73. Inspect item-09. Deliver to team-87 after sample."
        selection = catalog.RequestedOperations(catalog.StagedDialogue(data))
        names = ["SAMPLE", "INSPECT", "DELIVER"]
        selected = selection.read({"operations": names})
        calls = [Call("SAMPLE", "Sample node-73.", clause_id="c1"),
                 Call("INSPECT", "Inspect item-09.", clause_id="c2"),
                 Call("DELIVER", "Deliver to team-87 after sample.", clause_id="c3")]
        self.assertIsNone(temporal_order(calls, selection=selection))

        def proposal(order, source="SAMPLE"):
            ids = {name: f"step{i}" for i, name in enumerate(order)}
            params = {"SAMPLE": {"resource": "node-73"}, "INSPECT": {"resource": "item-09"},
                      "DELIVER": {"destination": "team-87", "content": "ref:" + ids[source]}}
            body = [dict(kind="operation", capability=name, id=ids[name], params=params[name]) for name in order]
            return {"workflows": [{"body": body}]}

        selection.check(proposal(names), selected)
        for order in permutations(names):
            if order.index("SAMPLE") < order.index("DELIVER"):
                selection.check(proposal(order), selected)
            else:
                with self.assertRaisesRegex(ValueError, "source dependencies"):
                    selection.check(proposal(order), selected)
        with self.assertRaisesRegex(ValueError, "source-bound"):
            selection.check(proposal(["INSPECT", "SAMPLE", "DELIVER"], "INSPECT"), selected)

    def test_inverted_outline_and_repairs_cannot_trade_their_operands(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = "Release kit-89 after verify. Verify badge-24. Inspect lamp-01."
        entries = data["input"]["capabilityCatalog"]
        names = ("RELEASE", "VERIFY", "INSPECT")
        entries[:] = [dict(entries[0], capability=name, description=name.title()) for name in names]
        actions = {f"c{i}": name for i, name in enumerate(names, 1)}
        initial = [catalog.SCOPE, {"actions": actions, "sequence": "listed order"}]
        release = 'RELEASE(resource="kit-89")'
        verify = 'VERIFY(resource="badge-24")'
        inspect = 'INSPECT(resource="lamp-01")'
        inverted = "\n".join([release, verify, inspect])
        traded = 'RELEASE(resource="badge-24")\nVERIFY(resource="kit-89")\n' + inspect

        def complete(last):
            replies = [*map(json.dumps, initial), inverted, "Use requested roles", traded, last,
                       json.dumps(dict.fromkeys(actions, "satisfied"))]
            model = catalog.Model(replies, selected=names)
            return catalog.CatalogAuthorTests().complete(model, 2048, data)[0]

        for wrong in (inverted, traded):
            refused = complete(wrong)
            self.assertEqual("cannot-plan", refused["kind"])
            self.assertIn("source dependencies", refused["reason"])
        # Both the capability order and the order inferred from the values
        # can satisfy the constraint while the free operation steals an input.
        exchange = verify + '\nRELEASE(resource="lamp-01")\nINSPECT(resource="kit-89")'
        self.assertEqual("cannot-plan", complete(exchange)["kind"])
        duplicate = "\n".join([verify, release, inspect, inspect])
        self.assertEqual("cannot-plan", complete(duplicate)["kind"])
        for position in range(3):
            valid = [verify, release]
            valid.insert(position, inspect)
            proposal = complete("\n".join(valid))
            body = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual([line.split("(")[0] for line in valid], [node["capability"] for node in body])
            self.assertEqual(["badge-24", "kit-89"],
                             [node["params"]["resource"] for node in body if node["capability"] != "INSPECT"])
