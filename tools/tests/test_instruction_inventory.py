# Copyright (c) 2026 Milan Kucera. All rights reserved.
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
