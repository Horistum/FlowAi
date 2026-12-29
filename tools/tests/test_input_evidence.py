# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Cross-check typed coverage, input recovery and mutations of source evidence."""
from copy import deepcopy
from itertools import permutations
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

from test_authoring_staged import capability
import test_catalog_author as catalog
from test_required_input_evidence import draft_for
from test_source_omission_review import installed
from anchored_arguments import bind_described_results
from catalog_diagnostics import Decision, observe_catalog
from operation_graph import Call, Region, compile_operations, operation_plan
from operations_profile import GroundedArguments
from source_identity import BindingReview, field_ids, field_options, source_bindings
from source_matching import covers_required
from source_result_roles import review_literal_roles
from source_slots import bind_source_slots, complete_missing_arguments, result_inputs


def typed_draft(text, fields, *, outputs=None):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = text
    data["input"]["capabilityCatalog"] = [capability("READ", ["target"]), capability("APPLY", list(fields))]
    installed(data, "meter.read", "READ", {"target": "text"}, ["target"], outputs or {})
    data["input"]["moduleBindings"][-1]["requiredOutputs"] = list(outputs or {})
    installed(data, "meter.apply", "APPLY", fields, list(fields), {})
    return catalog.catalog_draft(catalog.StagedDialogue(data))


class SourceMatchingTests(TestCase):
    def test_bounded_feasibility_matches_exhaustive_injective_assignments(self):
        for rows, columns in ((1, 0), (1, 2), (2, 2), (3, 3), (3, 4), (4, 3)):
            # An independent oracle tries all distinct source permutations.
            assignments = list(permutations(range(columns), rows))
            for mask in range(1 << (rows * columns)):
                options = {r: [c for c in range(columns) if mask & (1 << (r * columns + c))]
                           for r in range(rows)}
                expected = any(all(c in options[r] for r, c in enumerate(match)) for match in assignments)
                self.assertEqual(expected, covers_required(options), options)
        self.assertTrue(covers_required({}))
        self.assertTrue(covers_required({i: range(8 - i) for i in range(8)}))
        self.assertFalse(covers_required({i: [i] for i in range(9)}))
        self.assertFalse(covers_required({"one": range(9)}))


class InputEvidenceTests(TestCase):
    def test_decision_markers_and_generated_keys_never_shadow_installed_fields(self):
        labels = ["i1", "i3", "unused", "shared", "absent", "unclear"]
        keys = field_ids(labels)
        self.assertEqual(labels, list(keys.values()))
        self.assertTrue(keys.keys().isdisjoint(labels))
        self.assertEqual(({"literal": "literal"}, ""), field_options(["literal"], "unused"))
        code = {value: key for key, value in keys.items()}

        text = "Mark sample-18."
        cap = dict(capability("MARK", []), optionalParams=labels)
        draft = draft_for(text, cap)
        for selected, expected in ((code["unused"], {"unused": "sample-18"}), ("unused", {})):
            ask = Mock(side_effect=[dict.fromkeys(labels), {"field": selected}])
            result = compile_operations(draft, [Call("MARK", text)], ask=ask)
            node, = result["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(expected, node["params"])
            self.assertEqual([*keys, "unused"], ask.call_args.args[1]["properties"]["field"]["enum"])

        first, second = "Read rack-11.", "Mark sample-18 with the returned value."
        draft = draft_for(first + " " + second, capability("READ", ["name"]), cap)
        plan, _, _ = operation_plan(draft, [Call("READ", first), Call("MARK", second)])
        self.assertEqual({"unused": {"from": "s1"}},
                         result_inputs(plan, "s2", Mock(return_value={"s1": code["unused"]})))
        self.assertEqual({}, result_inputs(plan, "s2", Mock(return_value={"s1": "unused"})))
        slot = plan.slots["s2"]
        for selected in ("unused", "shared"):
            literal = {"quote": "sample-18"}
            args = {"unused": literal, "shared": literal}
            review_literal_roles(draft.dialogue, slot, args, Mock(return_value={"input": code[selected]}))
            self.assertEqual({selected: literal}, args)
        for selected, expected in ((code["absent"], {"absent": {"from": "s1"}}), ("absent", {})):
            args = {"absent": {"quote": "the returned value"}}
            decisions = [{"role": "data", "consumers": ["s2"]}, {"field": selected}, {"absent": "s1"}]
            local = GroundedArguments({"request": {"userText": second, "context": {}}, "userAnswers": []})
            bind_described_results(draft, plan, slot, args, local, Mock(side_effect=decisions), slot_key="s2")
            self.assertEqual(expected, args)

    def test_single_required_field_preserves_optional_values_on_both_paths(self):
        rng = Random(353273)
        for i in range(64):
            value, other = ["uid-" + format(rng.getrandbits(52), "x") for _ in range(2)]
            operation = "X" + format(rng.getrandbits(36), "X")
            verb = ("Move", "Přesuň", "Verschiebe", "Mueve")[i % 4]
            field = ("unused", "unclear", "a" + format(rng.getrandbits(32), "x"))[i % 3]
            optional = "b" + format(rng.getrandbits(32), "x")
            text = f"{verb} {value} {optional} {other}."
            draft = draft_for(text, dict(capability(operation, [field]), optionalParams=[optional]))
            calls = [Call(operation, text)]
            for sketch in (True, False):
                for omitted in (True, False):
                    with self.subTest(operation=operation, sketch=sketch, omitted=omitted), observe_catalog() as events:
                        marker = {"missing": True} if sketch else None
                        obj = {field: marker if omitted else value, optional: other}
                        packet = {"s1": obj} if sketch else obj
                        original = deepcopy(packet)
                        ask = Mock(side_effect=[packet, {"v1": "i1"}])
                        if sketch:
                            plan, _, _ = operation_plan(draft, calls)
                            result = bind_source_slots(draft, plan, {"c1": text}, ask)
                        else:
                            result = compile_operations(draft, calls, ask=ask)
                        node, = result["normalizedIntent"]["workflows"][0]["body"]
                        self.assertEqual({field: value, optional: other}, node["params"])
                        self.assertEqual(original, packet)
                        self.assertEqual(1 + omitted, ask.call_count)
                        self.assertEqual({Decision.INPUT_RECOVERED: 1} if omitted else {}, events.events)
                        if omitted:
                            focus = json.loads(ask.call_args.args[0][-1]["content"])
                            self.assertEqual([value], [row["quote"] for row in focus["candidates"].values()])
                            self.assertEqual([field], [row["name"] for row in focus["inputs"].values()])

    def test_one_visible_compatible_result_can_supply_a_unary_omission_but_order_is_not_data(self):
        source, consumer = "Read shelf-11.", "Use the returned flag."
        draft = typed_draft(source + " " + consumer, {"flag": "boolean"}, outputs={"state": "text", "ok": "boolean"})
        first, second = Call("meter.read", source), Call("meter.apply", consumer)
        original = [{"target": "shelf-11"}, {"flag": None}]
        ask = Mock(side_effect=[*original, {"v1": "i1"}])
        result = compile_operations(draft, [first, second], ask=ask)
        read, use = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:" + read["id"] + ".ok", use["params"]["flag"])
        self.assertEqual([read["id"]], use["requires"])
        with self.assertRaises(ValueError), observe_catalog() as events:
            compile_operations(draft, [Region((first,), (second,), "recover")], ask=Mock(side_effect=original))
        self.assertEqual({Decision.INPUT_INFEASIBLE: 1}, events.events)
        for reply, event in (({"v1": "unused"}, Decision.INPUT_UNSUPPORTED),
                             ({"v1": "unclear"}, Decision.INPUT_AMBIGUOUS),
                             ({"v1": "i2"}, Decision.INPUT_UNSUPPORTED),
                             ({"v1": ["i1"]}, Decision.INPUT_UNSUPPORTED)):
            with self.subTest(reply=reply), self.assertRaises(ValueError), observe_catalog() as events:
                compile_operations(draft, [first, second], ask=Mock(side_effect=[*original, reply]))
            self.assertEqual({event: 1}, events.events)

    def test_impossible_typed_matching_is_detected_before_inference(self):
        # Three sources are visible and every required field has a possible
        # input, yet both boolean fields can only use the very same result.
        source, consumer = "Read rack-83.", "Apply to shelf-19."
        draft = typed_draft(source + " " + consumer, {"a": "boolean", "b": "boolean", "c": "text"},
                            outputs={"name": "text", "ok": "boolean"})
        ask = Mock(side_effect=[{"target": "rack-83"}, dict.fromkeys(("a", "b", "c"))])
        with self.assertRaises(ValueError), observe_catalog() as events:
            compile_operations(draft, [Call("meter.read", source), Call("meter.apply", consumer)], ask=ask)
        self.assertEqual({Decision.INPUT_INFEASIBLE: 1}, events.events)
        self.assertEqual(2, ask.call_count)

    def test_scalars_require_a_compatible_label_and_exact_representation(self):
        for level in ("0", "-1.25", "7.5e2"):
            text = f"Set enabled: false and threshold {level} with 3 attempts 60 seconds apart."
            draft = typed_draft(text, {"enabled": "boolean", "threshold": "number"})
            ask = Mock(side_effect=[{"enabled": None, "threshold": None}, {"v1": "i2", "v2": "i1"}])
            result = compile_operations(draft, [Call("meter.apply", text)], ask=ask)
            node, = result["normalizedIntent"]["workflows"][0]["body"]
            self.assertIs(False, node["params"]["enabled"])
            self.assertEqual(json.loads(level), node["params"]["threshold"])
            self.assertIsNot(type(node["params"]["threshold"]), bool)
            evidence = json.loads(ask.call_args.args[0][-1]["content"])["candidates"]
            self.assertEqual({"false": ["i1"], level: ["i2"]}, {v["quote"]: v["eligible"] for v in evidence.values()})
        for phrase in ("threshold 9007199254740993", "threshold 1e309", "3 attempts", '"threshold 4"',
                       "threshold true", "threshold:4", "threshold=4", "not-threshold 4"):
            text = f"Set {phrase}."
            draft = typed_draft(text, {"threshold": "number"})
            ask = Mock(side_effect=[{"threshold": None}])
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                compile_operations(draft, [Call("meter.apply", text)], ask=ask)
            ask.assert_called_once()

    def test_sketch_recovery_cannot_resurrect_a_rejected_edge_or_change_an_occupied_field(self):
        sentences = ("Read panel-11.", "Apply the reading to tile-14.")
        draft = draft_for(" ".join(sentences), capability("READ", ["object"]), capability("APPLY", ["to", "reading"]))
        plan, _, _ = operation_plan(draft, [Call("READ", sentences[0]), Call("APPLY", sentences[1])])
        marker = {"missing": True}
        packet = {"s2": {"to": marker, "reading": marker}}
        decisions = [{"source": "both kinds of data"}, {"s1": "reading"}, {"s1": {"object": "panel-11"}}, packet]
        ask = Mock(side_effect=[*decisions, {"v1": "i1"}])
        result = bind_source_slots(draft, plan, {"c1": sentences[0], "c2": sentences[1]}, ask)
        read, use = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"to": "tile-14", "reading": "ref:" + read["id"]}, use["params"])
        self.assertEqual([read["id"]], use["requires"])
        focus = json.loads(ask.call_args.args[0][-1]["content"])
        self.assertEqual({"reading": {"from": "s1"}}, focus["alreadyAssigned"])
        self.assertEqual({"v1": {"quote": "tile-14", "eligible": ["i1"]}}, focus["candidates"])
        # If the separate producer review chose no output, local literal
        # recovery must not reopen that decision.
        ask = Mock(side_effect=[{"source": "supplied operands"}, *decisions[2:]])
        with self.assertRaises(ValueError):
            bind_source_slots(draft, plan, {"c1": sentences[0], "c2": sentences[1]}, ask)
        self.assertEqual(3, ask.call_count)

    def test_malformed_packets_context_and_excess_candidates_do_not_trigger_recovery(self):
        text = "Link rack-4."
        draft = draft_for(text, capability("LINK", ["name"]))
        plan, _, _ = operation_plan(draft, [Call("LINK", text)])
        ask = Mock()
        marker = {"missing": True}
        for packet in (None, {}, {"s1": {}}, {"s1": {"name": {"missing": 1}}},
                       {"s1": {"name": marker, "unknown": None}}, {"s1": {"name": None}}):
            self.assertIs(packet, complete_missing_arguments(plan, "s1", packet, ask))
        packet = {"s1": {"name": marker}}
        draft.dialogue.arguments.context["/name"] = "elsewhere-9"
        self.assertIs(packet, complete_missing_arguments(plan, "s1", packet, ask))
        draft.dialogue.arguments.context.clear()
        draft.dialogue.inputs["userAnswers"].append({"answer": "elsewhere-9"})
        self.assertIs(packet, complete_missing_arguments(plan, "s1", packet, ask))
        text = "Link " + " ".join(f"rack-{i}" for i in range(9)) + "."
        plan, _, _ = operation_plan(draft_for(text, capability("LINK", ["name"])), [Call("LINK", text)])
        self.assertIs(packet, complete_missing_arguments(plan, "s1", packet, ask))
        ask.assert_not_called()

    def test_existing_dialogue_rechecks_only_complete_names_from_the_current_clause(self):
        data = catalog.inputs()
        text = "Sample rack-45."
        data["input"]["request"].update(userText=text, context={"note": "rack-1"})
        data["input"]["userAnswers"] = [{"answer": "rack-4"}]
        draft = catalog.catalog_draft(catalog.StagedDialogue(data))
        ask = Mock(side_effect=[{"resource": None}, {"field": "resource"}])
        result = compile_operations(draft, [Call("SAMPLE", text)], ask=ask)
        operation, = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "rack-45"}, operation["params"])
        self.assertEqual(2, ask.call_count)
        self.assertEqual("named input role", ask.call_args.args[-1])

    def test_duplicate_roles_cannot_overwrite_one_another_or_an_accepted_optional_input(self):
        text = "Mark unit-08 or unit-09 with label tag-7."
        draft = draft_for(text, dict(capability("MARK", ["target"]), optionalParams=["label"]))
        plan, _, _ = operation_plan(draft, [Call("MARK", text)])
        packet = {"s1": {"target": {"missing": True}, "label": "tag-7"}}
        original = deepcopy(packet)
        for roles, expected in (({"v1": "i1", "v2": "i1"}, Decision.INPUT_CONFLICT),
                                ({"v1": "i1", "v2": "i2"}, Decision.INPUT_UNSUPPORTED)):
            with self.subTest(roles=roles), self.assertRaises(ValueError), observe_catalog() as events:
                complete_missing_arguments(plan, "s1", packet, Mock(return_value=roles))
            self.assertEqual({expected: 1}, events.events)
            self.assertEqual(original, packet)

    def test_an_existing_dispute_cannot_use_an_inner_word_as_a_replacement(self):
        for tail, valid in (("", False), (" or tray-5", True), (" or tray-55", False)):
            text = 'Take "north tray-5" instead of rack-9' + tail + "."
            draft = draft_for(text, capability("TAKE", ["name"]))
            call = Call("TAKE", text, clause_id="c1")

            def bindings(value):
                return source_bindings(draft.dialogue, [(call, {"id": "a", "params": {"name": value}})])

            review = BindingReview()
            review.check(bindings("rack-9"))
            review.dispute({"c1": {"verdict": "wrong operand or result"}})
            if valid:
                review.check(bindings("tray-5"))
            else:
                with self.assertRaisesRegex(ValueError, "own source"):
                    review.check(bindings("tray-5"))
