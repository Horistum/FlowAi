# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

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
             "onFailure": [{"operation": "DELIVER", "clause": failure}]}
            for work, failure in (("c1", "c2"), ("c3", "c4"))]}

    def compile(self, selected, ask):
        # Mark the narrow policy question unresolved to exercise the general multi-step decoder.
        def full(messages, schema, limit, phase):
            if phase == "policy anchors":
                return {name: {"work": "SAMPLE", "workClause": "unresolved", "onExhaustion": "DELIVER",
                               "exhaustionClause": "unresolved"}
                        for name in self.draft.source_retries}
            return ask(messages, schema, limit, phase)
        return source_sequence(self.draft, RequestedOperations(self.draft.dialogue), selected, self.clauses,
                               False, full, protected=True, policies=self.draft.source_retries)

    def test_handler_missing_from_first_inventory_requires_its_own_source_evidence(self):
        model = Mock(side_effect=[self.regions, {"handler": self.clauses["c2"]}, {"action": "DELIVER"},
                                  {"handler": self.clauses["c4"]}, {"action": "DELIVER"}, {"handler1": {"effect": "unspecified", "clause": "none"}},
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
        model = Mock(side_effect=[self.regions, {"handler1": {"effect": "unspecified", "clause": "none"}}, {"resource": "south-3"}])
        with self.assertRaises(ValueError):
            self.compile({"SAMPLE", "DELIVER"}, model)

    def test_partial_retry_and_exhaustion_share_one_graph_and_survive_repair(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample north-8. Try at most 5 times, 6 seconds apart. After exhaustion deliver to amber.")
        draft = catalog_draft(StagedDialogue(data))
        clauses = ClauseSelection(draft.dialogue).clauses
        selection = RequestedOperations(draft.dialogue)
        selected = selection.read({"operations": ["SAMPLE", "DELIVER"]})
        anchors = {"retry_c2": {"work": "SAMPLE", "workClause": "c1", "onExhaustion": "DELIVER",
                                "exhaustionClause": "c3"}}
        model = Mock(side_effect=[anchors, {"handler1": {"effect": "unspecified", "clause": "none"}}, {"resource": "north-8"}, {"destination": "amber", "content": None}])
        proposal, observed = source_sequence(draft, selection, selected, clauses, False, model,
                                             protected=True, policies=draft.source_retries)
        schema = model.call_args_list[0].args[1]["properties"]["retry_c2"]["properties"]
        self.assertNotIn("c2", schema["workClause"]["enum"])
        selection.check(proposal["normalizedIntent"], observed)
        valid = ('try:\n    with retry(attempts=5, delay=6):\n        SAMPLE("north-8")\n'
                 'except Failure:\n    DELIVER("amber")\n    raise')
        selection.check(draft.read(valid)["normalizedIntent"], selected)
        for mutation in ('SAMPLE("north-8")\n' + valid, valid.replace("delay=6", "delay=3"),
                         valid.removesuffix("\n    raise"), valid.replace("        SAMPLE", '        SAMPLE("north-8")\n        SAMPLE')):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                selection.check(draft.read(mutation)["normalizedIntent"], selected)

    def test_one_policy_can_repeat_multiple_operations_but_not_the_following_action(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample first-2. Sample second-3. Try at most 3 times, 9 seconds apart. Deliver to blue-2.")
        draft = catalog_draft(StagedDialogue(data))
        selection = RequestedOperations(draft.dialogue)
        selected = selection.read({"operations": ["SAMPLE", "DELIVER"]})
        outline = {"ordinary": [{"operation": operation, "clause": clause, "policy": policy}
                                for operation, clause, policy in (("SAMPLE", "c1", "retry_c3"),
                                                                ("SAMPLE", "c2", "retry_c3"),
                                                                ("DELIVER", "c4", "once"))]}
        model = Mock(side_effect=[outline, {"resource": "first-2"}, {"resource": "second-3"},
                                  {"destination": "blue-2", "content": None}])
        proposal, observed = source_sequence(draft, selection, selected, ClauseSelection(draft.dialogue).clauses,
                                             False, model, protected=False, policies=draft.source_retries)
        selection.check(proposal["normalizedIntent"], observed)
        retry, after = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["first-2", "second-3"], [node["params"]["resource"] for node in retry["body"]])
        self.assertEqual({"destination": "blue-2"}, after["params"])
        self.assertEqual((3, 9), (retry["maxAttempts"], retry["delaySeconds"]))
