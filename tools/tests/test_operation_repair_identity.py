# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check source ownership across complete model replacements and generated ID changes."""
from copy import deepcopy
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from operation_graph import Call, Region, compile_operations
from staged_profile import ClauseSelection


class RepairIdentityTests(TestCase):
    def test_handler_survives_disputed_arguments_missing_and_reversed_outlines(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample plate-47. On failure deliver to vault-93 and propagate the failure.")
        start = [dict(catalog.SCOPE, **{"failure-only work": "c2"}),
                 {"handler": "deliver to vault-93"}, {"action": "DELIVER"}]
        ordinary = [{"operation": "SAMPLE", "clause": "c1"}]
        handler = [{"operation": "DELIVER", "clause": "c2"}]
        accepted = json.dumps({"c1": "satisfied", "c2": "satisfied"})
        sample = 'SAMPLE(resource="plate-47")'
        deliver = 'DELIVER(destination="vault-93")'

        def sketch(work, failure):
            return f"try:\n    {work}\nexcept Failure:\n    {failure}\n    raise"

        for outline in ([{"ordinary": ordinary, "onFailure": handler}, {"resource": "plate-47"},
                         {"destination": "vault-93", "content": None},
                         {"c1": "wrong operand or result", "c2": "satisfied"}],
                        [{}], [{"ordinary": handler, "onFailure": ordinary}]):
            for last in (sketch(sample, deliver), sketch(deliver, sample)):
                wrong = sketch(deliver, sample)
                replies = [*map(json.dumps, start + outline), wrong, "Use requested inputs", wrong, last, accepted]
                model = catalog.Model(replies)
                result = catalog.CatalogAuthorTests().complete(model, 2048, data)[0]
                if last == wrong:
                    self.assertEqual("cannot-plan", result["kind"])
                    self.assertIn("failure action", result["reason"])
                else:
                    region, = result["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual("propagate", region["disposition"])
                    self.assertEqual("SAMPLE", region["body"][0]["capability"])
                    self.assertEqual("DELIVER", region["onFailure"][0]["capability"])

    def test_generated_repair_preserves_source_fields_producer_and_control_path(self):
        random = Random(5380)
        for i in range(24):
            data = catalog.inputs()
            read, write = data["input"]["capabilityCatalog"]
            names = [f"OP{random.getrandbits(42):X}" for _ in range(2)]
            read["capability"], write["capability"] = names
            a, b, target = [f"x-{random.getrandbits(42):x}" for _ in range(3)]
            ordinal = "first" if i % 2 == 0 else "second"
            text = f"Read {a}. Read {b}. Send the {ordinal} value to {target}."
            protected = i % 3 == 0
            if protected:
                text += f" On failure send to {a}."
            data["input"]["request"]["userText"] = text
            dialogue = catalog.StagedDialogue(data)
            draft = catalog.catalog_draft(dialogue)
            selection = catalog.RequestedOperations(dialogue)
            selected = selection.read({"operations": names})
            clauses = ClauseSelection(dialogue).clauses
            program = [Call(names[0], clauses["c1"]), Call(names[0], clauses["c2"]), Call(names[1], clauses["c3"])]
            replies = [{"resource": a}, {"resource": b}, {"destination": target, "content": {"from": f"s{1 + i % 2}"}}]
            if protected:
                program = [Region(tuple(program), (Call(names[1], clauses["c4"]),), "propagate")]
                replies.append({"destination": a, "content": None})
            intent = compile_operations(draft, program, ask=Mock(side_effect=replies),
                                        selection=selection)["normalizedIntent"]
            selection.check(intent, selected)
            def body(doc):
                group = doc["workflows"][0]["body"]
                return group[0]["body"] if protected else group

            self.assertEqual("ref:s" + str(1 + i % 2), body(intent)[2]["params"]["content"])
            renamed = deepcopy(intent)
            ids = {node["id"]: f"new-{j}" for j, node in enumerate(body(renamed))}
            for node in body(renamed):
                node["id"] = ids[node["id"]]
                if "requires" in node:
                    node["requires"] = [ids[k] for k in node["requires"]]
            body(renamed)[2]["params"]["content"] = f"ref:new_{i % 2}"
            selection.check(renamed, selected)
            for value in (f"ref:new_{1 - i % 2}", f"ref:new_{i % 2}.status", target, None):
                mutant = deepcopy(renamed)
                consumer = body(mutant)[2]
                if value is None:
                    del consumer["params"]["content"]
                else:
                    consumer["params"]["content"] = value
                with self.subTest(iteration=i, value=value), self.assertRaisesRegex(ValueError, "source"):
                    selection.check(mutant, selected)
                selection.check(renamed, selected)
            if protected:
                region, = renamed["workflows"][0]["body"]
                region["onFailure"][0], region["body"][2] = region["body"][2], region["onFailure"][0]
                with self.assertRaises(ValueError):
                    selection.check(renamed, selected)
