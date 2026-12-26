# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Public, operator-declared joins. No private requirements or model output fixtures."""
from copy import deepcopy
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "examples/goal-authoring"))
from authoring_host import infrastructure, scope_regions
from authoring_host.contracts import HostError, canonical, loads
from operations_profile import SourceOperationDialogue


def branch(arm, node=1, name="choice"):
    return dict(kind="condition", node=node, condition=name, arm=arm)


def join(left=1, right=2, first="a", second="b"):
    return dict(join=dict(then=dict(step=left, output=first), otherwise=dict(step=right, output=second)))


def step(*path, **refs):
    return dict(uses="meter.read", capability="VERIFY", inputs={}, regionPath=list(path), valueFrom=refs)


class OperationJoinTests(unittest.TestCase):
    def setUp(self):
        self.source = dict(implementation="meter", cluster="Lab", clusterRole="runner", clusterState="existing",
                           operation=None, managedResource=None, orchestrationTarget="dev")
        self.action = dict(uses="meter.read", capabilities=["VERIFY"], requiredSystemConfig={"sensor": []},
                           inputs={"sample": "any", "other": "text"}, outputs={"a": "text", "b": "text"},
                           requiredInputs=[], requiredOutputs=[], sensitiveInputs=[], additionalParams=False,
                           literalKinds={"text": ["text"], "any": ["text"]}, continuity={"requires": [], "provides": []})
        self.cap = dict(capability="VERIFY", requiredParams=[], optionalParams=[], bindingOnlyParams=[],
                        description="Observe a sensor.")
        self.contracts = dict(moduleBindings=[self.action], capabilityCatalog=[self.cap], scopeTargets=["dev"])
        self.steps = [step(branch("then")), step(branch("otherwise")), step(sample=join())]

    def review(self, steps):
        source = infrastructure.capture(self.source, None, None, ["dev"], steps)
        infrastructure.validate_declarations(source, self.contracts)
        result = infrastructure.assess(source, self.contracts, [])
        self.assertEqual(infrastructure.READY, result["status"])
        return result["scope"]

    def test_interactive_and_file_replay_validate_both_signatures(self):
        source = dict(self.source, clusterRole=None)
        packets = [dict(id="scope-cluster-role", answer="runner sequence")]
        for pos, row in enumerate(self.steps, 1):
            partial = infrastructure.assess(source, self.contracts, packets)
            key = f"scope-step-{pos}"
            self.assertEqual(key, partial["questions"][0]["id"])
            packets.append(dict(id=key, answer=canonical(row).decode()))
        bad = step(sample=join(right=1))
        with self.assertRaises(HostError):
            infrastructure.assess(source, self.contracts, packets[:-1] + [
                dict(id="scope-step-3", answer=canonical(bad).decode())])
        packets.append(dict(id="scope-step-4", answer="done"))
        self.assertEqual(self.review(self.steps), infrastructure.assess(source, self.contracts, packets)["scope"])
        self.action["outputs"]["b"] = "boolean"
        with self.assertRaisesRegex(HostError, "incompatible"):
            infrastructure.assess(source, self.contracts, packets)

    def test_join_requires_an_exact_pair_and_cannot_override_a_literal(self):
        valid = join()["join"]
        for malformed in (None, {}, dict(then=valid["then"]), dict(valid, default=None), [valid],
                          dict(valid, then=dict(step=True, output="a")), dict(valid, otherwise={}),
                          dict(valid, then=dict(step=1, output="a.b")), dict(valid, then=dict(valid["then"], id="a"))):
            with self.subTest(malformed=malformed), self.assertRaises(HostError):
                self.review(self.steps[:2] + [step(sample=dict(join=malformed))])
        for ref in (join(2, 1), join(1, 1), join(1, 3), join(0, 2), join(first="missing"),
                    dict(join(), step=1, output="a"), dict(step=1, output="a")):
            with self.subTest(ref=ref), self.assertRaises(HostError):
                self.review(self.steps[:2] + [step(sample=ref)])
        self.steps[2]["inputs"]["sample"] = "literal"
        with self.assertRaisesRegex(HostError, "only one"):
            self.review(self.steps)

    def test_embedded_interpolation_is_a_second_read_even_when_the_edge_is_shared(self):
        self.action["inputs"]["other"] = "any"
        self.action["literalKinds"]["any"] = ["text", "map"]
        for value in ("path/${merge_1}", {"nested": ["path/${merge_1}"]}):
            self.steps[2]["inputs"]["other"] = value
            with self.subTest(value=value), self.assertRaisesRegex(HostError, "literal"):
                self.review(self.steps)
        self.steps[2]["inputs"]["other"] = "cost $5"
        self.review(self.steps)

    def test_public_types_filtering_and_placement_apply_to_both_arms(self):
        self.review(self.steps)
        old = deepcopy(self.action)
        for override in (dict(sensitiveInputs=["sample"]), dict(sensitiveOutputs=["b"]),
                         dict(inputs={"sample": "json"}), dict(outputs={"a": "json", "b": "map"}),
                         *(dict(outputs={"a": value, "b": value}) for value in ("any", "unknown", "null", "secret"))):
            self.action.update({**old, **override})
            with self.subTest(override=override), self.assertRaises(HostError):
                self.review(self.steps)
        self.action.update(old, sensitiveOutputs=[])
        self.cap["bindingOnlyParams"] = ["sample"]
        for name in ("executionEnvironment", "workloadEnvironment", "system", "sample"):
            self.action["inputs"][name] = "text"
            with self.subTest(name=name), self.assertRaises(HostError):
                self.review(self.steps[:2] + [step(**{name: join()})])

    def test_required_input_needs_two_guaranteed_outputs_even_for_portable_requirements(self):
        for owner, key in ((self.action, "requiredInputs"), (self.cap, "requiredParams")):
            owner[key] = ["sample"]
            for row in self.steps[:2]:
                row["inputs"]["sample"] = "seed"
            for outputs in ([], ["a"], ["b"]):
                self.action["requiredOutputs"] = outputs
                with self.subTest(source=key, outputs=outputs), self.assertRaisesRegex(HostError, "guaranteed"):
                    self.review(self.steps)
            self.action["requiredOutputs"] = ["a", "b"]
            self.review(self.steps)
            owner[key] = []

    def test_only_the_completed_owning_condition_exports_to_its_parent(self):
        a, b = branch("then"), branch("otherwise")
        outer = branch("then", name="outer")
        retry = dict(kind="retry", node=1, arm="body", max=2, delay="1s", backoff="fixed")
        nested = [step(outer, a), step(outer, b), step(outer, sample=join())]
        self.review(nested)
        self.review([step(retry, a), step(retry, b), step(retry, sample=join())])
        # Identical predicate and arm labels on siblings do not imply shared ownership.
        siblings = [step(a), step(b), step(branch("then", 2)), step(branch("otherwise", 2))]
        for rows in (nested[:2] + [step(sample=join())], [step(a), step(b), step(b, sample=join())],
                     [step(retry, a), step(retry, b), step(sample=join())],
                     [step(a, retry), step(b), step(sample=join())],
                     siblings + [step(sample=join(1, 4))], [step(a), step(a), step(b), step(sample=join())]):
            with self.subTest(rows=rows), self.assertRaises(HostError):
                self.review(rows)
        layout = scope_regions.control_layout(siblings + [step(sample=join(3, 4), other=join())])
        self.assertEqual([layout["body"][i]["joins"] for i in (0, 1)], [[join()["join"]], [join(3, 4)["join"]]])

    def test_synthetic_statements_count_once_each_and_never_renumber_consumer_slots(self):
        def rows(size):
            fields = {f"x{i}": join(first=f"out{i}") for i in range(size)}
            return self.steps[:2] + [step(**fields), step(sample=join(first="out0"))]
        layout = scope_regions.control_layout(rows(665))
        self.assertEqual(len(layout["body"][0]["joins"]), 665)
        self.assertEqual(layout["body"][1:], [3, 4])
        with self.assertRaisesRegex(HostError, "statement limit"):
            scope_regions.control_layout(rows(666))
        unsupported = dict(kind="loop", arm="body", item="x", source="records", node=3)
        with self.assertRaisesRegex(HostError, "supported"):
            scope_regions.control_layout(self.steps + [step(unsupported)])
        with self.assertRaises(HostError):
            scope_regions.validate_review([dict(row, action="read") for row in self.steps])

    def test_generated_assemblies_keep_positions_fields_and_shared_consumers(self):
        rng = random.Random(413)
        for _ in range(32):
            n, m = rng.randint(1, 6), rng.randint(1, 6)
            a, b = rng.randint(1, n), n + rng.randint(1, m)
            field = "field_" + str(rng.getrandbits(30))
            self.action["outputs"][field] = "text"
            selected = join(a, b, field, "a")
            extra = join(a, b, "a", field)
            name = rng.choice(["merge_1", "alias_1_then", "step_1", "ready"])
            rows = ([step(branch("then", name=name)) for _ in range(n)] +
                    [step(branch("otherwise", name=name)) for _ in range(m)] +
                    [step(sample=selected, other=extra), step(branch("then", 3, "more"), sample=selected)])
            scope = self.review(rows)
            layout = scope_regions.control_layout(scope["operations"])
            self.assertEqual(layout["body"][0]["joins"], [extra["join"], selected["join"]])
            data = dict(self.contracts, infrastructureScope=dict(scope, controlLayout=layout),
                        userAnswers=[], compilerFeedback={}, previousResponse={},
                        request=dict(mode="DRAFT", userText="Compare the observations.", context={}))
            dialogue = SourceOperationDialogue({"input": loads(canonical(data)), "output_schema": {"oneOf": [
                {"properties": {"kind": {"const": "clarify"}}}]}})
            choices = {k: dict(uses="meter.read", systemType="sensor") for k in dialogue.schema()["required"]}
            intent = dialogue.reply(choices)["normalizedIntent"]
            arm, first, second, consumer, more = intent["workflows"][0]["body"]
            def ref(item):
                return "ref:" + item["id"].replace("-", "_")
            self.assertEqual(arm["then"][-1]["value"], ref(arm["then"][a - 1]) + "." + field)
            self.assertEqual(arm["otherwise"][-1]["value"], ref(arm["otherwise"][b - n - 1]) + ".a")
            self.assertEqual(second["sources"], [ref(arm["then"][-1]), ref(arm["otherwise"][-1])])
            self.assertEqual(consumer["params"]["sample"], ref(second))
            self.assertEqual(consumer["params"]["other"], ref(first))
            self.assertEqual(more["then"][0]["params"]["sample"], ref(second))
