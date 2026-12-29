# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise the source provider with public inventories, independently of host layout generation."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from operations_profile import SourceOperationDialogue
import staged_profile


def pair(left="name", right="name"):
    return dict(then=dict(step=1, output=left), otherwise=dict(step=2, output=right))


def condition(name, arm="then", node=1):
    return dict(kind="condition", node=node, condition=name, arm=arm)


def predicate(name):
    return dict(name=name, type="boolean", required=True)


def reference(node):
    return "ref:" + node["id"].replace("-", "_")


class JoinedProviderTests(unittest.TestCase):
    def setUp(self):
        self.branch = dict(id="control-1", kind="branch", when="ref:window",
                           then=[1], otherwise=[2], joins=[pair()])
        self.layout = dict(inputs=[predicate("window")], body=[self.branch, 3])
        sensor = dict(uses="sensor.read", capabilities=["VERIFY"], requiredSystemConfig={"sensor": []},
                      inputs={"key": "text"}, requiredInputs=["key"], outputs={"name": "text", "unit": "text"},
                      requiredOutputs=["name", "unit"], additionalParams=False, sensitiveInputs=[],
                      literalKinds={"text": ["text"]}, continuity={"requires": [], "provides": []})
        self.first = sensor
        self.second = dict(deepcopy(sensor), uses="sensor.inspect")
        self.consumer = dict(deepcopy(sensor), uses="sensor.check", inputs={"actual": "text", "label": "text"},
                             requiredInputs=["actual"], outputs={"status": "boolean"}, requiredOutputs=["status"])
        self.operations = [
            dict(requiredCapability="VERIFY", selectedBinding=sensor["uses"], parameters={"key": "primary"},
                 regionPath=[condition("window")]),
            dict(requiredCapability="VERIFY", selectedBinding=self.second["uses"], parameters={"key": "secondary"},
                 regionPath=[condition("window", "otherwise")]),
            dict(requiredCapability="VERIFY", selectedBinding=self.consumer["uses"], parameters={},
                 valueFrom={"actual": {"join": pair()}}, regionPath=[]),
        ]
        self.catalog = dict(capability="VERIFY", requiredParams=[], optionalParams=[],
                            bindingOnlyParams=[], description="Check a sensor.")
        self.capabilities = [self.catalog]

    def intent(self):
        scope = dict(operations=self.operations, controlLayout=self.layout)
        data = dict(moduleBindings=[self.first, self.second, self.consumer], capabilityCatalog=self.capabilities,
                    infrastructureScope=scope, userAnswers=[], compilerFeedback={}, previousResponse={},
                    request=dict(mode="DRAFT", userText="Check the active sensor.", context={}))
        dialogue = SourceOperationDialogue(dict(input=data, output_schema={"oneOf": [
            {"properties": {"kind": {"const": "clarify"}}}]}))
        selections = {f"step{i}": dict(uses=step["selectedBinding"], systemType="sensor")
                      for i, step in enumerate(self.operations, 1)}
        return dialogue.reply(selections)["normalizedIntent"]

    def body(self):
        return self.intent()["workflows"][0]["body"]

    def test_literal_cannot_silently_read_the_same_merge_again(self):
        self.operations[2]["parameters"]["label"] = "result/${merge_1}"
        with self.assertRaisesRegex(ValueError, "expression"):
            self.body()

    def test_reuse_sorted_pairs_and_keep_direct_edges(self):
        self.branch["joins"] = [pair("name", "unit"), pair("unit", "name")]
        self.operations[2]["valueFrom"] = dict(actual=dict(join=pair("unit", "name")),
                                                label=dict(join=pair("name", "unit")))
        later = deepcopy(self.operations[2])
        later["valueFrom"]["label"] = dict(step=3, output="status")
        self.consumer["inputs"]["label"] = "any"
        self.operations.append(later)
        self.layout["body"].append(4)
        branch, first, second, check, following = self.body()
        self.assertEqual([first["kind"], second["kind"]], ["merge", "merge"])
        for arm, fields in (("then", ("name", "unit")), ("otherwise", ("unit", "name"))):
            operation, *aliases = branch[arm]
            self.assertEqual([v["kind"] for v in aliases], ["value", "value"])
            self.assertEqual([v["value"] for v in aliases], [reference(operation) + "." + f for f in fields])
        for i, merge in enumerate((first, second), 1):
            self.assertEqual(merge["sources"], [reference(branch[arm][i]) for arm in ("then", "otherwise")])
        self.assertEqual(check["requires"], [])
        self.assertEqual(check["params"]["label"], reference(first))
        self.assertEqual(check["params"]["actual"], reference(second))
        self.assertEqual(following["params"]["actual"], reference(second))
        self.assertEqual(following["params"]["label"], reference(check) + ".status")
        self.assertEqual(following["requires"], [check["id"]])

    def test_guarded_direct_inputs_need_their_own_public_result_guarantee(self):
        self.branch.pop("joins")
        self.branch.update(then=[1, 2], otherwise=[])
        self.layout["body"] = [self.branch]
        self.operations = [self.operations[0], dict(self.operations[2], regionPath=[condition("window")],
                                                   valueFrom={"actual": {"step": 1, "output": "name"}})]
        producer, receiver = self.body()[0]["then"]
        self.assertEqual(reference(producer) + ".name", receiver["params"]["actual"])
        for mutation in ({"requiredOutputs": []}, {"sensitiveOutputs": ["name"]},
                         *({"outputs": {"name": kind}} for kind in ("secret", "unknown", "any", "number"))):
            with self.subTest(mutation=mutation), patch.dict(self.first, mutation), self.assertRaises(ValueError):
                self.body()
        # Optional consumption remains valid when the producer makes no guarantee.
        with patch.dict(self.first, requiredOutputs=[]), patch.dict(self.consumer, requiredInputs=[]):
            self.assertEqual(receiver["params"]["actual"], self.body()[0]["then"][1]["params"]["actual"])

    def test_uses_allocated_ids_even_when_predicates_shadow_all_name_families(self):
        names = ["step_1", "alias_1_then", "alias_1_otherwise", "merge_1", "system_s1", "region1"]
        for name in reversed(names):
            self.layout["inputs"].insert(0, predicate(name))
            self.layout["body"] = [dict(kind="branch", when="ref:" + name, then=self.layout["body"])]
            for step in self.operations:
                step["regionPath"].insert(0, condition(name))
        body = self.layout["body"]
        for i in range(len(names)):
            body[0]["id"] = f"control-{i + 1}"
            body = body[0]["then"]
        self.branch["id"] = f"control-{len(names) + 1}"
        intent = self.intent()
        body = intent["workflows"][0]["body"]
        symbols = [i["name"] for i in intent["inputs"]] + [s["name"] for s in intent["systems"]]
        for _ in names:
            symbols.append(body[0]["id"])
            body = body[0]["then"]
        branch, merge, check = body
        symbols.extend(node["id"] for node in body + branch["then"] + branch["otherwise"])
        self.assertEqual(len(symbols), len({s.replace("-", "_") for s in symbols}))
        for i, arm in enumerate(("then", "otherwise")):
            producer, alias = branch[arm]
            self.assertEqual(alias["value"], reference(producer) + ".name")
            self.assertEqual(merge["sources"][i], reference(alias))
        self.assertEqual(check["params"]["actual"], reference(merge))

    def test_join_remains_inside_retry_iteration(self):
        retry = dict(kind="retry", node=1, arm="body", max=3, delay="2s", backoff="fixed")
        for step in self.operations:
            step["regionPath"].insert(0, retry)
        self.branch["id"] = "control-2"
        control = dict(kind="retry", id="control-1", maxAttempts=3, delaySeconds=2, body=[self.branch, 3])
        self.layout["body"] = [control]
        branch, merge, check = self.body()[0]["body"]
        self.assertEqual(check["params"]["actual"], reference(merge))
        self.assertEqual(branch["kind"], "branch")
        control["body"].pop()
        self.layout["body"].append(3)
        self.operations[2]["regionPath"] = []
        with self.assertRaises(ValueError):
            self.body()

    def test_handler_cannot_read_join_owned_by_attempt_body(self):
        body = dict(kind="try", node=1, arm="body", propagate=True)
        handler = dict(body, arm="errorHandler")
        for step in self.operations:
            step["regionPath"].insert(0, body)
        self.operations.append(dict(self.operations[0], regionPath=[handler]))
        self.branch["id"] = "control-2"
        attempt = dict(kind="attempt", id="control-1", disposition="propagate", body=[self.branch, 3], onFailure=[4])
        self.layout["body"] = [attempt]
        _, merge, check = self.body()[0]["body"]
        self.assertEqual(check["params"]["actual"], reference(merge))
        with patch.dict(body, propagate=1), self.assertRaises(ValueError):
            self.body()
        attempt.update(body=[self.branch], onFailure=[3, 4])
        self.operations[2]["regionPath"] = [handler]
        with self.assertRaises(ValueError):
            self.body()

    def test_alias_reads_exact_earlier_operation_and_is_appended_last(self):
        self.operations.insert(1, dict(self.operations[0], parameters={"key": "other"}))
        projection = dict(pair(), otherwise=dict(step=3, output="name"))
        self.branch.update(then=[1, 2], otherwise=[3], joins=[projection])
        self.operations[3]["valueFrom"]["actual"] = {"join": projection}
        self.layout["body"] = [self.branch, 4]
        branch, merge, check = self.body()
        first, later, alias = branch["then"]
        self.assertEqual(later["requires"], [first["id"]])
        self.assertEqual(alias["value"], reference(first) + ".name")
        self.assertEqual(check["params"]["actual"], reference(merge))
        self.assertEqual(check["requires"], [])
        self.layout["body"] = [self.branch]
        self.branch["otherwise"].append(4)
        self.operations[3]["regionPath"] = [condition("window", "otherwise")]
        with self.assertRaises(ValueError):
            self.body()

    def test_join_visible_in_descendant_but_not_sibling(self):
        control = dict(kind="branch", id="control-2", when="ref:allowed", then=[3])
        self.layout.update(inputs=[predicate("window"), predicate("allowed")], body=[self.branch, control])
        self.operations[2]["regionPath"] = [condition("allowed", node=2)]
        _, merge, control_node = self.body()
        self.assertEqual(control_node["then"][0]["params"]["actual"], reference(merge))
        control.update(id="control-1", then=[self.branch], otherwise=[3])
        self.branch["id"] = "control-2"
        self.layout.update(inputs=[predicate("allowed"), predicate("window")], body=[control])
        for step in self.operations[:2]:
            step["regionPath"].insert(0, condition("allowed"))
        self.operations[2]["regionPath"] = [condition("allowed", "otherwise")]
        with self.assertRaises(ValueError):
            self.body()

    def test_output_must_be_public_and_concrete_even_for_any_input(self):
        self.consumer["inputs"]["actual"] = "any"
        for first, second in (("text", "number"), ("any", "any"), ("other", "other"), ("text", "any")):
            with self.subTest(first=first, second=second), self.assertRaises(ValueError):
                self.first["outputs"]["name"] = first
                self.second["outputs"]["name"] = second
                self.body()
        self.first["outputs"]["name"] = self.second["outputs"]["name"] = "text"
        self.second["sensitiveOutputs"] = ["name"]
        with self.assertRaises(ValueError):
            self.body()

    def test_required_input_needs_two_guaranteed_outputs(self):
        for binding in self.first, self.second:
            with self.subTest(uses=binding["uses"]), patch.dict(binding, requiredOutputs=["unit"]):
                with self.assertRaises(ValueError):
                    self.body()
                with patch.dict(self.consumer, requiredInputs=[]):
                    _, merge, check = self.body()
                    self.assertEqual(check["params"]["actual"], reference(merge))
        self.consumer.update(requiredInputs=[], capabilities=["CHECK"])
        self.operations[2]["requiredCapability"] = "CHECK"
        self.capabilities.append(dict(self.catalog, capability="CHECK", requiredParams=["actual"]))
        self.assertEqual(self.body()[2]["kind"], "operation")
        self.first.pop("requiredOutputs")
        with self.assertRaisesRegex(ValueError, "required outputs"):
            self.body()

    def test_consumer_rejects_placement_sensitive_incompatible_or_undeclared_fields(self):
        with patch.dict(self.consumer, sensitiveInputs=["actual"]), self.assertRaises(ValueError):
            self.body()
        with patch.dict(self.consumer, inputs={"actual": "boolean"}), self.assertRaises(ValueError):
            self.body()
        with patch.dict(self.consumer, inputs={}, additionalParams=True), patch.dict(
                self.catalog, optionalParams=["actual"]), self.assertRaises(ValueError):
            self.body()
        for field in ("executionEnvironment", "workloadEnvironment", "system"):
            self.operations[2]["valueFrom"] = {field: dict(join=pair())}
            self.consumer.update(inputs={field: "text"}, requiredInputs=[field])
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.body()

    def test_exact_join_inventory_and_paths_are_mandatory(self):
        for joins in ([], [pair(), pair()], [pair(), pair("unit")], [pair("unit"), pair()], [pair("unit")]):
            with self.subTest(joins=joins), patch.dict(self.branch, joins=joins), self.assertRaises(ValueError):
                self.body()
        with patch.dict(self.branch, then=[2], otherwise=[1]), self.assertRaises(ValueError):
            self.body()
        with (patch.dict(self.branch, when="ref:other"), patch.dict(self.layout, inputs=[predicate("other")]),
              self.assertRaises(ValueError)):
            self.body()
        with patch.dict(self.branch, id="forged"), self.assertRaises(ValueError):
            self.body()
        with patch.dict(self.branch, extra="forged"), self.assertRaises(ValueError):
            self.body()
        with patch.dict(self.layout, inputs=[predicate("window"), predicate("unused")]), self.assertRaises(ValueError):
            self.body()
        with patch.dict(self.operations[2], parameters={"actual": "forged"}), self.assertRaises(ValueError):
            self.body()
        self.branch.pop("joins")
        with self.assertRaises(ValueError):
            self.body()

    def test_reject_invalid_sources_even_when_duplicated_in_layout(self):
        for projection in (dict(step=True, output="name"), dict(step=0, output="name"),
                           dict(step=2, output="name"), dict(step=3, output="name"),
                           dict(step=1, output="missing"), dict(step=1, output="bad.name"),
                           dict(step=1, output="name", expression="ref:forged")):
            invalid = dict(pair(), then=projection)
            self.branch["joins"] = [invalid]
            self.operations[2]["valueFrom"] = dict(actual=dict(join=invalid))
            with self.subTest(source=projection), self.assertRaises(ValueError):
                self.body()

    def test_statement_limit_counts_aliases_and_merge(self):
        with patch.object(staged_profile, "MAX_STATEMENTS", 7):
            self.assertEqual(len(self.body()), 3)
        with patch.object(staged_profile, "MAX_STATEMENTS", 6), self.assertRaises(ValueError):
            self.body()


if __name__ == "__main__":
    unittest.main()
