# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Prove a missing input independently of both a rejected draft and its replacement."""
from copy import deepcopy
from itertools import permutations
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from operation_graph import Branch, Call, Region
from source_sequence import Precedence


def operation(label, key, **params):
    return {"kind": "operation", "capability": label, "id": key, "params": params}


def document(*nodes):
    return {"workflows": [{"body": list(nodes)}]}


def inventory(*sentences):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = " ".join(sentences)
    return data


def installed(data, label, capability, fields, required, outputs):
    data["input"]["moduleBindings"].append({
        "uses": label, "capabilities": [capability], "inputs": fields,
        "requiredInputs": required, "outputs": outputs, "requiredOutputs": [],
        "literalKinds": {kind: [kind] for kind in set(fields.values())},
        "requiredSystemConfig": {"meter": []}, "publicSystemInputs": {}, "sensitiveInputs": [],
        "additionalParams": False, "continuity": {"requires": [], "provides": []}})


class OmissionReviewTests(TestCase):
    def test_correcting_an_omitted_result_must_not_force_a_different_recipient(self):
        data = inventory("Sample sample-81.", "Deliver the returned value to observer-68.")
        first = [catalog.SCOPE, {"actions": {"c1": "SAMPLE", "c2": "DELIVER"}, "sequence": "listed order"},
                 {"resource": "sample-81"}, {"destination": "observer-68", "content": None},
                 {"c1": "satisfied", "c2": "wrong operand or result"}]
        correction = 'x = SAMPLE(resource="sample-81")\nDELIVER(destination="observer-68", content=x)'
        audit = {"destination": "observer-68", "content": {"from": "s1"}}
        verdict = {"c1": "satisfied", "c2": "satisfied"}
        model = catalog.Model([*map(json.dumps, first), correction, json.dumps(audit), json.dumps(verdict)])
        result, usage, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
        source, target = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"destination": "observer-68", "content": "ref:" + source["id"]}, target["params"])
        self.assertIn("For each source clause", model.calls[-1]["messages"][0]["content"])
        self.assertEqual(len(model.calls) * 5, usage["completion_tokens"])

    def test_only_a_complete_source_inventory_can_support_a_disputed_call(self):
        sentences = ("Sample seed-21.", "Deliver to sink-07 instead of sink-08 with label box-06.")
        data = inventory(*sentences)
        data["input"]["capabilityCatalog"][1]["optionalParams"].append("label")
        dialogue = catalog.StagedDialogue(data)
        selected = {"SAMPLE", "DELIVER"}
        selection = catalog.RequestedOperations(dialogue)
        selection.pin_program((Call("SAMPLE", sentences[0], clause_id="c1"),
                               Call("DELIVER", sentences[1], clause_id="c2")), selected)
        initial = document(operation("SAMPLE", "read", resource="seed-21"),
                           operation("DELIVER", "send", destination="sink-07"))
        selection.check(initial, selected)
        selection.input_review.dispute({"c2": {"verdict": "wrong operand or result"}})
        ask = Mock()
        unrelated = deepcopy(initial)
        unrelated["workflows"][0]["body"][0]["params"]["note"] = "seed-21"
        for intent in (initial, unrelated):
            with self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(intent, selected, ask=ask)
        ask.assert_not_called()
        repaired = deepcopy(initial)
        repaired["workflows"][0]["body"][1]["params"]["label"] = "box-06"
        verified = {"destination": "sink-07", "label": "box-06", "content": None}
        for decision in (None, {}, {"label": "box-06"}, dict(verified, destination="sink-08"),
                         dict(verified, extra="box-06"), dict(verified, content={"from": "s1"}),
                         dict(verified, label=None), dict(verified, label="seed-21")):
            with self.subTest(decision=decision), self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(repaired, selected, ask=Mock(return_value=decision))
        incorrect = deepcopy(initial)
        incorrect["workflows"][0]["body"][1]["params"]["content"] = "box-06"
        with self.assertRaisesRegex(ValueError, "disputed"):
            selection.check(incorrect, selected, ask=Mock(return_value=verified))
        ask.return_value = verified
        selection.check(repaired, selected, ask=ask)
        selection.input_review.discard_unreviewed()
        with self.assertRaisesRegex(ValueError, "disputed"):
            selection.check(repaired, selected, ask=Mock(return_value={}))
        selection.check(repaired, selected, ask=ask)
        selection.input_review.dispute({"c1": {"verdict": "wrong order or control"}})
        selection.check(repaired, selected, ask=ask)
        self.assertEqual(2, ask.call_count)
        with self.assertRaisesRegex(ValueError, "source-bound"):
            selection.check(initial, selected, ask=ask)

    def test_another_rejection_of_the_complete_call_blocks_replay_before_any_new_model_turn(self):
        instruction = "Deliver to sink-07 with content item-08."
        selection = catalog.RequestedOperations(catalog.StagedDialogue(inventory(instruction)))
        selection.pin_program((Call("DELIVER", instruction, clause_id="c1"),), {"DELIVER"})
        selection.check(document(operation("DELIVER", "s", destination="sink-07")), {"DELIVER"})
        verdict = {"c1": {"verdict": "wrong operand or result"}}
        selection.input_review.dispute(verdict)
        all_fields = dict(destination="sink-07", content="item-08")
        restored = document(operation("DELIVER", "s", **all_fields))
        ask = Mock(return_value=all_fields)
        selection.check(restored, {"DELIVER"}, ask=ask)
        selection.input_review.dispute(verdict)
        with self.assertRaisesRegex(ValueError, "disputed"):
            selection.check(restored, {"DELIVER"}, ask=ask)
        ask.assert_called_once()

    def test_an_extra_or_excluded_input_cannot_be_repaired_by_adding_a_field(self):
        data = inventory("Deliver to sink-07 with content item-08.")
        dialogue = catalog.StagedDialogue(data)
        for verdict in ("extra operation or argument", "used excluded resource", "changed display text"):
            selection = catalog.RequestedOperations(dialogue)
            selection.pin_program((Call("DELIVER", data["input"]["request"]["userText"], clause_id="c1"),),
                                  {"DELIVER"})
            selection.check(document(operation("DELIVER", "s", destination="sink-07")), {"DELIVER"})
            selection.input_review.dispute({"c1": {"verdict": verdict}})
            ask = Mock()
            with self.subTest(verdict=verdict), self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(document(operation("DELIVER", "r", destination="sink-07", content="item-08")),
                                {"DELIVER"}, ask=ask)
            ask.assert_not_called()

    def test_confirmed_literals_keep_installed_types_and_cannot_borrow_context(self):
        instruction = "Sample specimen-44 with flag true and level 1."
        data = inventory(instruction)
        data["input"]["request"]["context"] = {"unrelated": "specimen-99"}
        installed(data, "meter.collect", "SAMPLE", {"resource": "text", "flag": "boolean", "level": "number"},
                  ["resource"], {})
        dialogue = catalog.StagedDialogue(data)
        selection = catalog.RequestedOperations(dialogue)
        selection.pin_program((Call("meter.collect", instruction, clause_id="c1"),), {"SAMPLE"})
        node = dict(operation("SAMPLE", "read", resource="specimen-44"), uses="meter.collect")
        selection.check(document(node), {"SAMPLE"})
        selection.input_review.dispute({"c1": {"verdict": "wrong operand or result"}})
        answer = {"resource": "specimen-44", "flag": "true", "level": "1"}
        ask = Mock(return_value=answer)
        for flag, level in ((1, 1), (True, True)):
            node["params"].update(flag=flag, level=level)
            with self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(document(node), {"SAMPLE"}, ask=ask)
        node["params"].update(flag=True, level=1)
        forged = dict(answer, resource={"context": "/unrelated"})
        with self.assertRaisesRegex(ValueError, "disputed"):
            selection.check(document(node), {"SAMPLE"}, ask=Mock(return_value=forged))
        selection.check(document(node), {"SAMPLE"}, ask=ask)
        self.assertNotIn("/unrelated", json.dumps(ask.call_args.args[1]))

    def test_generated_roles_cannot_disguise_a_repeated_assignment_as_a_new_one(self):
        rng = Random(5573661)
        for i in range(24):
            operation_name = f"OP{rng.getrandbits(42):X}"
            name, alias, value = [f"field{rng.getrandbits(42):x}" for _ in range(3)]
            target, payload = [f"x-{rng.getrandbits(42):x}" for _ in range(2)]
            verb = ("Send to", "Odešli na", "Sende an", "Envía a")[i % 4]
            instruction = f"{verb} {target}, {value} {payload}."
            data = inventory(instruction)
            data["input"]["capabilityCatalog"][1].update(
                capability=operation_name, requiredParams=[], optionalParams=[name, alias, value],
                authoringAliases={name: [alias]})
            selected = {operation_name}
            selection = catalog.RequestedOperations(catalog.StagedDialogue(data))
            selection.pin_program((Call(operation_name, instruction, clause_id="c1"),), selected)
            original = operation(operation_name, "before", **{name: target})
            selection.check(document(original), selected)
            selection.input_review.dispute({"c1": {"verdict": "wrong operand or result"}})
            renamed = operation(operation_name, "after", **{alias: target})
            ask = Mock(return_value={name: target, alias: None, value: payload})
            with self.subTest(iteration=i), self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(document(renamed), selected, ask=ask)
            ask.assert_not_called()
            renamed["params"][value] = payload
            duplicate = {name: target, alias: target, value: payload}
            with self.assertRaisesRegex(ValueError, "disputed"):
                selection.check(document(renamed), selected, ask=Mock(return_value=duplicate))
            selection.check(document(renamed), selected, ask=ask)

    def test_reordered_calls_keep_the_exact_producer_and_output_despite_id_reallocation(self):
        sentences = ("Sample point-55.", "Measure point-45.", "Deliver the sampled value to sink-09.")
        data = inventory(*sentences)
        entries = data["input"]["capabilityCatalog"]
        entries.append(dict(entries[0], capability="MEASURE", description="Measure"))
        for label, capability in (("meter.observe", "SAMPLE"), ("meter.weigh", "MEASURE")):
            installed(data, label, capability, {"resource": "text"}, ["resource"], {"value": "text", "raw": "text"})
        dialogue = catalog.StagedDialogue(data)
        calls = [Call(label, sentence, clause_id=f"c{i}") for i, (label, sentence) in
                 enumerate(zip(("meter.observe", "meter.weigh", "DELIVER"), sentences), 1)]
        selected = {"SAMPLE", "MEASURE", "DELIVER"}

        def proposal(order, prefix, ref=None):
            nodes = []
            for index in order:
                node = operation(("SAMPLE", "MEASURE", "DELIVER")[index], f"{prefix}-{index}")
                if index == 2:
                    node["params"]["destination"] = "sink-09"
                    if ref is not None:
                        node["params"]["content"] = "ref:" + prefix + "_" + ref
                else:
                    node["uses"] = calls[index].label
                    node["params"]["resource"] = ("point-55", "point-45")[index]
                nodes.append(node)
            return document(*nodes)

        for order in permutations(range(3)):
            if order.index(0) > order.index(2):
                continue
            selection = catalog.RequestedOperations(dialogue)
            selection.pin_precedence(calls, (Precedence(0, 2, 2, sentences[2]),))
            selection.check(proposal((0, 1, 2), "old"), selected)
            selection.input_review.dispute({"c3": {"verdict": "wrong operand or result"}})
            proof = {"destination": "sink-09", "content": {"from": f"s{order.index(0)+1}.value"}}
            ask = Mock(return_value=proof)
            for ref in ("0.raw", "1.value", "1.raw"):
                with self.subTest(order=order, ref=ref), self.assertRaises(ValueError):
                    selection.check(proposal(order, "changed", ref), selected, ask=ask)
            selection.check(proposal(order, "changed", "0.value"), selected, ask=ask)
            # Neither the field to restore nor the candidate ID may bias a new source decision.
            self.assertTrue(all(call.args == ask.call_args.args for call in ask.call_args_list))
            self.assertNotIn("changed_", str(ask.call_args))

    def test_a_result_local_to_a_control_cannot_fill_a_missing_outer_input(self):
        sentences = ("Sample point-55.", "Sample point-32.", "Deliver the first value to target-04.")
        dialogue = catalog.StagedDialogue(inventory(*sentences))
        first = Call("SAMPLE", sentences[0], clause_id="c1")
        nested = Call("SAMPLE", sentences[1], clause_id="c2")
        last = Call("DELIVER", sentences[2], clause_id="c3")
        hidden = operation("SAMPLE", "hidden", resource="point-32")
        controls = [
            (Region((nested,), retry=(2, 4)), dict(kind="retry", body=[hidden], maxAttempts=2, delaySeconds=4)),
            (Branch("flag", (nested,)), dict(kind="branch", when="ref:flag", then=[hidden])),
            (Region((nested,), (nested,), "recover"), dict(kind="attempt", disposition="recover", body=[hidden],
                                                           onFailure=[dict(hidden, id="other")]))]
        for control, node in controls:
            selection = catalog.RequestedOperations(dialogue)
            selected = {"SAMPLE", "DELIVER"}
            selection.pin_program((first, control, last), selected)
            consumer = operation("DELIVER", "send", destination="target-04")
            initial = document(operation("SAMPLE", "visible", resource="point-55"), node, consumer)
            selection.check(initial, selected)
            selection.input_review.dispute({"c3": {"verdict": "wrong operand or result"}})
            ask = Mock(return_value={"destination": "target-04", "content": {"from": "s1"}})
            consumer["params"]["content"] = "ref:hidden"
            with self.subTest(control=control), self.assertRaisesRegex(ValueError, "visible"):
                selection.check(initial, selected, ask=ask)
            ask.assert_not_called()
            consumer["params"]["content"] = "ref:visible"
            selection.check(initial, selected, ask=ask)
            self.assertNotIn("point-32", ask.call_args.args[0][-1]["content"])

    def test_a_quoted_span_cannot_supply_a_second_operand_from_just_one_of_its_words(self):
        for phrase in ('"north rack-8"', '«north rack-8»', '“north rack-8”'):
            for target in ("north", "rack-8"):
                for explicit in (False, True):
                    text = f"Deliver {phrase}" + (f" to {target}." if explicit else ".")
                    dialogue = catalog.StagedDialogue(inventory(text))
                    selection = catalog.RequestedOperations(dialogue)
                    selection.pin_program((Call("DELIVER", text, clause_id="c1"),), {"DELIVER"})
                    node = operation("DELIVER", "send", destination=target)
                    selection.check(document(node), {"DELIVER"})
                    selection.input_review.dispute({"c1": {"verdict": "wrong operand or result"}})
                    node["params"]["content"] = "north rack-8"
                    audit = Mock(return_value=dict(node["params"]))
                    with self.subTest(phrase=phrase, target=target, explicit=explicit):
                        if explicit:
                            selection.check(document(node), {"DELIVER"}, ask=audit)
                        else:
                            with self.assertRaises(ValueError):
                                selection.check(document(node), {"DELIVER"}, ask=audit)
