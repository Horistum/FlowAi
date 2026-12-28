# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""One independently authored procedure applies the same service contract to every source record."""
import unittest
from unittest.mock import Mock

from test_authoring_source_http import dialogue
from catalog_author import RequestedOperations, catalog_draft
from record_arguments import portable_arguments
from source_sequence import source_sequence
from record_arguments import field_expression, retain_common_sources
from staged_profile import ClauseSelection, StagedDialogue


class RecordProcedureTests(unittest.TestCase):
    def setUp(self):
        self.configure_procedure()

    def configure_procedure(self, extra=""):
        text = ("Inspect reef-9 with sensor 43 and reef-3 with sensor 77 independently. "
                "Visit https://survey.example.test using HEAD /samples/{station}/{sensor} and POST /samples/{station}/commit. "
                "For success and failure send the station and outcome to field-office." + extra)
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
        self.layout = {"ordinary": ["route1", "route2", "DELIVER"], "onFailure": ["DELIVER"]}
        self.outcome = [{"handler1": {"effect": "continue", "clause": "c1"}}, {"effect": "independent items", "quote": "independently"}]
        self.message_sources = {"destination": "c3", "heading": "c3"}
        self.rows = [{"station": "reef-9", "sensor": "43"}, {"station": "reef-3", "sensor": "77"}]

    def compile(self, ask):
        result = source_sequence(self.draft, self.selection, self.chosen, ClauseSelection(self.draft.dialogue).clauses,
                                 False, ask, protected=True)
        return result[0] if result else None

    def test_expanded_runs_preserve_each_tuple_and_use_the_correct_outcome(self):
        def message(state):
            sources = [self.message_sources] if state == 'success' else [
                {'destination': 'absent', 'heading': 'absent'}, {'shared': True}, {'shared': True}]
            return [*sources, {'kind': 'constant'}, {'value': 'field-office'},
                    {'kind': 'composition'}, {'columns': 1, 'literals': 1}, {'column': 'station', 'literal': state}, {'part1': 1, 'part2': 2}]
        model = Mock(side_effect=[self.layout, *self.outcome, {"rows": self.rows}, {"table": "exact"}, *message("success"), *message("failure")])
        proposal = self.compile(model)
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
        # Swapping just the portable notifications leaves all route tuples intact.
        first, second = records
        first["onFailure"], second["onFailure"] = second["onFailure"], first["onFailure"]
        with self.assertRaisesRegex(ValueError, "own record"):
            self.selection.check(proposal["normalizedIntent"], self.chosen)

    def test_confused_record_fields_repair_only_the_table_from_grounded_source_values(self):
        bad = [{"station": row["station"], "sensor": row["station"]} for row in self.rows]
        clauses = ClauseSelection(self.draft.dialogue).clauses
        facts = {key: [] for key in clauses}
        facts["c1"] = [value for row in self.rows for value in row.values()]
        notice = {'value': 'field-office'}
        sources = {"destination": "c3", "heading": "absent"}
        relation = {'source': '43', 'destination': '77', 'stated': False}
        columns = {key: [row[key] for row in self.rows] for key in self.rows[0]}
        ask = Mock(side_effect=[self.layout, *self.outcome, {"rows": bad}, facts, relation, columns, {"table": "exact"}, sources, {'kind': 'constant'}, notice, sources, {'kind': 'constant'}, notice])
        proposal = self.compile(ask)
        self.selection.check(proposal["normalizedIntent"], self.chosen)
        self.assertEqual(2, len(proposal["normalizedIntent"]["workflows"][0]["body"]))
        self.assertEqual("recover", proposal["normalizedIntent"]["workflows"][0]["body"][0]["disposition"])
        self.assertEqual(14, ask.call_count)
        self.assertEqual(1, sum(call.args[-1] == "recovery evidence review" for call in ask.call_args_list))

        from source_http import UnresolvedRecordIdentity
        unchanged = Mock(side_effect=[self.layout, *self.outcome, {"rows": bad}, facts, relation,
                                      {key: [row[key] for row in bad] for key in bad[0]}])
        with self.assertRaises(UnresolvedRecordIdentity):
            self.compile(unchanged)
        self.assertEqual(7, unchanged.call_count)

    def test_a_common_outcome_for_alternative_events_survives_expansion(self):
        self.configure_procedure(" Track calibration, drift and sampling."
                                 " Upon calibration error, drift or sampling failure log and resume.")
        notice = [dict(destination="c3", heading="absent"), {"kind": "constant"}, {"value": "field-office"}]
        model = Mock(side_effect=[self.layout, {"handler1": {"effect": "continue", "clause": "c5"}},
                                  {"effect": "continue", "quote": "resume"}, {"rows": self.rows},
                                  {"table": "exact"}, *notice, *notice])
        proposal = self.compile(model)
        self.selection.check(proposal["normalizedIntent"], self.chosen)
        records = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["recover", "recover"], [r["disposition"] for r in records])
        self.assertEqual([row["station"] for row in self.rows],
                         [r["body"][0]["params"]["path"].split("/")[2] for r in records])
        self.assertEqual(1, sum(c.args[-1] == "recovery evidence review" for c in model.call_args_list))

    def test_a_relative_reference_preserves_the_original_record_group_and_both_paths(self):
        self.configure_procedure(" Report each station to the lab. Track calibration and sampling."
                                 " Upon sampling failure or calibration error log and proceed to the other station.")
        notice = [dict(destination="c3", heading="absent"), {"kind": "constant"}, {"value": "field-office"}]
        model = Mock(side_effect=[self.layout, {"handler1": {"effect": "continue", "clause": "c6"}},
                                  {"effect": "continue", "quote": "proceed"}, {"rows": self.rows},
                                  {"table": "exact"}, *notice, *notice])
        proposal = self.compile(model)
        self.selection.check(proposal["normalizedIntent"], self.chosen)
        records = proposal["normalizedIntent"]["workflows"][0]["body"]
        for record, row in zip(records, self.rows, strict=True):
            self.assertEqual("recover", record["disposition"])
            self.assertEqual("/samples/{station}/{sensor}".format(**row), record["body"][0]["params"]["path"])
            self.assertEqual(1, len(record["onFailure"]))
        records[0]["disposition"] = "propagate"
        with self.assertRaises(ValueError):
            self.selection.check(proposal["normalizedIntent"], self.chosen)

    def test_record_input_fields_are_explicit_and_literals_remain_source_bound(self):
        model = Mock(side_effect=[self.message_sources, {'kind': 'constant'}, {'value': 'field-office'},
                                  {'kind': 'record field'}, {'column': 'station'}])
        args = portable_arguments(self.draft, 'DELIVER', 'normal', ['station', 'sensor'], model)
        self.assertEqual({'destination': [{'quote': 'field-office'}], 'heading': [{'column': 'station'}]}, args)
        self.assertEqual({'destination', 'heading'}, model.call_args_list[0].args[1]['properties'].keys())
        for bad in ({'value': 'invented-office'}, {'value': 'reef-9'}, {'value': []},
                    {'value': 'field-office', 'unexpected': True}):
            with self.subTest(packet=bad), self.assertRaises(ValueError):
                portable_arguments(self.draft, 'DELIVER', 'normal', ['station', 'sensor'],
                                   Mock(side_effect=[self.message_sources, {'kind': 'constant'}, bad]))
        for anchors in ({'destination': 'absent', 'heading': 'absent'},
                        {'destination': 'c3'}, {'destination': 'unknown', 'heading': 'absent'}):
            with self.subTest(anchors=anchors), self.assertRaises(ValueError):
                portable_arguments(self.draft, 'DELIVER', 'normal', ['station'], Mock(return_value=anchors))

    def test_missing_required_source_input_is_rejected_before_any_value_is_generated(self):
        for anchors in ({'destination': 'absent', 'heading': 'c3'},
                        {'destination': 'unknown', 'heading': 'c3'},
                        {'destination': [], 'heading': 'c3'}):
            model = Mock(return_value=anchors)
            with self.subTest(anchors=anchors), self.assertRaises(ValueError):
                portable_arguments(self.draft, 'DELIVER', 'failure', ['station'], model)
            self.assertEqual(1, model.call_count)

    def test_optional_message_roles_are_checked_once_without_overriding_required_inputs(self):
        initial = dialogue('Handle reef-one and reef-two. The service https://survey.example.test accepts '
                           'GET /samples/{station}, send results to field-office.')
        packet = initial.inputs.copy()
        packet['capabilityCatalog'] = [*packet['capabilityCatalog'], {
            'capability': 'ANNOUNCE', 'category': 'communication', 'description': 'Deliver a notification',
            'requiredParams': ['to'], 'optionalParams': ['subject', 'body', 'channel', 'target'],
            'bindingOnlyParams': [], 'requiredDesignQuestions': [], 'loweringStrategy': 'standard'}]
        d = StagedDialogue({'input': packet, 'output_schema': {'oneOf': [{'properties': {'kind': {'const': 'clarify'}}}]}})
        draft = catalog_draft(d)
        self.assertTrue(draft.source_calls)
        cache = {}
        answers = [{'specified': False}] * 4
        values = [{'to': 'c2'}, {'kind': 'constant'}, {'value': 'field-office'}]
        model = Mock(side_effect=[*answers, *values, *values])
        for arm in ('normal', 'failure'):
            self.assertEqual({'to': [{'quote': 'field-office'}]},
                             portable_arguments(draft, 'ANNOUNCE', arm, ['station'], model, evidence_cache=cache))
        self.assertEqual({'ANNOUNCE': {'fields': {'to'}, 'clauses': {'to': 'c2'}}}, cache)
        self.assertEqual(10, model.call_count)
        self.assertIn('send results to field-office', model.call_args_list[0].args[0][-1]['content'])
        self.assertIn('/samples/{station}', model.call_args_list[0].args[0][-1]['content'])
        self.assertEqual({'to'}, model.call_args_list[4].args[1]['properties'].keys())
        invalid_cache = {}
        with self.assertRaises(ValueError):
            portable_arguments(draft, 'ANNOUNCE', 'normal', ['station'],
                               Mock(side_effect=[{'specified': False}, {'specified': 'false'}]), evidence_cache=invalid_cache)
        self.assertEqual({}, invalid_cache)

    def test_common_input_recovery_uses_source_scope_and_preserves_explicit_path_overrides(self):
        clauses = {'common': 'Send every outcome to observer.', 'specific': 'On failure use incident-room.'}
        anchors = {'destination': 'absent', 'heading': 'specific'}
        previous = {'destination': 'common', 'heading': 'common'}
        for shared in (False, True):
            ask = Mock(return_value={'shared': shared})
            self.assertEqual({'destination': 'common' if shared else 'absent', 'heading': 'specific'},
                             retain_common_sources(self.draft.dialogue, clauses, anchors, previous, ask))
            self.assertEqual(1, ask.call_count)
            self.assertIn(clauses['common'], ask.call_args.args[0][-1]['content'])
        self.assertEqual({'destination': 'absent', 'heading': 'specific'}, anchors)
        self.assertEqual({'destination': 'common', 'heading': 'common'}, previous)
        for reply in ({'shared': 'true'}, {'shared': None}, {'shared': True, 'extra': False}):
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                retain_common_sources(self.draft.dialogue, clauses, anchors, previous, Mock(return_value=reply))
        with self.assertRaises(ValueError):
            retain_common_sources(self.draft.dialogue, clauses, anchors, {'destination': 'missing'}, Mock())

    def test_record_expressions_preserve_source_order_and_reject_unknown_or_missing_parts(self):
        from operations_profile import GroundedArguments
        text = 'For failure use failure followed by the station name.'
        source = GroundedArguments({'request': {'userText': text, 'context': {}}, 'userAnswers': []})
        def bind(answers, arm='failure'):
            return field_expression(self.draft.dialogue, 'heading', text, ['station', 'sensor'], source,
                                    arm, Mock(side_effect=answers))
        shape = [{'kind': 'composition'}, {'columns': 1, 'literals': 1}]
        head = [*shape, {'column': 'station', 'literal': 'failure'}]
        self.assertEqual([{'quote': 'failure'}, {'column': 'station'}], bind([*head, {'part1': 2, 'part2': 1}]))
        for answers in ([{'kind': 'unresolved'}], [{'kind': 'record field'}, {'column': 'missing'}],
                        [*shape, {'column': 'missing', 'literal': 'failure'}],
                        [*shape, {'column': 'station', 'literal': 'invented'}],
                        [*shape, {'column': 'station', 'literal': ['failure']}],
                        [*shape, {'column': 'station'}],
                        [*head, {'part1': 1, 'part2': 1}], [*head, {'part1': True, 'part2': 2}],
                        [*head, {'part1': 1}]):
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                bind(answers)
        for counts in ({'columns': 0, 'literals': 0}, {'columns': 1, 'literals': 0},
                       {'columns': 8, 'literals': 1}, {'columns': True, 'literals': 1},
                       {'columns': -1, 'literals': 3}, {'columns': 1}, {'columns': 1, 'literals': '1'}):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                bind([{'kind': 'composition'}, counts])
        self.assertEqual([{'column': 'station'}, {'quote': 'failure'}, {'column': 'sensor'}],
                         bind([{'kind': 'composition'}, {'columns': 2, 'literals': 1},
                               {'column1': 'station', 'column2': 'sensor', 'literal': 'failure'},
                               {'part1': 1, 'part2': 3, 'part3': 2}]))
        with self.assertRaises(ValueError):
            bind([], arm='unknown')

    def test_record_text_keeps_original_phrases_and_exposes_the_actual_execution_path(self):
        from operations_profile import GroundedArguments
        text = 'Use the station name followed by "completed with warnings".'
        source = GroundedArguments({'request': {'userText': text, 'context': {}}, 'userAnswers': []})
        for arm, state in [('normal', 'succeeded'), ('failure', 'failed')]:
            model = Mock(side_effect=[{'kind': 'composition'}, {'columns': 1, 'literals': 1},
                                      {'column': 'station', 'literal': 'completed with warnings'},
                                      {'part1': 1, 'part2': 2}])
            result = field_expression(self.draft.dialogue, 'heading', text, ['station'], source, arm, model)
            self.assertEqual([{'column': 'station'}, {'quote': 'completed with warnings'}], result)
            self.assertIn(state, model.call_args_list[2].args[0][-1]['content'])
            self.assertIn('completed with warnings', model.call_args_list[2].args[1]['properties']['literal']['enum'])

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
        from record_inputs import source_rows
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

    def test_a_valid_literal_from_the_wrong_endpoint_is_corrected_before_table_review(self):
        from record_inputs import source_rows
        relation = {"source": "cedar-18", "destination": "elm-48", "stated": True}
        for order in (["path-9", "path-2"], ["path-2", "path-9"]):
            for role in ("source", "destination"):
                d = dialogue(f"Process {order[0]} and {order[1]} independently. Both move cedar-18 into elm-48. "
                             f"Inspect the {role} pool. The service https://survey.example.test accepts "
                             "GET /trails/{trail}/pools/{pool}.")
                draft, selection = catalog_draft(d), RequestedOperations(d)
                selection.route_coverage.read({"route1": "for each record"})
                wrong = "destination" if role == "source" else "source"
                rows = [{"trail": name, "pool": relation[wrong]} for name in order]
                expected = [{"trail": name, "pool": relation[role]} for name in order]
                replies = [{"rows": rows}, {"c2": [relation[role]]}, relation,
                           {"records": ["record1", "record2"]}, {"role": role}]
                for verdict in ("exact", "wrong or missing data"):
                    shared = {}
                    ask = Mock(side_effect=[*replies, {"table": verdict}])
                    result = source_rows(draft, selection.routes, shared, ask)
                    self.assertNotIn('"pool":', ask.call_args_list[3].args[0][-1]["content"])
                    if verdict == "exact":
                        self.assertEqual(expected, result[1])
                        self.assertEqual({"pool": relation[role]}, shared)
                    else:
                        self.assertIsNone(result)
                        self.assertEqual({}, shared)

    def test_record_order_uses_the_common_outline_and_does_not_invent_steps(self):
        for invalid in ("unresolved", "unavailable", {"operation": "route1"}):
            packet = dict(self.layout, ordinary=[invalid, *self.layout["ordinary"][1:]])
            model = Mock(return_value=packet)
            self.assertIsNone(self.compile(model))
            self.assertEqual("source sequence", model.call_args.args[-1])
            self.assertEqual(1, model.call_count)

    def test_terminal_scope_requires_evidence_and_never_duplicates_a_route(self):
        from source_outline import Block, Step
        from source_sequence import review_terminal_action
        d = self.draft.dialogue
        clauses = ClauseSelection(d).clauses
        work, end = Step("route1", None), Step("DELIVER", None)
        block = Block((work,), (end,), "recover")
        def verify(when, source="c3", original=block):
            ask = Mock(return_value={"when": when, "clause": source})
            return review_terminal_action(d, original, {"DELIVER": "Report status"}, clauses, ask)
        both = verify("after either outcome")
        self.assertEqual((work, Step("DELIVER", "c3")), both.ordinary)
        self.assertEqual((end,), both.handlers)
        self.assertEqual("recover", both.disposition)
        self.assertEqual(both, verify("invalid", original=both))
        self.assertEqual(block, verify("failure only"))
        for when, source in (("after either outcome", "none"), ("after either outcome", "c7"),
                             ("success only", "c3"), ("invented", "c3")):
            with self.assertRaises(ValueError):
                verify(when, source)

    def test_missing_route_swapped_records_or_fabricated_cells_cannot_be_authorized(self):
        for replies in ([{**self.layout, "ordinary": self.layout["ordinary"][1:]}],
                        [self.layout, *self.outcome, {"rows": self.rows}, {"table": "wrong or missing data"}],
                        [self.layout, *self.outcome, {"rows": [self.rows[0], self.rows[0]]}],
                        [self.layout, *self.outcome, {"rows": [self.rows[0], {"station": "reef-7", "sensor": "77"}]}]):
            with self.subTest(replies=replies):
                self.assertIsNone(self.compile(Mock(side_effect=replies)))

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
        from record_inputs import source_rows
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

    def test_path_fields_can_share_spelling_with_the_assignment_or_scope(self):
        for source, target in (("station", "id"), ("station", "record"), ("record", "station"),
                               ("use", "each"), ("as", "for"), ("name", "value")):
            with self.subTest(source=source, target=target):
                d = dialogue(f"At https://survey.example.test use GET /samples/{{{source}}}/{{{target}}}. "
                             f"Inspect reef-3 and reef-9. Use {source} as {target} for each record.")
                draft, selection = catalog_draft(d), RequestedOperations(d)
                chosen = selection.read({"operations": ["route1"]})
                selection.route_coverage.read({"route1": "for each record"})
                program = 'for val in ["reef-3", "reef-9"]:\n    route1(val, val)'
                selection.check(draft.read(program)["normalizedIntent"], chosen)
                changed = draft.read(program.replace('val, val', 'val, "reef-9"'))["normalizedIntent"]
                with self.assertRaisesRegex(ValueError, "requires equal values"):
                    selection.check(changed, chosen)

    def test_scope_and_relation_words_cannot_supply_a_missing_field(self):
        from source_http import explicit_field_equivalence
        for statement in ("Use station as other for each record.", "Use station as station for each record.",
                          "Use station as for each record.", "Use as record for each record.",
                          "Use station as record for each record unless blocked.",
                          "Use station as record for both records.", "Do not use station as record for each record.",
                          "Use station as record and as other for each record."):
            with self.subTest(statement=statement):
                self.assertFalse(explicit_field_equivalence(statement, "station", "record", record_count=3))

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
