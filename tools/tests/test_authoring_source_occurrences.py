"""Source-backed duplicate resolution never repoints data or removes independent error paths."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_draft
from source_occurrences import reconcile_occurrences
from staged_profile import StagedDialogue
from test_catalog_author import inputs


class SourceOccurrenceTests(unittest.TestCase):
    def setUp(self):
        self.dialogue = StagedDialogue(inputs())
        self.draft = catalog_draft(self.dialogue)

    def revise(self, program, *answers):
        packets = iter(answers)
        original = self.draft.read(program)
        result = reconcile_occurrences(original, self.dialogue, lambda *args: next(packets))
        return result["normalizedIntent"]["workflows"][0]["body"]

    def test_removing_a_redundant_operation_splices_only_its_ordering_edge(self):
        source = 'SAMPLE("node-blue")\nSAMPLE("node-blue")\nDELIVER("observer")'
        body = self.revise(source, {"occurrences": "1"}, {"occurrence1": "s1"})
        self.assertEqual(["s1", "s3"], [node["id"] for node in body])
        self.assertEqual(["s1"], body[1]["requires"])
        body = self.revise(source, {"occurrences": "2"})
        self.assertEqual(["s1", "s2", "s3"], [node["id"] for node in body])

    def test_a_referenced_producer_and_a_handler_do_not_disappear(self):
        source = 'SAMPLE("node-blue")\nv = SAMPLE("node-blue")\nDELIVER("observer", content=v)'
        with self.assertRaisesRegex(ValueError, "producer explicitly"):
            self.revise(source, {"occurrences": "1"}, {"occurrence1": "s1"})
        body = self.revise('try:\n    SAMPLE("node-blue")\nexcept Failure:\n    SAMPLE("node-blue")')
        self.assertEqual("attempt", body[0]["kind"])
        self.assertEqual(1, len(body[0]["onFailure"]))

    def test_an_uncertain_count_does_not_authorize_deletion(self):
        with self.assertRaisesRegex(ValueError, "clarification or correction"):
            self.revise('SAMPLE("node-blue")\nSAMPLE("node-blue")', {"occurrences": "different or unclear"})
