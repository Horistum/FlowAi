import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host.contracts import HostError
from probe_scenario_plan import OperationFailure, UnsupportedPlan, check_controls, run_plan


class PlanProbeTests(unittest.TestCase):
    def test_workflow_failure_sentinel_and_unvisited_controls_are_unsupported(self):
        task = {"kind": "task", "module": "rest", "action": "call"}
        sentinel = {"kind": "try", "body": [], "errorHandler": [task], "requiredCapabilities": ["errorHandlers.finally"]}
        with self.assertRaises(UnsupportedPlan):
            check_controls([task, sentinel])
        conditional_handler = {"kind": "try", "body": [task], "errorHandler": [{"kind": "condition"}]}
        with self.assertRaises(UnsupportedPlan):
            check_controls([conditional_handler])

    def test_failed_attempt_keeps_calls_but_discards_completed_ids_and_values(self):
        def task(name, **fields):
            return dict({"id": name, "module": "rest", "action": "call", "kind": "task", "dependencies": [],
                         "inputs": {}, "resultName": name, "outputs": []}, **fields)

        source = {"kind": "try", "id": "source", "dependencies": [], "body": [task("begin"), task("producer")],
                  "errorHandler": [task("recover")]}
        for consumer, diagnostic in [(task("use", dependencies=["producer"]), "before its dependency"),
                                     (task("use", inputs={"value": "producer"}), "unavailable plan input")]:
            with self.subTest(consumer=consumer):
                called = []

                def dispatch(node, inputs):
                    name = node["id"]
                    called.append(name)
                    if name == "gate" or (name == "begin" and called.count("begin") == 2):
                        raise OperationFailure(name)
                    return "first-attempt-output"

                retry = {"kind": "retry", "id": "retry", "dependencies": [], "max": 2, "backoff": "fixed", "delay": "0s",
                         "body": [source, consumer, task("gate")]}
                with self.assertRaisesRegex(HostError, diagnostic):
                    run_plan({"nodes": [retry]}, dispatch)
                self.assertEqual(["begin", "producer", "use", "gate", "begin", "recover"], called)
