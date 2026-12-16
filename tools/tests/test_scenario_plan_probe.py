# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host.contracts import HostError
from probe_scenario_plan import OperationFailure, UnsupportedPlan, check_controls, recovery, run_plan


class PlanProbeTests(unittest.TestCase):
    def test_recovery_probe_rejects_extra_inputs_even_when_the_result_reference_is_correct(self):
        def operation(name, capability, inputs):
            return self.task(name, module='standard', action='execute', semanticCapability=capability,
                inputs={'capability': json.dumps(capability.lower()), 'operation': json.dumps(capability.lower()), **inputs})
        plan = {'nodes': [
            operation('copy', 'BACKUP', {key: json.dumps(value) for key, value in
                {'subject': 'orders-production', 'destination': 'retained-vault', 'retention': 'P30D'}.items()}),
            self.task('gate', kind='approval', inputs={'mode': 'manual'}),
            operation('restore', 'RESTORE', {'subject': '"orders-rehearsal"', 'recoveryPoint': 'copy'}),
            operation('verify', 'VERIFY', {'resource': '"orders-rehearsal"', 'criteria': 'restore'})]}
        self.assertEqual(6, len(recovery(plan)))
        for field, value in (('environment', '"After approval"'), ('selector', 'copy')):
            plan['nodes'][-1]['inputs'][field] = value
            with self.assertRaisesRegex(HostError, 'Verification did not inspect'):
                recovery(plan)
            del plan['nodes'][-1]['inputs'][field]

    def test_native_jobs_consume_actual_rendered_output_and_report_only_a_failed_regression(self):
        rendered = self.task('render', module='helm', action='template')
        test = self.task('test', module='jenkins', action='test', semanticCapability='TEST',
                         inputs={'suite': '"smoke"', 'target': 'render.text'})
        notice = self.task('notice', module='jenkins', action='notify', semanticCapability='NOTIFY',
                           inputs={'channel': '"maintainers"'})
        transfer = {'kind': 'rethrow-caught-failure', 'id': 'transfer', 'dependencies': []}
        plan = {'nodes': [{'kind': 'try', 'id': 'protected', 'dependencies': [],
                           'body': [rendered, test], 'errorHandler': [notice, transfer]}]}
        for failure in (False, True):
            calls = []
            def dispatch(node, inputs):
                calls.append((node['id'], inputs))
                if node['id'] == 'render':
                    return {'text': 'actual manifest\n'}
                if node['id'] == 'test' and failure:
                    raise OperationFailure('regression failed')
            status, _ = run_plan(plan, dispatch)
            self.assertEqual('regression failed' if failure else 'success', status)
            self.assertEqual(('test', {'suite': 'smoke', 'target': 'actual manifest\n'}), calls[1])
            self.assertEqual(['render', 'test', 'notice'] if failure else ['render', 'test'], [c[0] for c in calls])
        with self.assertRaises(UnsupportedPlan):
            run_plan({'nodes': [dict(test, action='unknown-job')]}, lambda *_: self.fail('Unknown binding dispatched'))

    @staticmethod
    def task(name, **fields):
        return dict({"id": name, "kind": "task", "module": "rest", "action": "call", "resultName": name,
                     "inputs": {}, "outputs": [], "dependencies": []}, **fields)

    @staticmethod
    def condition(predicate, yes, no):
        return {"id": "choice", "kind": "condition", "condition": predicate, "dependencies": [],
                "then": yes, "otherwise": no}

    def test_only_selected_arm_runs_for_actual_boolean_outputs(self):
        branch = self.condition("producer.ok", [self.task("pass", inputs={"text": "producer.text"})],
                                [self.task("fail", inputs={"text": "producer.text"})])
        plan = {"nodes": [self.task("producer"), branch, self.task("after", dependencies=["choice"])]}
        for flag, arm in ((True, "pass"), (False, "fail")):
            calls = []
            def dispatch(node, inputs):
                calls.append((node["id"], inputs))
                return {"ok": flag, "text": "actual"}
            self.assertEqual(("success", []), run_plan(plan, dispatch))
            self.assertEqual([("producer", {}), (arm, {"text": "actual"}), ("after", {})], calls)

    def test_missing_or_non_boolean_predicate_outputs_do_not_select_either_arm(self):
        plan = {"nodes": [self.task("producer"), self.condition("producer.ok", [self.task("yes")], [self.task("no")])]}
        for output in ({}, {"ok": None}, {"ok": 1}, {"ok": "false"}, {"ok": []}):
            calls = []
            def dispatch(node, _):
                calls.append(node["id"])
                return output
            with self.subTest(output=output), self.assertRaisesRegex(HostError, "unknown operation output|Boolean operation output"):
                run_plan(plan, dispatch)
            self.assertEqual(["producer"], calls)

    def test_unvisited_arm_cannot_hide_unsupported_controls_predicates_or_sibling_output(self):
        for unsupported in ({"kind": "match"}, self.condition("producer.ok == true", [], []),
                            self.condition("true", [], []), self.condition("local.ok", [], []),
                            self.task("use", inputs={"unavailable": "local.text"}), self.task("use", dependencies=["local"])):
            nodes = [self.task("producer"), self.condition("producer.ok", [self.task("local")], [unsupported])]
            with self.subTest(node=unsupported), self.assertRaises(UnsupportedPlan):
                run_plan({"nodes": nodes}, lambda *_: self.fail("Unsupported arm reached the service"))
        with self.assertRaises(UnsupportedPlan):
            check_controls([self.task("true"), self.condition("true", [], [])])

    def test_branch_local_outputs_and_dependencies_do_not_escape_after_selection(self):
        for consumer, error in ((self.task("use", inputs={"value": "local"}), "unavailable plan input"),
                                (self.task("use", dependencies=["local"]), "before its dependency"),
                                (self.condition("local.ok", [], []), "outside its lexical scope")):
            branch = self.condition("producer.ok", [self.task("local")], [])
            with self.subTest(consumer=consumer), self.assertRaisesRegex(HostError, error):
                run_plan({"nodes": [self.task("producer"), branch, consumer]}, lambda *_: {"ok": True})

    def test_template_uses_each_runs_nested_text_and_integer_without_recursive_substitution(self):
        path = "/commits/${pr.json.fromRef.latestCommit}/pulls/${pr.json.id}"
        source = {"body": [{"kind": "attempt", "body": [
            {"id": "details", "capability": "CALL_API", "params": {"path": path}}]}]}
        plan = {"nodes": [self.task("open", outputs=["pr"]),
                          self.task("get", sourceId="details", inputs={"path": json.dumps(path)})]}
        for pr, sha in ((27, "abc"), (191, "${literal}")):
            calls = []
            def dispatch(node, inputs):
                calls.append(inputs)
                return {"json": {"id": pr, "fromRef": {"latestCommit": sha}}}
            self.assertEqual(("success", []), run_plan(plan, dispatch, source_workflow=source))
            self.assertEqual([{}, {"path": f"/commits/{sha}/pulls/{pr}"}], calls)
        with self.assertRaisesRegex(UnsupportedPlan, "text or integer"):
            run_plan(plan, lambda *_: {"json": {"id": [], "fromRef": {"latestCommit": "sha"}}}, source_workflow=source)

    def test_ambiguous_or_unsupported_templates_are_rejected_before_dispatch_even_in_unvisited_arm(self):
        valid = "/${producer.json.id}"
        for rendered, authored in ((valid, None), (valid, 'expr:"/\\\\${producer.json.id}"'), (valid, "/${other.json.id}"),
                                   ("/${producer.json[0]}", "/${producer.json[0]}"), ("/${local.x}", "/${local.x}"),
                                   (r"/\\${producer.json.id}", r"/\\${producer.json.id}"), ("/${producer", "/${producer"),
                                   ({"nested": valid}, {"nested": valid})):
            arm = self.task("get", sourceId="details", inputs={"path": json.dumps(rendered)})
            plan = {"nodes": [self.task("producer"), self.condition("producer.ok", [self.task("local")], [arm])]}
            source = {"steps": [{"id": "details", "capability": "CALL_API", "params": {"path": authored}}]}
            with self.subTest(rendered=rendered, authored=authored), self.assertRaises(UnsupportedPlan):
                run_plan(plan, lambda *_: self.fail("Unsupported template reached a service"), source_workflow=source)

    def test_portable_operation_names_preserve_capability_identity(self):
        for capability, name, operation in [
                ("POLICY_CHECK", "policy-check", "policy-check"), ("SYNC", "sync", "data-sync"),
                ("DATA_SYNC", "data-sync", "data-sync"), ("TRANSFORM", "transform", "data-transform"),
                ("RUN_COMMAND", "run-command", "manual-runtime-action")]:
            with self.subTest(capability=capability):
                inputs = {"capability": json.dumps(name), "operation": json.dumps(operation)}
                node = {"kind": "task", "id": "step", "module": "standard", "action": "execute",
                        "semanticCapability": capability, "inputs": inputs, "dependencies": [], "outputs": []}
                calls = []
                self.assertEqual(("success", []), run_plan({"nodes": [node]}, lambda n, p: calls.append((n, p))))
                self.assertEqual([(node, {})], calls)
                for field in inputs:
                    with self.subTest(field=field), self.assertRaisesRegex(HostError, "disagrees"):
                        wrong = dict(node, inputs={**inputs, field: json.dumps("backup")})
                        run_plan({"nodes": [wrong]}, lambda *_: self.fail("Mismatched operation was dispatched"))

    def test_workflow_failure_sentinel_and_unvisited_controls_are_unsupported(self):
        task = {"kind": "task", "module": "rest", "action": "call"}
        sentinel = {"kind": "try", "body": [], "errorHandler": [task], "requiredCapabilities": ["errorHandlers.finally"]}
        with self.assertRaises(UnsupportedPlan):
            check_controls([task, sentinel])
        conditional_handler = {"kind": "try", "body": [task], "errorHandler": [{"kind": "condition"}]}
        with self.assertRaises(UnsupportedPlan):
            check_controls([conditional_handler])

    def test_caught_failure_transfer_keeps_original_even_if_handler_fails(self):
        transfer = {"kind": "rethrow-caught-failure", "id": "transfer", "dependencies": []}
        attempt = {"kind": "try", "id": "local", "dependencies": [], "body": [self.task("original")],
                   "errorHandler": [self.task("handler"), transfer]}
        for failed_handler in (False, True):
            seen = []

            def dispatch(node, _):
                name = node["id"]
                seen.append(name)
                if name == "original" or failed_handler:
                    raise OperationFailure(name)

            self.assertEqual(("original", []), run_plan({"nodes": [attempt]}, dispatch))
            self.assertEqual(["original", "handler"], seen)
        with self.assertRaisesRegex(UnsupportedPlan, "end of its local handler"):
            check_controls([self.task("prefix"), transfer])
        with self.assertRaisesRegex(UnsupportedPlan, "end of its local handler"):
            check_controls([dict(attempt, errorHandler=[transfer, self.task("handler")])])
        with self.assertRaisesRegex(UnsupportedPlan, "Unsupported compiled node fail"):
            check_controls([dict(attempt, errorHandler=[self.task("handler"), {"kind": "fail", "detail": "error"}])])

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
