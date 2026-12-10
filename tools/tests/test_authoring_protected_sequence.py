"""Portable and installed steps share one source-scoped failure boundary."""
import unittest
from unittest.mock import Mock

import test_authoring_staged as examples
from catalog_author import RequestedOperations, catalog_draft
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def example():
    # The catalog has two system types exposing the same reader. Only the local one is requested.
    staged = examples.StagedProviderTests()
    staged.setUp()
    staged.payload["input"]["request"]["userText"] = (
        "Manually start by reading «catalog-east». Inspect the returned record. On failure notify “duty-team”.")
    d = StagedDialogue(staged.payload)
    clauses = ClauseSelection(d).clauses
    selection = RequestedOperations(d)
    selected = selection.read({"operations": ["catalog.read@catalog", "INSPECT", "NOTICE"]})
    outline = {"ordinary": [{"operation": "catalog.read@catalog", "clause": "c1"}, {"operation": "INSPECT", "clause": "c2"}],
               "onFailure": [{"operation": "NOTICE", "clause": "c3"}], "afterHandling": "propagate"}
    return catalog_draft(d), selection, selected, clauses, outline


class ProtectedSequenceTests(unittest.TestCase):
    def test_native_data_output_survives_the_scope_and_the_handler_cannot_read_it(self):
        draft, authority, selected, clauses, outline = example()
        model = Mock(side_effect=[outline, {"item": "catalog-east"}, {"source": {"from": "s1.record"}},
                                  {"recipient": "duty-team"}])
        proposal = source_sequence(draft, authority, selected, clauses, True, model, protected=True)
        intent = proposal["normalizedIntent"]
        authority.check(intent, selected)
        region, = intent["workflows"][0]["body"]
        reader, inspect = region["body"]
        self.assertEqual("catalog.read", reader["uses"])
        self.assertEqual("ref:" + reader["id"] + ".record", inspect["params"]["source"])
        self.assertEqual({"recipient": "duty-team"}, region["onFailure"][0]["params"])
        self.assertEqual("MANUAL", intent["triggers"][0]["type"])

    def test_source_literals_and_producer_scope_cannot_cross_the_failure_boundary(self):
        draft, authority, selected, clauses, outline = example()
        for value in ("catalog-east", {"from": "s1.record"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replies = [outline, {"item": "catalog-east"}, {"source": {"from": "s1.record"}},
                           {"recipient": value}]
                source_sequence(draft, authority, selected, clauses, False, Mock(side_effect=replies), protected=True)

    def test_dropping_the_required_binding_or_action_declines_the_candidate(self):
        draft, authority, selected, clauses, outline = example()
        for change in ({"ordinary": outline["ordinary"][1:]}, {"onFailure": []},
                       {"ordinary": [{**outline["ordinary"][0], "operation": "READ"}, outline["ordinary"][1]]}):
            self.assertIsNone(source_sequence(draft, authority, selected, clauses, False,
                                                 Mock(return_value={**outline, **change}), protected=True))
