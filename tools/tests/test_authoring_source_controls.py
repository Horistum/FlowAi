"""Policy decisions align to the protected work while ordinary errors retain a failed outcome."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_draft
from source_control_review import review_control_policy
from staged_profile import ClauseSelection, StagedDialogue
from test_catalog_author import inputs


class ControlReviewTests(unittest.TestCase):
    def setUp(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = (
            "Sample node-blue at most six times, 11 seconds apart. "
            "Sample node-red at most seven times, nine seconds apart. "
            "Deliver failures to observer. A blue failure stops the run, but recover after a red failure.")
        dialogue = StagedDialogue(payload)
        self.draft = catalog_draft(dialogue)
        self.clauses = ClauseSelection(dialogue).clauses
        self.code = ('try:\n    with retry(attempts=3, delay=1):\n        SAMPLE("node-blue")\n'
                     'except Failure:\n    DELIVER("observer")\n'
                     'try:\n    with retry(attempts=4, delay=2):\n        SAMPLE("node-red")\n'
                     'except Failure:\n    DELIVER("observer")\n    raise')

    def test_bounds_and_outcomes_are_independent_for_each_resource(self):
        plan = self.draft.read(self.code)
        replies = iter([{"retry_c1": "region2", "retry_c2": "region4"},
                        {"region1": "ordinary stop", "region3": "continue after handling"}])
        review_control_policy(plan, self.draft, self.clauses, lambda *args: next(replies))
        a, b = plan["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([(6, 11), (7, 9)], [(r["body"][0]["maxAttempts"], r["body"][0]["delaySeconds"]) for r in (a, b)])
        self.assertEqual(("propagate", "recover"), (a["disposition"], b["disposition"]))

    def test_wrong_region_is_rejected_and_merely_mentioned_policy_does_not_create_work(self):
        plan = self.draft.read('SAMPLE("node-blue")')
        with self.assertRaisesRegex(ValueError, "retry around the work"):
            review_control_policy(plan, self.draft, self.clauses,
                                  lambda *args: {"retry_c1": "missing or wrong region", "retry_c2": "available only"})
        review_control_policy(plan, self.draft, self.clauses, lambda *args: {"retry_c1": "available only", "retry_c2": "available only"})
        self.assertEqual("operation", plan["normalizedIntent"]["workflows"][0]["body"][0]["kind"])

    def test_explicit_workflow_modifiers_support_a_launch_but_cannot_create_one(self):
        from catalog_author import ControlSelection, RequestedOperations
        d = self.draft.dialogue
        key = "on-demand workflow start"
        control = {field: "absent" for field in [*ControlSelection.controls, ControlSelection.iteration]}
        examples = (
            ("We need a manually triggered quality job.", True),
            ("Vytvoř ručně spouštěnou úlohu pro sklady.", True),
            ("Ein manuell gestarteter Workflow für Messwerte.", True),
            ("Una tarea de ejecución manual.", True),
            ("Do not use a manually started workflow.", False),
            ("Nechci ručně spouštěnou úlohu.", False),
            ("The job requires manual approval before it continues.", False),
            ('Print the words "manually triggered workflow".', False))
        for text, requested in examples:
            for selected in (True, False):
                packet = {**control, key: "c1" if selected else "absent"}
                with self.subTest(text=text, selected=selected):
                    result = ControlSelection.resolve_controls(packet, {"c1": text}, d, RequestedOperations(d),
                                                               lambda *_: {"launchMechanism": None})
                    self.assertEqual(selected and requested, key in result["controls"])
