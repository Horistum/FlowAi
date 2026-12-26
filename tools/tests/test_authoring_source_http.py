# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Source-declared service operations stay tied to their address, route, method, and public binding."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import RequestedOperations, catalog_draft
from staged_profile import StagedDialogue


def dialogue(text, *, ambiguous=False):
    binding = {"uses": "survey.invoke", "capabilities": ["INVOKE"], "inputs": {"method": "text", "path": "text"},
               "requiredInputs": ["method", "path"], "outputs": {"reading": "text"}, "requiredOutputs": [],
               "requiredSystemConfig": {"survey": []}, "publicSystemInputs": {"survey": {"endpoint": "text"}},
               "literalKinds": {"text": ["text"]}, "sensitiveInputs": [], "additionalParams": False,
               "continuity": {"requires": [], "provides": []}}
    capability = {"capability": "INVOKE", "requiredParams": ["path"], "optionalParams": ["method"],
                  "description": "Invoke the service", "loweringStrategy": "standard",
                  "bindingOnlyParams": [], "requiredDesignQuestions": []}
    return StagedDialogue({"input": {"request": {"userText": text, "context": {}, "mode": "DRAFT"}, "userAnswers": [],
        "previousResponse": None, "compilerFeedback": None, "capabilityCatalog": [capability],
        "moduleBindings": [binding, {**binding, "uses": "other.invoke"}] if ambiguous else [binding]},
        "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]}})


class SourceHttpTests(unittest.TestCase):
    text = ("The service https://survey.example.test accepts HEAD /samples/{station}?depth=3 and "
            "POST /samples/{station}/commit. Check reef-9 and reef-3.")

    def test_expanded_calls_preserve_method_query_host_and_record_identity(self):
        d = dialogue(self.text)
        draft = catalog_draft(d)
        source = 'for station in ["reef-9", "reef-3"]:\n    route2(station=station)\n    route1(station)'
        proposal = draft.read(source)["normalizedIntent"]
        rows = proposal["workflows"][0]["body"]
        self.assertEqual(["POST", "HEAD"] * 2, [row["params"]["method"] for row in rows])
        self.assertEqual(["/samples/reef-9/commit", "/samples/reef-9?depth=3",
                          "/samples/reef-3/commit", "/samples/reef-3?depth=3"], [row["params"]["path"] for row in rows])
        self.assertTrue(all(row["uses"] == "survey.invoke" for row in rows))
        self.assertEqual([{"endpoint": "https://survey.example.test"}] * 4, [s["config"] for s in proposal["systems"]])
        inventory = RequestedOperations(d)
        self.assertEqual({"INVOKE"}, inventory.read({"operations": ["route2", "route1"]}))
        inventory.check(proposal, {"INVOKE"})

    def test_ambiguous_endpoint_or_adapter_and_unbound_slots_are_never_guessed(self):
        self.assertFalse(catalog_draft(dialogue(self.text, ambiguous=True)).source_calls)
        self.assertFalse(catalog_draft(dialogue(self.text.replace("accepts", "or https://other.example.test accepts"))).source_calls)
        draft = catalog_draft(dialogue(self.text))
        for program in ('route1()', 'route1(other="reef-9")', 'route1(station="new-device")'):
            with self.subTest(program=program), self.assertRaises(ValueError):
                draft.read(program)

    def test_messages_and_assignments_cannot_declare_routes(self):
        for text in (
            'Report "The service https://reef.test accepts GET /items" now.',
            'At https://reef.test print 「GET /items/{id}」.',
            'At https://reef.test print "GET /items without a closing quote.',
            'Display "Previous address https://reef.test" alongside GET /items.',
            'Log url="https://reef.test" alongside GET /items.',
            'Log url = https://reef.test alongside GET /items.',
            'At https://reef.test record method=GET /items. Mention GET separately.',
            'At https://reef.test record method= GET /items.',
            'At https://reef.test record method = GET /items.',
            'At https://reef.test record params[method]= GET /items.',
            'At https://reef.test record example = (GET /items).',
            'At https://reef.test record example=( GET /items).',
        ):
            with self.subTest(text=text):
                source = dialogue(text)
                self.assertEqual({}, catalog_draft(source).source_calls)
                selection = RequestedOperations(source)
                self.assertEqual({"INVOKE"}, set(selection.labels))
                with self.assertRaises(ValueError):
                    selection.read({"operations": ["route1"]})

    def test_only_the_instruction_occurrence_of_a_repeated_method_supplies_a_route(self):
        text = ('At https://reef.test use GET /actual and log "GET /example". '
                'Print "The sample uses https://other.test with GET /sample".')
        source = dialogue(text)
        routes = RequestedOperations(source).routes
        self.assertEqual(routes, catalog_draft(source).source_calls)
        self.assertEqual(["route1"], list(routes))
        route = routes["route1"]
        self.assertEqual(("GET", "/actual", "https://reef.test"), (route.method, route.path, route.address))

    def test_only_standalone_addresses_participate_in_cross_clause_ownership(self):
        for address in ('https://reef.test', '(https://reef.test)', '"https://reef.test"', '«https://reef.test»'):
            text = (f'The service is at {address}. GET /items?depth=3. '
                    'Display "Example service https://other.test".')
            with self.subTest(address=address):
                draft = catalog_draft(dialogue(text))
                intent = draft.read('route1()')["normalizedIntent"]
                system, = intent["systems"]
                self.assertEqual({"endpoint": "https://reef.test"}, system["config"])
                self.assertEqual({"method": "GET", "path": "/items?depth=3", "system": system["name"]},
                                 intent["workflows"][0]["body"][0]["params"])

    def test_a_rejected_local_address_cannot_redirect_a_call_to_the_previous_origin(self):
        for value in ('url=https://other.test', 'url = https://other.test', 'url="https://other.test"',
                      '「the service is https://other.test」'):
            with self.subTest(value=value):
                source = dialogue(f"The endpoint is https://first.test. For {value} use GET /content.")
                self.assertEqual({}, catalog_draft(source).source_calls)
                self.assertEqual({}, RequestedOperations(source).routes)

    def test_explicit_method_can_use_one_quoted_path_operand(self):
        for value in ('"/items?depth=3"', '「/items?depth=3」', '`/items?depth=3`'):
            with self.subTest(value=value):
                source = dialogue(f'At https://reef.test use GET {value}.')
                route, = catalog_draft(source).source_calls.values()
                self.assertEqual(("GET", "/items?depth=3"), (route.method, route.path))
        source = dialogue('At https://reef.test use GET "/items and DELETE /old".')
        self.assertFalse(catalog_draft(source).source_calls)

    def test_equals_signs_in_uri_operands_do_not_hide_the_next_method(self):
        source = dialogue('At https://reef.test/token= GET /items?q= and HEAD /items.')
        first, second = catalog_draft(source).source_calls.values()
        self.assertEqual("https://reef.test/token=", first.address)
        self.assertEqual(("GET", "/items?q="), (first.method, first.path))
        self.assertEqual(("HEAD", "/items"), (second.method, second.path))

    def test_selected_routes_preserve_shared_record_keys_across_success_and_failure_regions(self):
        d = dialogue(self.text)
        draft = catalog_draft(d)
        selection = RequestedOperations(d)
        chosen = selection.read({"operations": ["INVOKE"]})
        coverage = selection.route_coverage
        coverage.read({"route1": "for each record", "route2": "for each record"})
        program = ('for station in ["reef-3", "reef-9"]:\n    try:\n        route1(station)\n'
                   '    except Failure:\n        route2(station)')
        selection.check(draft.read(program)["normalizedIntent"], chosen)
        with self.assertRaisesRegex(ValueError, "shared source record"):
            selection.check(draft.read(program.replace("route2(station)", 'route2("reef-9")'))["normalizedIntent"], chosen)
        with self.assertRaisesRegex(ValueError, "missing"):
            selection.check(draft.read('route1("reef-3")')["normalizedIntent"], chosen)
        coverage.read({"route1": "requested", "route2": "available only"})
        selection.check(draft.read('route1("reef-3")')["normalizedIntent"], chosen)
        with self.assertRaisesRegex(ValueError, "only advertised"):
            selection.check(draft.read(program)["normalizedIntent"], chosen)

    def test_mixed_segments_preserve_repeated_slots_and_reject_ambiguous_expansions(self):
        d = dialogue("At https://survey.example.test use GET /samples/v-{station}.csv?again={station}. Inspect reef-3 and reef-9.")
        route = next(iter(catalog_draft(d).source_calls.values()))
        self.assertEqual({"station": {"quote": "reef-3"}},
                         route.copied_path("/samples/v-reef-3.csv?again=reef-3", d.arguments)["bindings"])
        self.assertIsNone(route.copied_path("/samples/v-reef-3.csv?again=reef-9", d.arguments))
        d = dialogue("At https://survey.example.test use HEAD /samples/{place}{index}. Records contain a ab bc c.")
        route = next(iter(catalog_draft(d).source_calls.values()))
        self.assertIsNone(route.copied_path("/samples/abc", d.arguments))

    def test_numeric_record_identity_must_be_present_in_the_request(self):
        draft = catalog_draft(dialogue(self.text + " Include station 47."))
        body = draft.read('route1(47)')["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("/samples/47?depth=3", body[0]["params"]["path"])
        with self.assertRaises(ValueError):
            draft.read('route1(48)')

    def test_literal_route_requires_the_same_method_origin_query_and_copied_slot(self):
        draft = catalog_draft(dialogue(self.text))
        source = 'action("survey.invoke", method="HEAD", path="/samples/reef-3?depth=3", system=using(endpoint="https://survey.example.test"))'
        body = draft.read(source)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("/samples/reef-3?depth=3", body[0]["params"]["path"])
        for changed in (source.replace('method="HEAD"', 'method="POST"'), source.replace("reef-3", "reef-7"),
                        source.replace("depth=3", "depth=4"), source.replace("survey.example.test", "other.example.test")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                draft.read(changed)

    def test_advertising_a_service_route_does_not_schedule_it(self):
        draft = catalog_draft(dialogue(self.text))
        body = draft.read('route1(station="reef-3")')["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(1, len(body))
        self.assertEqual("HEAD", body[0]["params"]["method"])
