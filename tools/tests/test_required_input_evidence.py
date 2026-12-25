# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise source input binding against independently generated assignments."""
from copy import deepcopy
from itertools import product
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

from test_authoring_staged import capability
import test_catalog_author as catalog
from catalog_author import catalog_draft
from operation_graph import Call, Region, compile_operations
from source_slots import review_result_descriptions
from staged_profile import StagedDialogue


def draft_for(text, *entries):
    payload = catalog.inputs()
    payload["input"]["request"]["userText"] = text
    payload["input"]["capabilityCatalog"] = list(entries)
    return catalog_draft(StagedDialogue(payload))


class RequiredInputEvidenceTests(TestCase):
    def test_every_omission_mask_for_generated_multi_input_signatures(self):
        rng = Random(702105)
        for verb in ("Bind", "Přiřaď", "Vincula", "Verbinde"):
            for width in range(2, 6):
                fields = ["arg" + "".join(rng.choices("abcdefghi", k=8)) for _ in range(width)]
                op = "V" + str(rng.getrandbits(20))
                originals = {field: "uid-" + str(rng.getrandbits(32)) for field in fields}
                source = verb + " " + " ".join(f"{field} {value}" for field, value in originals.items()) + "."
                owner = {value: name for name, value in originals.items()}
                for mask in product([True, False], repeat=width):
                    draft = draft_for(source, capability(op, fields))
                    extracted = {key: originals[key] if keep else None for key, keep in zip(fields, mask)}
                    pending = {key for key, value in extracted.items() if value is None}

                    def decisions(messages, schema, limit, phase):
                        if phase == "source operation inputs":
                            return extracted
                        self.assertEqual("omitted input evidence", phase)
                        focus = json.loads(messages[-1]["content"])
                        offered = {spec["name"]: key for key, spec in focus["inputs"].items()}
                        self.assertEqual(pending, offered.keys())
                        self.assertEqual({originals[k] for k in pending},
                                         {item["quote"] for item in focus["candidates"].values()})
                        # Match by original identity, independent of proposal order and candidate numbering.
                        return {key: offered[owner[item["quote"]]] for key, item in focus["candidates"].items()}

                    with self.subTest(verb=verb, width=width, mask=mask):
                        ask = Mock(side_effect=decisions)
                        reply = compile_operations(draft, [Call(op, source)], ask=ask)
                        node, = reply["normalizedIntent"]["workflows"][0]["body"]
                        self.assertEqual(originals, node["params"])
                        self.assertEqual(1 + bool(pending), ask.call_count)

    def test_full_catalog_path_preserves_names_overlapping_identifiers_and_result_edges(self):
        payload = catalog.inputs()
        payload["input"]["request"]["userText"] = "Read tray-31. Move rack-12 to rack-1 with the returned value."
        payload["input"]["capabilityCatalog"] = [
            capability("READ", ["part"]),
            dict(capability("MOVE", ["source", "unused", "content"]), optionalParams=["alias"],
                 authoringAliases={"source": ["alias"]})]
        replies = [catalog.SCOPE, {"actions": {"c1": "READ", "c2": "MOVE"}, "sequence": "listed order"},
                   {"part": "tray-31"}, {"source": "rack-12", "unused": None, "content": {"from": "s1"}},
                   {"v1": "i2"}, {"c1": "satisfied", "c2": "satisfied"}]
        model = catalog.Model(map(json.dumps, replies), selected=("READ", "MOVE"))
        response, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, payload)
        producer, consumer = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"source": "rack-12", "unused": "rack-1", "content": "ref:" + producer["id"]},
                         consumer["params"])
        self.assertEqual([producer["id"]], consumer["requires"])
        evidence = json.loads(model.calls[-2]["messages"][-1]["content"])
        self.assertEqual(["unused"], [spec["name"] for spec in evidence["inputs"].values()])
        self.assertEqual(["rack-1"], [row["quote"] for row in evidence["candidates"].values()])

    def test_conflicts_exclusions_and_unknown_assignments_never_supply_missing_inputs(self):
        source = "Move bin-21 to bin-42, excluding bin-43."
        draft = draft_for(source, capability("MOVE", ["origin", "destination"]))
        first = {"origin": "bin-21", "destination": None}
        for decision in ({"v1": "i2", "v2": "i2"}, {"v1": "i2", "v2": "unclear"},
                         {"v1": "unused", "v2": "unused"}, {"v1": "i1", "v2": "unused"},
                         {"v1": "i2"}, {"v1": "i2", "v2": "unused", "v3": "i2"},
                         {"v1": "i2", "v2": []}, {"v1": "i2", "v2": "bin-42"}):
            with self.subTest(decision=decision), self.assertRaises(ValueError):
                compile_operations(draft, [Call("MOVE", source)], ask=Mock(side_effect=[first, decision]))
        valid = Mock(side_effect=[first, {"v1": "i2", "v2": "unused"}])
        result = compile_operations(draft, [Call("MOVE", source)], ask=valid)
        self.assertEqual({"origin": "bin-21", "destination": "bin-42"},
                         result["normalizedIntent"]["workflows"][0]["body"][0]["params"])

    def test_quoted_phrases_are_indivisible_and_sibling_operands_are_unavailable(self):
        source = 'Send "north rack-8" to bay-3.'
        draft = draft_for(source + " Ignore bay-8.", capability("SEND", ["package", "destination"]))
        ask = Mock(side_effect=[{"package": None, "destination": "bay-3"}, {"v1": "i1"}])
        result = compile_operations(draft, [Call("SEND", source)], ask=ask)
        self.assertEqual({"package": "north rack-8", "destination": "bay-3"},
                         result["normalizedIntent"]["workflows"][0]["body"][0]["params"])
        source = 'Send "north rack-8".'
        draft = draft_for(source + " Ignore bay-8.", capability("SEND", ["package", "destination"]))
        ask = Mock(side_effect=[{"package": "north rack-8", "destination": None}])
        with self.assertRaises(ValueError):
            compile_operations(draft, [Call("SEND", source)], ask=ask)
        self.assertEqual(1, ask.call_count)

    def test_partial_words_inside_quotes_cannot_be_promoted_to_a_separate_input(self):
        for pair in ('""', "''", "``", "«»", "‹›", "„“", "“”", "‚‘", "‘’", "「」", "『』"):
            for word in ("north", "rack-8"):
                phrase = f"{pair[0]}north rack-8{pair[1]}"
                for tail in (".", " to bay-3.", " to rack-88."):
                    source = f"Send {phrase}{tail}"
                    draft = draft_for(source, capability("SEND", ["package", "destination"]))
                    ask = Mock(side_effect=[{"package": word, "destination": None}])
                    with self.subTest(source=source, word=word), self.assertRaisesRegex(ValueError, "quoted operand"):
                        compile_operations(draft, [Call("SEND", source)], ask=ask)
                    self.assertEqual(1, ask.call_count)
                source = f"Send {phrase} to {word}."
                draft = draft_for(source, capability("SEND", ["package", "destination"]))
                ask = Mock(side_effect=[{"package": None, "destination": word}, {"v1": "i1"}])
                result = compile_operations(draft, [Call("SEND", source)], ask=ask)
                node, = result["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual({"package": "north rack-8", "destination": word}, node["params"])

    def test_only_compatible_visible_output_can_supply_a_missing_typed_input(self):
        first = "Scan shelf-55."
        second = "Accept for bin-61 using the returned flag."
        payload = catalog.inputs()
        payload["input"]["request"]["userText"] = first + " " + second
        payload["input"]["capabilityCatalog"] = [capability("SCAN", ["item"]), capability("ACCEPT", ["bin", "flag"])]
        common = dict(requiredSystemConfig={"station": []}, sensitiveInputs=[], additionalParams=False,
                      literalKinds={"text": ["text"], "boolean": ["boolean"]}, continuity={"requires": [], "provides": []})
        payload["input"]["moduleBindings"] = [
            dict(common, uses="station.scan", capabilities=["SCAN"], inputs={"item": "text"}, requiredInputs=["item"],
                 outputs={"data": "text", "ready": "boolean"}, requiredOutputs=["data", "ready"]),
            dict(common, uses="station.accept", capabilities=["ACCEPT"], inputs={"bin": "text", "flag": "boolean"},
                 requiredInputs=["bin", "flag"], outputs={}, requiredOutputs=[])]
        draft = catalog_draft(StagedDialogue(payload))
        source, target = Call("station.scan", first), Call("station.accept", second)
        packets = [{"item": "shelf-55"}, {"bin": "bin-61", "flag": None}]
        ask = Mock(side_effect=[*packets, {"v1": "i2"}])
        result = compile_operations(draft, [source, target], ask=ask)
        producer, consumer = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:" + producer["id"] + ".ready", consumer["params"]["flag"])
        self.assertEqual("bin-61", consumer["params"]["bin"])
        candidates = json.loads(ask.call_args.args[0][-1]["content"])["candidates"]
        self.assertEqual(["s1.ready"], [value["from"] for value in candidates.values()])
        # A failed protected call cannot supply a value to the recovery arm.
        ask = Mock(side_effect=packets)
        with self.assertRaises(ValueError):
            compile_operations(draft, [Region((source,), (target,), "recover")], ask=ask)
        self.assertEqual(2, ask.call_count)


class ResultDescriptionTests(TestCase):
    def setUp(self):
        self.clauses = {
            "c1": "Prepare lot-28.", "c2": "Record note-63.",
            "c3": ("Paint tray-43 using the generated pigment with tint ochre and mark it with the "
                   "returned index, retaining the original lot as the trace.")}
        self.draft = draft_for(" ".join(self.clauses.values()),
                               capability("PREPARE", ["lot"]), capability("RECORD", ["note"]),
                               dict(capability("PAINT", ["tray"]), optionalParams=["pigment", "tint"]),
                               dict(capability("MARK", ["tray"]), optionalParams=["index", "trace"]))
        self.sketch = ('lot = PREPARE(lot="lot-28")\nRECORD(note="note-63")\n'
                       'PAINT(tray="tray-43", pigment="the generated pigment", tint="ochre")\n'
                       'MARK(tray="tray-43", index="the returned index", trace=lot)')
        self.decisions = {"s3": "pigment from s1", "s4": "index from s3"}

    def test_correcting_copied_prose_keeps_independent_values_and_edges(self):
        layout = {}
        proposal = self.draft.read(self.sketch, capture_layout=layout)
        review_result_descriptions(layout, proposal, self.clauses, Mock(return_value=self.decisions))
        producer, record, paint, mark = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"tray": "tray-43", "pigment": "ref:" + producer["id"], "tint": "ochre"},
                         paint["params"])
        self.assertEqual([record["id"], producer["id"]], paint["requires"])
        self.assertEqual({"tray": "tray-43", "index": "ref:" + paint["id"], "trace": "ref:" + producer["id"]},
                         mark["params"])
        self.assertEqual([paint["id"], producer["id"]], mark["requires"])
        # A newer review can legitimately remove an optional input. Never
        # copy it back from the original sketch while repairing another field.
        updated = self.draft.read(self.sketch.replace(', tint="ochre"', ''))
        review_result_descriptions(layout, updated, self.clauses, Mock(return_value=self.decisions))
        self.assertNotIn("tint", updated["normalizedIntent"]["workflows"][0]["body"][2]["params"])

    def test_a_conflict_in_either_consumer_aborts_the_whole_review(self):
        for redirected in (dict(self.decisions, s3="tint from s1"), dict(self.decisions, s4="trace from s3")):
            layout = {}
            proposal = self.draft.read(self.sketch, capture_layout=layout)
            original = deepcopy(proposal)
            with self.subTest(redirected=redirected), self.assertRaisesRegex(ValueError, "independently bound"):
                review_result_descriptions(layout, proposal, self.clauses, Mock(return_value=redirected))
            self.assertEqual(original, proposal)
