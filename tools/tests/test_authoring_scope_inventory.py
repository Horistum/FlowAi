import copy
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host import infrastructure as scope


class ScopeInventoryTests(unittest.TestCase):
    def setUp(self):
        self.source = {"cluster": "Office", "implementation": "messenger", "operation": "notify",
                       "managedResource": "channel Red", "clusterRole": "reuse", "clusterState": "existing",
                       "orchestrationTarget": "dispatch"}
        self.action = {"uses": "messenger.deliver", "capabilities": ["NOTIFY"], "requiredSystemConfig": {"notify": []},
                       "inputs": {"channel": "text", "receipt": "boolean", "options": "map"},
                       "requiredInputs": ["channel", "receipt", "options"], "sensitiveInputs": [],
                       "literalKinds": {"text": ["text"], "boolean": ["boolean"], "map": ["map"]}}
        self.inventory = {"moduleBindings": [self.action], "scopeTargets": ["dispatch"],
                          "capabilityCatalog": [{"capability": "NOTIFY"}]}

    def review(self, *answers):
        packets = [{"id": name, "answer": value} for name, value in answers]
        return scope.assess(self.source, self.inventory, packets)

    def test_literal_questions_use_active_contract_and_reject_cross_type_mutations(self):
        self.assertEqual(self.review()["questions"][0]["id"], "scope-input-options")
        options = ("scope-input-options", '{"copies":2,"tags":["night"]}')
        with self.assertRaises(scope.InvalidScopeAnswer):
            self.review(options, ("scope-input-receipt", "0"))
        with self.assertRaises(scope.InvalidScopeAnswer):
            self.review(("scope-input-options", '{"nested":["secret:other"]}'))
        result = self.review(options, ("scope-input-receipt", "false"))
        self.assertEqual(result["status"], scope.READY)
        task = {"kind": "task", "module": "messenger", "action": "deliver", "semanticCapability": "NOTIFY",
                "inputs": {"options": options[1], "receipt": "false", "channel": '"Red"'}}
        plans = {"workflows": [{"canonicalPlan": {"nodes": [task]}}]}
        self.assertIsNone(scope.candidate_mismatch(result["scope"], plans))
        task["body"] = [{"kind": "task"}]
        self.assertIsNotNone(scope.candidate_mismatch(result["scope"], plans))
        task["body"] = []
        task["inputs"]["receipt"] = "0"
        self.assertIsNotNone(scope.candidate_mismatch(result["scope"], plans))

    def test_multiple_actions_and_required_system_configuration_are_real_decisions(self):
        other = copy.deepcopy(self.action)
        other.update(uses="messenger.post", requiredSystemConfig={"notify": ["endpoint"]})
        self.inventory["moduleBindings"].append(other)
        self.assertEqual(self.review()["questions"][0]["id"], "scope-binding")
        self.assertEqual(self.review(("scope-binding", "messenger.post"))["status"], scope.BLOCKED)
        self.action["sensitiveInputs"] = ["options"]
        self.assertEqual(self.review(("scope-binding", "messenger.deliver"))["status"], scope.BLOCKED)

    def test_a_target_must_still_exist_when_a_scope_is_replayed(self):
        self.inventory["scopeTargets"].clear()
        with self.assertRaisesRegex(scope.HostError, "no longer installed"):
            self.review()
