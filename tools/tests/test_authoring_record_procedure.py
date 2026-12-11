"""One independently authored procedure applies the same service contract to every source record."""
import unittest
from unittest.mock import Mock

from test_authoring_source_http import dialogue
from catalog_author import RequestedOperations, catalog_draft
from record_procedure import record_procedure
from staged_profile import ClauseSelection, StagedDialogue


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

    def test_confused_record_fields_repair_only_the_table_from_grounded_source_values(self):
        bad = [{"station": row["station"], "sensor": row["station"]} for row in self.rows]
        clauses = ClauseSelection(self.draft.dialogue).clauses
        facts = {key: [] for key in clauses}
        facts["c1"] = [value for row in self.rows for value in row.values()]
        notice = {"arguments": [{"field": "destination", "parts": [{"quote": "field-office"}]}]}
        relation = {'source': '43', 'destination': '77', 'stated': False}
        columns = {key: [row[key] for row in self.rows] for key in self.rows[0]}
        ask = Mock(side_effect=[self.layout, {"rows": bad}, facts, relation, columns, {"table": "exact"}, notice, notice])
        proposal = record_procedure(self.draft, self.selection, self.chosen, ask)
        self.selection.check(proposal["normalizedIntent"], self.chosen)
        self.assertEqual(2, len(proposal["normalizedIntent"]["workflows"][0]["body"]))
        self.assertEqual("recover", proposal["normalizedIntent"]["workflows"][0]["body"][0]["disposition"])
        self.assertEqual(8, ask.call_count)

        from source_http import UnresolvedRecordIdentity
        unchanged = Mock(side_effect=[self.layout, {"rows": bad}, facts, relation,
                                      {key: [row[key] for row in bad] for key in bad[0]}])
        with self.assertRaises(UnresolvedRecordIdentity):
            record_procedure(self.draft, self.selection, self.chosen, unchanged)
        self.assertEqual(5, unchanged.call_count)

    def test_directional_review_uses_only_its_original_clause_and_cannot_create_values(self):
        from source_value_facts import review_relationships
        d = dialogue('Move pool-copper into pool-silver. Keep node-8 unchanged.')
        facts = {'c1': ['pool-copper', 'pool-silver'], 'c2': ['node-8']}
        response = {'source': 'pool-copper', 'destination': 'pool-silver', 'stated': True}
        ask = Mock(return_value=response)
        result = review_relationships(d, facts, {'node-8'}, ask)
        self.assertEqual('Move pool-copper into pool-silver.', ask.call_args.args[0][-1]['content'])
        self.assertEqual({'c1': {'source': 'pool-copper', 'destination': 'pool-silver'}}, result)
        self.assertEqual(['pool-copper', 'pool-silver'], facts['c1'])
        for invalid in (dict(response, destination='node-8'), dict(response, source='invented'), dict(response, stated=1)):
            with self.assertRaises(ValueError):
                review_relationships(d, facts, {'node-8'}, Mock(return_value=invalid))

    def test_role_descriptions_never_authorize_fabricated_values_or_wrong_source_clauses(self):
        from source_value_facts import source_value_facts
        clauses = ClauseSelection(self.draft.dialogue).clauses
        facts = {key: [] for key in clauses}
        for clause, value in (("c1", "sensor-invented"), ("c2", "reef-9")):
            with self.subTest(clause=clause, value=value), self.assertRaisesRegex(ValueError, "supplied literal"):
                source_value_facts(self.draft.dialogue, Mock(return_value={**facts, clause: [value]}))

    def test_shared_operand_dereferences_the_selected_role_without_reselecting_its_literal(self):
        from source_value_facts import bind_relationship_fields
        from types import SimpleNamespace
        d = dialogue('Move pool-copper into pool-silver. Inspect the original pool for each reading. '
                     'The service https://survey.example.test accepts GET /readings/{reading}/pools/{pool}.')
        route = SimpleNamespace(method='GET', path='/readings/{reading}/pools/{pool}', slots=['reading', 'pool'])
        relationships = {'c1': {'source': 'pool-copper', 'destination': 'pool-silver'}}
        asks = Mock(side_effect=[{'records': ['record1', 'record2']}, {'role': 'source'}])
        self.assertEqual({'pool': 'pool-copper'}, bind_relationship_fields(d, {'route': route}, ['pool'], relationships, asks, records=[{'reading': 'one'}, {'reading': 'two'}]))
        self.assertNotIn('The service', asks.call_args_list[1].args[0][-1]['content'])
        invalid = Mock(side_effect=[{'records': ['record1', 'record2']}, {'role': 'invented'}])
        with self.assertRaises(ValueError):
            bind_relationship_fields(d, {'route': route}, ['pool'], relationships, invalid, records=[{'reading': 'one'}, {'reading': 'two'}])
        self.assertEqual({}, bind_relationship_fields(d, {'route': route}, ['pool'], relationships,
                                                       Mock(return_value={'records': ['record1']}), records=[{'reading': 'one'}, {'reading': 'two'}]))

    def test_repaired_shared_role_is_fixed_during_table_generation_and_committed_only_after_review(self):
        from record_procedure import source_rows
        d = dialogue('Handle rack-one and rack-two independently. Both transfer queue-red into queue-blue. '
                     'Inspect the original queue after success. '
                     'The service https://survey.example.test accepts GET /racks/{rack}/queues/{queue}.')
        draft, selection = catalog_draft(d), RequestedOperations(d)
        selection.route_coverage.read({'route1': 'for each record'})
        route = selection.routes['route1']
        bad = {'rows': [{'rack': name, 'queue': name} for name in ('rack-one', 'rack-two')]}
        facts = {'c1': ['rack-one', 'rack-two'], 'c2': ['queue-red', 'queue-blue'], 'c3': [], 'c4': []}
        replies = [bad, facts, {'source': 'queue-red', 'destination': 'queue-blue', 'stated': True}, {'records': ['record1', 'record2']},
                   {'role': 'source'},
                   {'rack': ['rack-one', 'rack-two']}]
        for verdict in ('exact', 'wrong or missing data'):
            shared = {}
            ask = Mock(side_effect=[*replies, {'table': verdict}])
            result = source_rows(draft, selection.routes, shared, ask, identity_check=lambda rows:
                                 selection.route_coverage.check_distinct_fields(route, rows, d))
            self.assertEqual({'rack'}, ask.call_args_list[-2].args[1]['properties'].keys())
            if verdict == 'exact':
                self.assertEqual({'queue': 'queue-red'}, shared)
                self.assertEqual([{'rack': name, 'queue': 'queue-red'} for name in ('rack-one', 'rack-two')], result[1])
            else:
                self.assertIsNone(result)
                self.assertEqual({}, shared)

    def test_missing_route_swapped_records_or_fabricated_cells_cannot_be_authorized(self):
        for replies in ([{**self.layout, "ordinary": ["route2", "DELIVER"]}],
                        [self.layout, {"rows": self.rows}, {"table": "wrong or missing data"}],
                        [self.layout, {"rows": [self.rows[0], self.rows[0]]}],
                        [self.layout, {"rows": [self.rows[0], {"station": "reef-7", "sensor": "77"}]}]):
            with self.subTest(replies=replies):
                self.assertIsNone(record_procedure(self.draft, self.selection, self.chosen, Mock(side_effect=replies)))

    def test_an_explicit_common_path_input_survives_table_expansion_and_sketch_fallback(self):
        text = ("Inspect tile-one and tile-two. Use probe-3 for both. "
                "The service https://survey.example.test accepts HEAD /tiles/{tile}/{probe}.")
        d = dialogue(text)
        draft = catalog_draft(d)
        selection = RequestedOperations(d)
        selected = selection.read({"operations": ["route1"]})
        coverage = selection.route_coverage
        coverage.read({"route1": "for each record"})
        clauses = ClauseSelection(d).clauses
        coverage.bind_shared_values(d, clauses, Mock(return_value={"probe": {"clause": "c2", "value": "probe-3"},
                                                                  "tile": None}))
        from record_procedure import source_rows
        table = source_rows(draft, coverage.routes, coverage.shared_values, Mock(side_effect=[
            {"rows": [{"tile": "tile-one"}, {"tile": "tile-two"}]}, {"table": "exact"}]))
        self.assertEqual([{"tile": "tile-one", "probe": "probe-3"}, {"tile": "tile-two", "probe": "probe-3"}], table[1])
        def plan(second_probe):
            return draft.read(f'route1("tile-one", "probe-3")\nroute1("tile-two", "{second_probe}")')["normalizedIntent"]
        selection.check(plan("probe-3"), selected)
        with self.assertRaisesRegex(ValueError, "shared source value"):
            selection.check(plan("tile-two"), selected)
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            coverage.bind_shared_values(d, clauses, Mock(return_value={"probe": {"clause": "c1", "value": "probe-3"},
                                                                      "tile": None}))

    def test_a_service_template_cannot_justify_copying_one_record_key_into_another(self):
        d = self.draft.dialogue
        plan = self.draft.read('route1("reef-9", "reef-9")\nroute1("reef-3", "reef-3")')["normalizedIntent"]
        selection = RequestedOperations(d)
        chosen = selection.read({"operations": ["route1"]})
        selection.route_coverage.read({"route1": "for each record", "route2": "available only"})
        with self.assertRaisesRegex(ValueError, "same varying identifier"):
            selection.check(plan, chosen)

    def test_a_followup_can_supply_a_new_shared_field_only_from_the_answer_that_contains_it(self):
        d = self.draft.dialogue
        d.inputs["userAnswers"] = [{"question": "Which sensor applies to both stations?", "answer": "Use sensor-52."}]
        d.arguments = type(d.arguments)(d.inputs)
        coverage = self.selection.route_coverage
        claims = {"station": None, "sensor": {"clause": "answer1", "value": "sensor-52"}}
        coverage.bind_shared_values(d, ClauseSelection(d).clauses, Mock(return_value=claims))
        self.assertEqual({"sensor": "sensor-52"}, coverage.shared_values)
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            coverage.bind_shared_values(d, ClauseSelection(d).clauses,
                                        Mock(return_value={**claims, "sensor": {"clause": "c1", "value": "sensor-52"}}))

    def test_a_source_statement_can_explicitly_share_two_varying_path_fields(self):
        text = ("Visit reef-9 and reef-3 independently. Use the station name as the sensor for each. "
                "Visit https://survey.example.test using HEAD /samples/{station}/{sensor}.")
        d = dialogue(text)
        draft, selection = catalog_draft(d), RequestedOperations(d)
        chosen = selection.read({"operations": ["route1"]})
        selection.route_coverage.read({"route1": "for each record"})
        nodes = draft.read('route1("reef-9", "reef-9")\nroute1("reef-3", "reef-3")')["normalizedIntent"]
        selection.check(nodes, chosen)
        changed = draft.read('route1("reef-9", "reef-3")\nroute1("reef-3", "reef-3")')["normalizedIntent"]
        with self.assertRaisesRegex(ValueError, "requires equal values"):
            selection.check(changed, chosen)

    def test_structured_source_records_can_independently_authorize_equal_placeholders(self):
        text = ("Inspect reef-9 and reef-3. Visit https://survey.example.test using HEAD /samples/{station}/{sensor}.")
        d = dialogue(text)
        d.inputs["request"]["context"] = {"samples": [{"station": s, "sensor": s} for s in ("reef-9", "reef-3")]}
        d.arguments = type(d.arguments)(d.inputs)
        draft, selection = catalog_draft(d), RequestedOperations(d)
        chosen = selection.read({"operations": ["route1"]})
        selection.route_coverage.read({"route1": "for each record"})
        intent = draft.read('route1("reef-9", "reef-9")\nroute1("reef-3", "reef-3")')["normalizedIntent"]
        selection.check(intent, chosen)

    def test_repeated_calls_need_path_evidence_even_when_classified_as_one_request(self):
        text = ("Inspect reef-9 and reef-3 with sensor 77. Keep the other stations and sensors alone. "
                "Visit https://survey.example.test using HEAD /samples/{station}/{sensor}.")
        d = dialogue(text)
        draft, selection = catalog_draft(d), RequestedOperations(d)
        chosen = selection.read({"operations": ["route1"]})
        selection.route_coverage.read({"route1": "requested"})
        for second in ("reef-3", "77"):
            intent = draft.read(f'route1("reef-9", "reef-9")\nroute1("reef-3", "{second}")')["normalizedIntent"]
            with self.assertRaisesRegex(ValueError, "same varying identifier"):
                selection.check(intent, chosen)

    def test_alias_declarations_require_complete_field_names_and_unconditional_scope(self):
        from source_http import explicit_field_equivalence
        for statement in ("sensor = station", "Use the station name as the sensor for each."):
            self.assertTrue(explicit_field_equivalence(statement, "station", "sensor"))
        for statement in ("Use the station as the sensor except for the first record.",
                          "Do not use the station as the sensor for each.", "stationary = sensor",
                          "Keep the sensor and continue with the other station."):
            self.assertFalse(explicit_field_equivalence(statement, "station", "sensor"))
