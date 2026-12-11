"""Finite region binding must preserve controls, source occurrences and required work."""
import unittest
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import catalog_draft
from retry_procedure import retry_procedure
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
        self.regions = {
            "retry_c1": {"work": "SAMPLE", "workClause": "c1", "onExhaustion": "DELIVER", "exhaustionClause": "c2",
                         "afterHandling": "propagate"},
            "retry_c3": {"work": "SAMPLE", "workClause": "c3", "onExhaustion": "DELIVER", "exhaustionClause": "c4",
                         "afterHandling": "recover"}}

    def test_handler_missing_from_first_inventory_requires_its_own_source_evidence(self):
        model = Mock(side_effect=[self.regions, {"handler": self.clauses["c2"]}, {"action": "DELIVER"},
                                  {"handler": self.clauses["c4"]}, {"action": "DELIVER"},
                                  {"resource": "north-8"}, {"destination": "amber", "content": None},
                                  {"resource": "south-3"}, {"destination": "violet", "content": None}])
        proposal, selected = retry_procedure(self.draft, {"SAMPLE"}, self.clauses, model)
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
        for replies in ([{"differentProcedure": True}], [self.regions, {"handler": None}],
                        [{**self.regions, "retry_c1": {**self.regions["retry_c1"], "workClause": "unresolved"}}],
                        [{**self.regions, "retry_c3": {**self.regions["retry_c3"], "workClause": "c1"}}],
                        [{**self.regions, "retry_c1": {**self.regions["retry_c1"], "onExhaustion": "MISSING"}}]):
            with self.subTest(replies=replies):
                self.assertIsNone(retry_procedure(self.draft, {"SAMPLE"}, self.clauses, Mock(side_effect=replies)))

    def test_out_of_source_resource_does_not_bind(self):
        model = Mock(side_effect=[self.regions, {"resource": "south-3"}])
        with self.assertRaises(ValueError):
            retry_procedure(self.draft, {"SAMPLE", "DELIVER"}, self.clauses, model)
