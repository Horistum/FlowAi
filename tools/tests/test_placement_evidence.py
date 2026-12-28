# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Property checks for independently bound role evidence across repeated operations."""
import copy
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host import infrastructure, placement
from authoring_host.contracts import HostError

RUNNER = "executionEnvironment"
DESTINATION = "workloadEnvironment"


class PlacementEvidenceTests(unittest.TestCase):
    def test_installed_host_manifest_includes_all_imports_for_placement_replay(self):
        project = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as work:
            dest = Path(work)
            shutil.copyfile(project / "tools/flow-author", dest / "flow-author")
            for name in (project / "gradle/authoring-host-sources.txt").read_text().splitlines():
                (dest / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(project / "tools" / name, dest / name)
            result = subprocess.run([sys.executable, "-E", "-s", "flow-author", "check", "--help"],
                                    cwd=dest, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--placement", result.stdout)

    def setUp(self):
        self.target = "orchestrator"
        self.action = dict(uses="atlas.deliver", inputs={"item": "text", RUNNER: "text", DESTINATION: "text"},
                           capabilities=["DEPLOY"], sensitiveInputs=[], requiredSystemConfig={"atlas": []},
                           requiredInputs=["item"], literalKinds={"text": ["text"]})
        self.contracts = dict(moduleBindings=[self.action], scopeTargets=[self.target])
        self.source = dict(cluster="zone-8", implementation="atlas", clusterRole="reuse", clusterState="existing",
                           orchestrationTarget=self.target, managedResource="item Bay", operation="deploy")
        self.review = dict(graphDigest="graph", inputSource={"sha256": "proposal"}, target=self.target,
                           targetDisposition="executable", renderAuthorized=False, renderRequested=False, exitCode=0)

    def scope(self, *inputs):
        declarations = [dict(uses="atlas.deliver", capability="DEPLOY", inputs=dict(item="Bay", **values))
                        for values in inputs]
        captured = infrastructure.capture(self.source, self.target, None, [self.target], declarations)
        return infrastructure.assess(captured, self.contracts, [])["scope"]

    def sample(self, runners=("Lab-2",)):
        scope = self.scope(*[{RUNNER: runner} for runner in runners])
        tasks, jobs = [], []
        for pos, runner in enumerate(runners):
            # This independent fixture never reads expected fields from scope or plans.
            node = f"result.{pos}"
            values = {"item": "Bay", RUNNER: runner, DESTINATION: "zone-8"}
            tasks.append(dict(id=node, kind="task", module="atlas", action="deliver", semanticCapability="DEPLOY",
                              target="toolchain", inputs={k: json.dumps(v) for k, v in values.items()},
                              dependencies=[f"result.{pos - 1}"] if pos else []))
            bindings = {k: dict(kind="TASK_PARAMETER", name=k, value=json.dumps(values[k]), resolutionStatus="RESOLVED")
                        for k in (RUNNER, DESTINATION)}
            payload = dict(reference="dispatch", target=self.target, bindings=bindings, evidenceReference="test-contract")
            action = dict(type="action", module="atlas", action="deliver", target="toolchain", id=f"label-{pos}",
                          metadata={"sourceTask": node, DESTINATION: "zone-8"}, params=values,
                          rendererPayload=payload, materialization=dict(status="NATIVE"))
            jobs.append(dict(id=f"job-{pos}", metadata={RUNNER: runner}, steps=[dict(type="group", children=[action])]))
        plan = dict(flowName="test", planVersion="test-version", nodes=tasks)
        selection = dict(target=self.target, explicit=True, flowName="test", planVersion="test-version")
        manifest = dict(target=self.target, flowName="test", jobs=jobs)
        readiness = dict(target=self.target, mode="EXECUTABLE")
        return scope, {"workflows": [dict(canonicalPlan=plan)]}, self.review, (manifest, selection, readiness)

    def test_identity_survives_permuted_projections_and_detects_one_swapped_job(self):
        rng = random.Random(499)
        for width in range(2, 18):
            runners = [f"Úloha-{rng.getrandbits(64):016x}" for _ in range(width)]
            case = self.sample(runners)
            jobs = case[3][0]["jobs"]
            rng.shuffle(jobs)
            report, mismatch = placement.assess(*case)
            self.assertIsNone(mismatch)
            self.assertEqual(report["state"], "matched")
            self.assertFalse(report["renderAuthorized"])
            self.assertEqual([r["jobId"] for r in report["roles"] if r["role"] == RUNNER],
                             [f"job-{i}" for i in range(width)])
            jobs[0]["metadata"], jobs[1]["metadata"] = jobs[1]["metadata"], jobs[0]["metadata"]
            report, mismatch = placement.assess(*case)
            self.assertTrue(mismatch)
            self.assertEqual(sum(r["projection"] == "conflict" for r in report["roles"]), 2)

    def test_projection_mutations_cannot_borrow_task_values_or_provider_defaults(self):
        for mutation in ("duplicate", "omitted", "stale", "wrong-system", "other-role", "symbolic", "literal",
                         "wrong-target", "wrong-value", "wrong-parameter", "default", "shadow", "unselected", "semantic-only"):
            with self.subTest(mutation=mutation):
                case = self.sample()
                jobs = case[3][0]["jobs"]
                step = jobs[0]["steps"][0]["children"][0]
                payload = step["rendererPayload"]
                field = payload["bindings"][DESTINATION]
                if mutation == "duplicate":
                    jobs.append(copy.deepcopy(jobs[0]))
                elif mutation == "omitted":
                    jobs.clear()
                elif mutation == "stale":
                    step["metadata"]["sourceTask"] = "elsewhere"
                elif mutation == "wrong-system":
                    step["target"] = "zone-8"
                elif mutation == "other-role":
                    field["name"] = RUNNER
                elif mutation == "symbolic":
                    field["resolutionStatus"] = "SYMBOLIC"
                elif mutation == "literal":
                    field["kind"] = "LITERAL"
                elif mutation == "wrong-target":
                    payload["target"] = "other"
                elif mutation == "wrong-value":
                    field["value"] = '"ZONE-8"'
                elif mutation == "wrong-parameter":
                    step["params"][DESTINATION] = "ZONE-8"
                elif mutation == "default":
                    field["defaultValue"] = "zone-8"
                elif mutation == "shadow":
                    step["metadata"].pop(DESTINATION)
                    step["metadata"]["namespace"] = "zone-8"
                elif mutation == "unselected":
                    jobs[0]["metadata"].clear()
                else:
                    step["materialization"]["status"] = "SEMANTIC_ONLY"
                self.assertNotEqual(placement.assess(*case)[0]["state"], "matched")

    def test_target_receipts_cannot_be_substituted_or_promoted(self):
        for index, key in ((0, "flowName"), (1, "planVersion"), (1, "target"), (2, "target"), (2, "mode")):
            case = self.sample()
            case[3][index][key] = "other"
            with self.assertRaises(HostError):
                placement.assess(*case)
        case = self.sample()
        case[3][2]["mode"] = "REVIEW_ONLY"
        case[2]["targetDisposition"] = "review_only"
        self.assertEqual(placement.assess(*case)[0]["state"], "incomplete")

    def test_an_environment_must_be_named_in_the_correct_public_field(self):
        for field in (RUNNER, DESTINATION):
            case = self.sample()
            node = case[1]["workflows"][0]["canonicalPlan"]["nodes"][0]
            node["inputs"][field] = '"toolchain"'
            self.assertIsNotNone(placement.assess(*case)[1])
        with self.assertRaises(HostError):
            self.scope({DESTINATION: "Zone-8"})
        self.action["sensitiveInputs"] = [DESTINATION]
        with self.assertRaises(HostError):
            self.scope({})
        self.action["sensitiveInputs"] = []
        self.action["inputs"][DESTINATION] = "boolean"
        with self.assertRaises(HostError):
            self.scope({})
        del self.action["inputs"][DESTINATION]
        self.assertEqual(self.scope({})["parameters"], {"item": "Bay"})

    def test_only_reviewed_roles_are_proposable_without_changing_the_installed_catalog(self):
        other = dict(self.action, uses="boreal.read")
        mandatory = dict(other, uses="tundra.send", requiredInputs=[RUNNER])
        bindings = [self.action, other, mandatory]
        snapshot = copy.deepcopy(bindings)
        ordinary = infrastructure.provider_bindings(bindings, None)
        self.assertEqual([row["inputs"] for row in ordinary], [{"item": "text"}] * 2)
        one = infrastructure.provider_bindings(bindings, self.scope({}))
        self.assertEqual(one[0]["inputs"], {"item": "text", DESTINATION: "text"})
        self.assertEqual(one[1]["inputs"], {"item": "text"})
        both = infrastructure.provider_bindings(bindings, self.scope({}, {RUNNER: "Lab"}))
        self.assertEqual(both[0], self.action)
        self.assertEqual(both[1]["inputs"], {"item": "text"})
        self.assertEqual(bindings, snapshot)

    def test_portable_and_missing_role_fields_stay_unproven(self):
        case = self.sample()
        scope, plans, review = case[:3]
        review.update(target=None, targetDisposition="not-requested")
        scope["orchestrationTarget"] = None
        report, mismatch = placement.assess(scope, plans, review)
        self.assertIsNone(mismatch)
        self.assertEqual(report["state"], "incomplete")
        self.assertEqual({r["projection"] for r in report["roles"]}, {"unavailable"})


class ScopedContractTests(unittest.TestCase):
    def setUp(self):
        self.target = "orchestrator"
        self.action = dict(uses="beacon.publish", inputs={"topic": "text", RUNNER: "text"},
                           capabilities=["NOTIFY"], sensitiveInputs=[], requiredSystemConfig={"beacon": []},
                           requiredInputs=["topic"], literalKinds={"text": ["text"]})
        self.contracts = dict(moduleBindings=[self.action], scopeTargets=[self.target])
        self.rules = [dict(check=dict(kind="operation-at", position=n, implementation="Beacon", capability="NOTIFY",
                                      inputs={"topic": name, RUNNER: f"Pool-{n}"}))
                      for n, name in enumerate(("Audit", "Recovery"), 1)]

    def capture(self):
        source = infrastructure.occurrence_scope(self.rules, self.target)
        return infrastructure.capture(source, self.target, None, [self.target])

    def test_scoped_inputs_are_independent_and_match_the_installed_action(self):
        source = self.capture()
        review = infrastructure.assess(source, self.contracts, [])
        self.assertEqual(infrastructure.READY, review["status"])
        self.assertEqual([{"topic": "Audit", RUNNER: "Pool-1"}, {"topic": "Recovery", RUNNER: "Pool-2"}],
                         [step["parameters"] for step in review["scope"]["operations"]])
        self.assertEqual(["beacon.publish"] * 2, [step["selectedBinding"] for step in review["scope"]["operations"]])
        with self.assertRaises(HostError):
            infrastructure.capture(source, self.target, None, [self.target],
                                   [dict(uses="beacon.publish", capability="NOTIFY", inputs={"topic": "Audit"})])

    def test_occurrences_cannot_borrow_positions_or_invent_a_second_role(self):
        for changed in (self.rules[1:], self.rules[::-1], self.rules * 2,
                        [dict(check=dict(self.rules[0]["check"], kind="unknown"))],
                        [dict(check=dict(self.rules[0]["check"], inputs={"topic": "Recovery"}))],
                        [dict(check=dict(self.rules[0]["check"], inputs={RUNNER: "Pool-2", DESTINATION: "East"}))]):
            with self.subTest(changed=changed), self.assertRaises(HostError):
                infrastructure.occurrence_scope(changed, self.target)

    def test_earlier_output_must_exist_and_match_the_installed_consumer_type(self):
        self.action["outputs"] = {"ok": "boolean", "address": "text"}
        self.action["requiredOutputs"] = ["address"]
        second = self.rules[1]["check"]
        del second["inputs"]["topic"]
        for index, field, expected in ((1, "address", infrastructure.READY), (1, "ok", infrastructure.BLOCKED),
                                       (2, "address", infrastructure.BLOCKED), (1, "other", infrastructure.BLOCKED)):
            second["valueFrom"] = {"topic": {"step": index, "output": field}}
            result = infrastructure.assess(self.capture(), self.contracts, [])
            self.assertEqual(expected, result["status"])
            if expected == infrastructure.READY:
                self.assertEqual(second["valueFrom"], result["scope"]["operations"][1]["valueFrom"])

    def test_partial_or_sensitive_binding_is_blocked_before_provider_dispatch(self):
        for change in (dict(requiredInputs=["topic", "missing"]), dict(sensitiveInputs=["topic"]),
                       dict(inputs={"topic": "number", RUNNER: "text"}), dict(inputs={"topic": "text"})):
            with self.subTest(change=change):
                contracts = dict(self.contracts, moduleBindings=[dict(self.action, **change)])
                result = infrastructure.assess(self.capture(), contracts, [])
                self.assertEqual(infrastructure.BLOCKED, result["status"])
                self.assertEqual([], result["questions"])
