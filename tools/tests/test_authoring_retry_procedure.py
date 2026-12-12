"""Finite region binding must preserve controls, source occurrences and required work."""
import unittest
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import catalog_draft, RequestedOperations
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


class RetryProcedureTests(unittest.TestCase):
    def setUp(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample north-8 up to 5 attempts 6 seconds apart. After exhaustion deliver to amber. "
            "Sample south-3 up to 2 attempts 9 seconds apart. After exhaustion deliver to violet and recover.")
        dialogue = StagedDialogue(data)
        self.draft = catalog_draft(dialogue)
        self.clauses = ClauseSelection(dialogue).clauses
        self.regions = {"blocks": [
            {"ordinary": [{"operation": "SAMPLE", "clause": work, "policy": "retry_" + work}],
             "onFailure": [{"operation": "DELIVER", "clause": failure}], "afterHandling": outcome}
            for work, failure, outcome in (("c1", "c2", "propagate"), ("c3", "c4", "recover"))]}

    def compile(self, selected, ask):
        return source_sequence(self.draft, RequestedOperations(self.draft.dialogue), selected, self.clauses,
                               False, ask, protected=True, policies=self.draft.source_retries)

    def test_handler_missing_from_first_inventory_requires_its_own_source_evidence(self):
        model = Mock(side_effect=[self.regions, {"handler": self.clauses["c2"]}, {"action": "DELIVER"},
                                  {"handler": self.clauses["c4"]}, {"action": "DELIVER"},
                                  {"resource": "north-8"}, {"destination": "amber", "content": None},
                                  {"resource": "south-3"}, {"destination": "violet", "content": None}])
        proposal, selected = self.compile({"SAMPLE"}, model)
        self.assertEqual({"SAMPLE", "DELIVER"}, selected)
        regions = proposal["normalizedIntent"]["workflows"][0]["body"]
        observed = []
        for region in regions:
            repeated, = region["body"]
            operation, = repeated["body"]
            delivered, = region["onFailure"]
            observed.append((operation["params"]["resource"], repeated["maxAttempts"], repeated["delaySeconds"],
                             delivered["params"]["destination"], region["disposition"]))
        self.assertEqual([("north-8", 5, 6, "amber", "propagate"), ("south-3", 2, 9, "violet", "recover")], observed)
        self.assertEqual([self.clauses["c2"], self.clauses["c4"]],
                         [call.args[0][-1]["content"] for call in model.call_args_list[1:5:2]])

    def test_overlapping_evidence_other_controls_or_unrequested_handler_decline_the_form(self):
        from copy import deepcopy
        mutations = [[{"differentProcedure": True}], [self.regions, {"handler": None}]]
        for index, arm, key, value in ((0, "ordinary", "clause", "unresolved"), (1, "ordinary", "clause", "c1"),
                                       (0, "onFailure", "operation", "MISSING"), (1, "ordinary", "policy", "retry_c1"),
                                       (0, "ordinary", "policy", "once")):
            changed = deepcopy(self.regions)
            changed["blocks"][index][arm][0][key] = value
            mutations.append([changed])
        for replies in mutations:
            with self.subTest(replies=replies):
                self.assertIsNone(self.compile({"SAMPLE"}, Mock(side_effect=replies)))

    def test_out_of_source_resource_does_not_bind(self):
        model = Mock(side_effect=[self.regions, {"resource": "south-3"}])
        with self.assertRaises(ValueError):
            self.compile({"SAMPLE", "DELIVER"}, model)
