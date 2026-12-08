"""One independently authored procedure applies the same service contract to every source record."""
import unittest
from unittest.mock import Mock

from test_authoring_source_http import dialogue
from catalog_author import RequestedOperations, catalog_draft
from record_procedure import record_procedure
from staged_profile import StagedDialogue


class RecordProcedureTests(unittest.TestCase):
    def setUp(self):
        text = ("Inspect reef-9 with sensor 43 and reef-3 with sensor 77 independently. "
                "Visit https://survey.example.test using HEAD /samples/{station}/{sensor} and POST /samples/{station}/commit. "
                "For success and failure send the station and outcome to field-office.")
        initial = dialogue(text)
        inputs = initial.inputs.copy()
        inputs["capabilityCatalog"] = [*inputs["capabilityCatalog"], {"capability": "DELIVER", "description": "Deliver a report",
            "requiredParams": ["destination"], "optionalParams": ["heading"], "bindingOnlyParams": [],
            "requiredDesignQuestions": [], "loweringStrategy": "standard"}]
        session = StagedDialogue({"input": inputs, "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]}})
        self.draft = catalog_draft(session)
        self.selection = RequestedOperations(session)
        self.chosen = self.selection.read({"operations": ["route1", "route2", "DELIVER"]})
        self.selection.route_coverage.read({"route1": "for each record", "route2": "for each record"})
        self.layout = {"ordinary": ["route1", "route2", "DELIVER"], "onFailure": ["DELIVER"], "disposition": "recover"}
        self.rows = [{"station": "reef-9", "sensor": "43"}, {"station": "reef-3", "sensor": "77"}]

    def test_expanded_runs_preserve_each_tuple_and_use_the_correct_outcome(self):
        def message(state):
            return {"arguments": [{"field": "destination", "parts": [{"quote": "field-office"}]},
                                  {"field": "heading", "parts": [{"column": "station"}, {"quote": state}]}]}
        model = Mock(side_effect=[self.layout, {"rows": self.rows}, {"table": "exact"}, message("success"), message("failure")])
        proposal = record_procedure(self.draft, self.selection, self.chosen, model)
        self.selection.check(proposal["normalizedIntent"], self.chosen)
        records = proposal["normalizedIntent"]["workflows"][0]["body"]
        for region, row in zip(records, self.rows, strict=True):
            read, commit, delivered = region["body"]
            failed, = region["onFailure"]
            self.assertEqual("recover", region["disposition"])
            self.assertEqual("/samples/{station}/{sensor}".format(**row), read["params"]["path"])
            self.assertEqual("/samples/{station}/commit".format(**row), commit["params"]["path"])
            self.assertEqual([read["id"]], commit["requires"])
            self.assertEqual(row["station"] + " success", delivered["params"]["heading"])
            self.assertEqual(row["station"] + " failure", failed["params"]["heading"])

    def test_missing_route_swapped_records_or_fabricated_cells_cannot_be_authorized(self):
        for replies in ([{**self.layout, "ordinary": ["route2", "DELIVER"]}],
                        [self.layout, {"rows": self.rows}, {"table": "wrong or missing data"}],
                        [self.layout, {"rows": [self.rows[0], self.rows[0]]}],
                        [self.layout, {"rows": [self.rows[0], {"station": "reef-7", "sensor": "77"}]}]):
            with self.subTest(replies=replies):
                self.assertIsNone(record_procedure(self.draft, self.selection, self.chosen, Mock(side_effect=replies)))
