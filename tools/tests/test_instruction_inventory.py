# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Preserve positive work when an independent prohibition occupies a source clause."""
import unittest
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import catalog_draft
from source_sequence import check_instruction_order, instruction_order
from source_operands import review_channel
from staged_profile import ClauseSelection, StagedDialogue


class InstructionInventoryTests(unittest.TestCase):
    def test_exclusion_does_not_remove_order_or_change_argument_ownership(self):
        for take, send, omit in (
                ("Sample meter-21.", "Deliver to red-team after sampling.", "Do not reboot."),
                ("Změř meter-21.", "Po měření předej red-team.", "Nerestartuj."),
                ("Prüfe meter-21.", "Danach an red-team senden.", "Nicht neu starten.")):
            for position in range(3):
                sentences = [take, send]
                labels = ["SAMPLE", "DELIVER"]
                sentences.insert(position, omit)
                labels.insert(position, "prohibition only")
                data = inputs()
                data["input"]["request"]["userText"] = " ".join(sentences)
                draft = catalog_draft(StagedDialogue(data))
                clauses = ClauseSelection(draft.dialogue).clauses
                actions = dict(zip(clauses, labels, strict=True))
                reply = {"actions": actions, "sequence": "listed order"}
                selected = {"SAMPLE", "DELIVER"}
                commands = instruction_order(draft, selected, clauses, {}, Mock(return_value=reply))
                self.assertEqual([(c.label, c.evidence) for c in commands], [("SAMPLE", take), ("DELIVER", send)])
                wrong = draft.read('DELIVER(destination="red-team")\nSAMPLE(resource="meter-21")')
                with self.assertRaisesRegex(ValueError, "source instruction order"):
                    check_instruction_order(draft, wrong["normalizedIntent"], commands, Mock())
                for mutation in (dict(reply, sequence="explicit reordering"), dict(reply, sequence="uncertain"),
                                 *(dict(reply, actions={**actions, list(clauses)[position]: val})
                                   for val in ("SAMPLE", "other or compound", None))):
                    self.assertIsNone(instruction_order(draft, selected, clauses, {}, Mock(return_value=mutation)))

    def test_channel_evidence_cannot_be_a_translation_or_a_substring(self):
        data = inputs()
        source = "Doruč do kanálu red-team."
        data["input"]["request"]["userText"] = source
        dialogue = StagedDialogue(data)
        for word in ("channel", "kanál", "red"):
            model = Mock(return_value={"channelWording": word})
            with self.assertRaisesRegex(ValueError, "supplied literal"):
                review_channel(dialogue, {"channel": "red-team"}, source, dialogue.arguments, model)
            alternatives = model.call_args.args[1]["properties"]["channelWording"]["oneOf"]
            self.assertIn({"type": "null"}, alternatives)
            self.assertIn("kanálu", alternatives[1]["enum"])
            self.assertNotIn(word, alternatives[1]["enum"])

    def test_repairs_constrain_operands_without_restricting_translation_or_questions(self):
        data = inputs()
        data["input"]["request"]["userText"] = "Read «grid eight». Report to desk-82."
        draft = catalog_draft(StagedDialogue(data))
        grammar = draft.grammar(source_literals=True).splitlines()
        rules = dict(line.split(" ::= ", 1) for line in grammar)
        self.assertIn('grid eight', rules["copied"])
        self.assertIn('desk-82', rules["copied"])
        self.assertIn('"quote(" copied ")"', rules["value"])
        self.assertIn('"term(" copied ", " string ")"', rules["value"])
        self.assertIn("string", rules["decision"])
        with self.assertRaises(ValueError):
            draft.read('SAMPLE(resource="grid seven")')
        data["input"]["request"]["userText"] = " ".join(f"parameter-{i}" for i in range(75))
        long = catalog_draft(StagedDialogue(data))
        self.assertEqual(long.grammar(), long.grammar(source_literals=True))

    def test_explicit_temporal_edges_override_position_guesses_before_binding(self):
        from source_sequence import single_occurrences
        from source_operands import review_source_operands
        from catalog_author import RequestedOperations
        for first, last in (("Measure sensor-31", "Forward to team-88 after measure"),
                            ("Forward to team-88 before measure", "Measure sensor-31")):
            for clauses in ((first, last), (last, first)):
                data = inputs()
                data["input"]["request"]["userText"] = ". ".join(clauses) + "."
                draft = catalog_draft(StagedDialogue(data))
                evidence = ClauseSelection(draft.dialogue).clauses
                authority = RequestedOperations(draft.dialogue)
                by_name = {"SAMPLE": "Measure sensor-31", "DELIVER": next(s for s in clauses if "Forward" in s)}
                labels = {name: draft.choices[name] for name in by_name}
                cells = {"SAMPLE": {"resource": "sensor-31"}, "DELIVER": {"destination": "team-88", "content": None}}
                expected = ["SAMPLE", "DELIVER"] if first.startswith("Measure") else ["DELIVER", "SAMPLE"]
                inventory = {name: {"clause": f"c{clauses.index(sentence) + 1}", "position": 2 - expected.index(name)}
                             for name, sentence in by_name.items()}
                model = Mock(side_effect=[inventory, *(cells[name] for name in expected)])
                result = single_occurrences(draft, labels, evidence, False, model, selection=authority)
                intent = result["normalizedIntent"]
                nodes = intent["workflows"][0]["body"]
                self.assertEqual(expected, [node["capability"] for node in nodes])
                self.assertEqual([nodes[0]["id"]], nodes[1]["requires"])
                self.assertNotIn(" after ", authority.expected_program[1].evidence)
                self.assertNotIn(" before ", authority.expected_program[0].evidence)
                evidence["extra"] = "Do not delete sensor-31 after forward."
                review_source_operands(draft.dialogue, intent, evidence, Mock())
                nodes.reverse()
                with self.assertRaisesRegex(ValueError, "source dependencies"):
                    review_source_operands(draft.dialogue, intent, evidence, Mock())

    def test_order_references_are_complete_unique_and_acyclic(self):
        from operation_graph import Call
        from source_sequence import temporal_order
        a = Call("A", "Label ticket-12.")
        b = Call("B", "Index marker-39 after label.")
        c = Call("C", "Ship artifact-22 after index.")
        self.assertEqual(["A", "B", "C"], [step.label for step in temporal_order([c, b, a])])
        for tail in ("Index ‘after label’.", "Index 4 after labels.", "Index 4 not after label.",
                     "Index 4 after label-extra.", "Label another after label."):
            self.assertIsNone(temporal_order([a, Call("B", tail)]))
        self.assertIsNone(temporal_order([a, b, Call("D", "Sweep unrelated.")]))
        with self.assertRaisesRegex(ValueError, "cycle"):
            temporal_order([Call("A", "Label ticket-12 after index."), b])

    def test_explicit_intervals_disallow_invented_runtime_edges(self):
        from source_operands import review_source_operands
        for field, role, amount in (("ttl", "TTL = ", "90s"), ("duration", "duration ", "3h"),
                                    ("retention", "retaining ", "11d"), ("window", "window: ", "PT2M")):
            data = inputs()
            data["input"]["capabilityCatalog"][0]["optionalParams"] = [field]
            text = f"Sample device-92 {role}{amount}."
            data["input"]["request"]["userText"] = text
            dialogue = StagedDialogue(data)
            node = {"kind": "operation", "id": "test", "capability": "SAMPLE", "params": {"resource": "device-92"}}
            intent = {"workflows": [{"body": [node]}]}
            review_source_operands(dialogue, intent, {"a": text}, Mock())
            self.assertEqual(amount, node["params"][field])
            node["params"][field] = "ref:other"
            with self.assertRaisesRegex(ValueError, "explicitly supplied interval"):
                review_source_operands(dialogue, intent, {"a": text}, Mock())
            del node["params"][field]
            review_source_operands(dialogue, intent, {"a": text.replace(role, "not " + role)}, Mock())
            self.assertNotIn(field, node["params"])

    def test_punctuation_does_not_decide_the_direction_of_a_transfer(self):
        from operation_graph import Call
        for verb, preposition in (("Move", "into"), ("Přesuň", "do"), ("Verschiebe", "nach")):
            for primary, destination in (("pump", "station-east"), ("valve-23", "store"),
                                         ("asset", "outbox"), ("valve-03", "vault-west")):
                data = inputs()
                entry = data["input"]["capabilityCatalog"][0]
                entry.update(capability="RELOCATE", optionalParams=["destination", "target"])
                text = f"{verb} {primary} {preposition} {destination}."
                data["input"]["request"]["userText"] = text
                draft = catalog_draft(StagedDialogue(data))
                commands = [Call("RELOCATE", text)]
                params = {"resource": primary, "destination": destination}
                node = {"capability": "RELOCATE", "params": params}
                intent = {"workflows": [{"body": [node]}]}
                ask = Mock(side_effect=AssertionError("A distinct destination is already accounted for."))
                check_instruction_order(draft, intent, commands, ask)
                self.assertEqual({"resource": primary, "destination": destination}, params)
                node["params"] = {"resource": destination, "destination": primary}
                with self.assertRaisesRegex(ValueError, "source relation"):
                    check_instruction_order(draft, intent, commands, ask)
