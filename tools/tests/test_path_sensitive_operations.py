"""Public scope commissioning, private criteria and deterministic provider assembly."""
from copy import deepcopy
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "examples/goal-authoring"))
from authoring_host import infrastructure, scope_regions
from authoring_host.contracts import HostError, canonical, loads, requirements
from local_gguf import authored_profile
from operations_profile import SourceOperationDialogue


class ControlInventoryTests(unittest.TestCase):
    def setUp(self):
        self.true = dict(node=1, kind="condition", arm="then", condition="window")
        self.false = dict(self.true, arm="otherwise")
        self.body = dict(node=1, kind="try", arm="body", propagate=True)
        self.handler = dict(self.body, arm="errorHandler")
        self.retry = dict(node=1, kind="retry", arm="body", max=4, delay="3s", backoff="fixed")
        self.source = dict(implementation="probe", cluster="Lab", clusterRole="runner",
                           clusterState="existing", operation=None, managedResource=None, orchestrationTarget="dev")
        self.binding = dict(uses="probe.read", capabilities=["VERIFY"], requiredSystemConfig={"sensor": []},
                            inputs={"ready": "boolean"}, outputs={"ok": "boolean"}, requiredInputs=["ready"],
                            additionalParams=False, sensitiveInputs=[], literalKinds={"boolean": ["boolean"]},
                            continuity={"requires": [], "provides": []})
        self.catalog = dict(capability="VERIFY", requiredParams=[], optionalParams=[], bindingOnlyParams=[],
                            description="Observe a sensor.")
        self.inventory = dict(moduleBindings=[self.binding], capabilityCatalog=[self.catalog], scopeTargets=["dev"])

    @staticmethod
    def step(*path, source=None):
        row = dict(uses="probe.read", capability="VERIFY", regionPath=list(path), inputs={"ready": False})
        if source is not None:
            row.update(inputs={}, valueFrom={"ready": dict(step=source, output="ok")})
        return row

    def review(self, steps):
        source = infrastructure.capture(self.source, None, None, ["dev"], steps)
        infrastructure.validate_declarations(source, self.inventory)
        return infrastructure.assess(source, self.inventory, [])

    def test_available_values_depend_on_ancestry_not_depth_first_order(self):
        step = self.step
        nested = [step(), step(dict(self.body, node=2), self.true, source=1),
                  step(dict(self.body, node=2), self.true, source=2),
                  step(dict(self.body, node=2), self.false, source=1),
                  step(dict(self.handler, node=2), source=1), step(source=1)]
        self.assertEqual(infrastructure.READY, self.review(nested)["status"])
        for src, dst in [(2, 4), (3, 5), (4, 5), (3, 6), (5, 6)]:
            mutant = deepcopy(nested)
            mutant[dst-1]["valueFrom"]["ready"]["step"] = src
            with self.subTest(src=src, dst=dst), self.assertRaisesRegex(HostError, "every path"):
                self.review(mutant)
        parallel = dict(node=1, kind="parallel", arm="branches", index=1, name="first", failFast=True)
        for paths in ([step(self.true), step(self.false, source=1)],
                      [step(self.body), step(self.handler, source=1)],
                      [step(self.retry), step(source=1)],
                      [step(parallel), step(dict(parallel, index=2, name="second"), source=1)]):
            with self.assertRaisesRegex(HostError, "every path"):
                self.review(paths)

    def test_interactive_capture_rejects_cross_arm_value_before_done(self):
        source = dict(self.source, clusterRole=None)
        packets = [dict(id="scope-cluster-role", answer="runner sequence"),
                   dict(id="scope-step-1", answer=canonical(self.step(self.body)).decode())]
        self.assertEqual("scope-step-2", infrastructure.assess(source, self.inventory, packets)["questions"][0]["id"])
        with self.assertRaisesRegex(HostError, "every path"):
            infrastructure.assess(source, self.inventory, packets + [
                dict(id="scope-step-2", answer=canonical(self.step(self.handler, source=1)).decode())])
        with self.assertRaisesRegex(HostError, "failure handler"):
            infrastructure.assess(source, self.inventory, packets + [dict(id="scope-step-2", answer="done")])

    def test_structural_mutations_are_rejected_before_profile_choice(self):
        step = self.step
        for rows in ([step(self.false)], [step(self.true), step(self.false), step(self.true)],
                     [step(), step(self.true)], [step(dict(self.true, node=2))],
                     [step(self.true), step(dict(self.false, condition="different"))],
                     [step(self.body), step(dict(self.handler, propagate=False))],
                     [step(dict(self.true, condition="true"))], [step(self.true, self.true)], [step(self.retry, self.retry)],
                     [step(self.retry, self.body), step(self.retry, self.handler)],
                     [step(dict(self.retry, delay="00s"))], [step(dict(self.retry, max=101))],
                     [step(dict(self.retry, backoff="variable"))], [step(dict(self.retry, delay="3601s"))]):
            with self.subTest(rows=rows), self.assertRaises(HostError):
                self.review(rows)

    def test_generated_trees_use_control_slots_and_never_serialize_sibling_arms(self):
        rng = random.Random(411)
        for _ in range(50):
            name = "probe" + str(rng.randrange(100000))
            self.source["implementation"] = name
            self.binding["uses"] = name + ".read"
            count = rng.randint(1, 5)
            first = dict(self.true, node=count+1, condition="flag" + str(rng.randrange(10000)))
            retry = dict(self.retry, max=rng.randint(1, 100), delay=f"{rng.randint(0, 3600)}s")
            attempt = dict(self.body, propagate=bool(rng.getrandbits(1)))
            earlier = rng.randint(1, count)
            rows = [self.step() for _ in range(count)] + [
                self.step(first, attempt, source=earlier), self.step(first, attempt, source=count+1),
                self.step(first, dict(attempt, arm="errorHandler")),
                self.step(dict(first, arm="otherwise"), retry, source=earlier), self.step()]
            for row in rows:
                row["uses"] = self.binding["uses"]
            scope = self.review(rows)["scope"]
            scope["controlLayout"] = scope_regions.control_layout(scope["operations"])
            data = dict(self.inventory, infrastructureScope=scope, userAnswers=[], compilerFeedback={}, previousResponse={},
                        request=dict(mode="DRAFT", userText=rng.choice(["Ověř měřidla.", "Prüfe die Messwerte.", "測定値を確認。"]), context={}))
            self.assertEqual("source", authored_profile("operations", data))
            self.assertEqual("full", authored_profile("full", data))
            dialogue = SourceOperationDialogue({"input": loads(canonical(data)), "output_schema": {"oneOf": [
                {"properties": {"kind": {"const": "clarify"}}}]}})
            selections = {slot: dict(uses=self.binding["uses"], systemType="sensor")
                          for slot in dialogue.schema()["required"]}
            intent = dialogue.reply(selections)["normalizedIntent"]
            self.assertEqual(intent["intentVersion"], "3.1")
            self.assertEqual(intent["inputs"], [dict(name=first["condition"], type="boolean", required=True)])
            body = intent["workflows"][0]["body"]
            self.assertEqual(len(body), count + 2)
            guarded, = body[count]["then"]
            repeated, = body[count]["otherwise"]
            self.assertEqual(guarded["disposition"], "propagate" if attempt["propagate"] else "recover")
            self.assertEqual(guarded["onFailure"][0]["requires"], [])
            self.assertEqual(guarded["body"][1]["requires"], [f"step-{count+1}"])
            self.assertEqual(repeated["body"][0]["params"]["ready"], f"ref:step_{earlier}.ok")
            self.assertEqual(repeated["body"][0]["requires"], [f"step-{earlier}"])
            self.assertEqual(repeated["maxAttempts"], retry["max"])
            self.assertEqual(repeated["delaySeconds"], int(retry["delay"][:-1]))
            self.assertEqual(body[-1]["requires"], [])

    def test_compiled_path_review_fails_even_with_a_resolved_value_edge(self):
        def task(n, ready):
            return dict(id=str(n), kind="task", module="probe", action="read", resultName=f"result{n}",
                        semanticCapability="VERIFY", inputs=dict(ready=ready))
        first = task(1, "false")
        second = task(2, "false")
        plan = dict(nodes=[dict(kind="condition", condition="window", then=[first], otherwise=[second])],
                    inputs=[dict(name="window", type="boolean", required=True)])
        scope = self.review([self.step(self.true), self.step(self.false)])["scope"]
        def mismatch():
            return infrastructure.candidate_mismatch(scope, dict(workflows=[dict(canonicalPlan=plan)]))
        self.assertIsNone(mismatch())
        for override in (dict(type="text"), dict(required=False), dict(defaultExpression="true")):
            plan["inputs"][0].update(override)
            self.assertIsNotNone(mismatch())
            plan["inputs"][0] = dict(name="window", type="boolean", required=True)
        second["dependencies"] = ["1"]
        self.assertIn("prerequisite", mismatch())
        del second["dependencies"]
        scope["operations"][1].update(parameters={}, valueFrom=dict(ready=dict(step=1, output="ok")))
        second["inputs"]["ready"] = "result1.ok"
        plan["dependencyRelations"] = [dict(sourceNodeId="1", targetNodeId="2", kind="VALUE", resolution="RESOLVED", channel="result1")]
        self.assertIn("every path", mismatch())

    def test_confirmed_criteria_are_versioned_and_keep_independent_provenance(self):
        quotes = ["Pokud ano, ověř. ", "Jinak vyčkej."]
        request = dict(userText="".join(quotes), mode="DRAFT", context={})
        rows = [dict(id=f"op-{i}", sourceQuote=q, check=dict(kind="operation-at", position=i, action="read",
                     implementation="probe", capability="VERIFY", inputs=dict(ready=False), regionPath=[path]))
                for i, (q, path) in enumerate(zip(quotes, [self.true, self.false]), 1)]
        doc = dict(formatVersion=10, request=request, origin="REVIEWER_AUTHORED", confirmation="CONFIRMED",
                   reviewerId="other", requirements=rows)
        self.assertEqual(doc, requirements(canonical(doc), request))
        for override in (dict(formatVersion=9), dict(origin="SOURCE_DECLARED"), dict(confirmation="PROVISIONAL"),
                         dict(reviewerId=""), dict(requirements=rows[:1])):
            with self.assertRaises(HostError):
                requirements(canonical(dict(doc, **override)), request)
        rows[1]["check"].update(inputs={}, valueFrom={"ready": dict(step=1, output="ok")})
        with self.assertRaisesRegex(HostError, "Unavailable producer"):
            requirements(canonical(doc), request)
