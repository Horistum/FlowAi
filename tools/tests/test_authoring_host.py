# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))
from authoring_host.contracts import (HostError, canonical, digest, loads, public_contracts,
                                      read, reservation, validate_config, verify_inventory)
from authoring_host.evaluation import corpus_cases, evaluate, summarize
from authoring_host.session import resume, revise, start
from authoring_host import operation_check, transport
from authoring_host.transport import read_capability_catalog

PEER = Path(__file__).parent / "fixtures/authoring_peer.py"


class AuthoringHostTests(unittest.TestCase):
    def test_compiler_startup_notices_do_not_mask_a_missing_or_duplicate_catalog(self):
        marker = b"===== FLOW STANDARD INTENT CATALOG =====\n"
        notice = b"[0.001s][warning][perf,memops] Cannot lock perfdata\n"
        valid = marker + b'[{"capability":"CHECKOUT"}]\n'
        with patch("authoring_host.transport.invoke") as invoke:
            def read_output(output):
                invoke.return_value = {"returncode": 0, "failure": None, "stdout": output}
                return read_capability_catalog(["compiler"], 5)
            self.assertEqual([{"capability": "CHECKOUT"}], read_output(notice + valid))
            for invalid in (notice, valid + valid, notice + valid + b"another section"):
                with self.assertRaises((ValueError, HostError)):
                    read_output(invalid)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.responses = self.root / "responses.json"
        self.counter = self.root / "counter"
        self.responses.write_text('[{"marker":"accept"}]')
        self.config = {"formatVersion": 1, "provider": {
            "id": "test-provider", "model": "test-model", "version": "test/1", "evidenceKind": "deterministic-test",
            "argv": [sys.executable, str(PEER), "provider", str(self.responses), str(self.counter)], "credentialEnv": []},
            "compiler": {"argv": [sys.executable, str(PEER), "compiler"], "commit": "a" * 40, "contracts": str(ROOT)},
            "budget": {"maxInputTokensPerCall": 100000, "maxOutputTokensPerCall": 8192, "maxTotalTokens": 324576,
                       "maxCostMicrousd": 1000000, "inputMicrousdPerMillionTokens": 1000000,
                       "outputMicrousdPerMillionTokens": 4000000, "timeoutSeconds": 3}}
        self.request = {"userText": "Verify retained backup. Do not restore.", "mode": "DRAFT", "context": {}}
        self.requirements = {"formatVersion": 1, "request": self.request, "origin": "REVIEWER_AUTHORED",
                             "confirmation": "CONFIRMED", "reviewerId": "test-reviewer", "requirements": [
                                 {"id": "forbidden", "sourceQuote": "Do not restore", "check": {
                                     "kind": "forbid-capability", "capability": "RESTORE"}}]}
        self.out = self.root / "run"

    def run_host(self, responses=None):
        if responses is not None:
            self.responses.write_text(json.dumps(responses))
        return start(self.config, canonical(self.request), canonical(self.requirements), self.out)

    def test_inventory_and_source_inspection_use_one_contract_root_or_installed_defaults(self):
        argv = ["compiler"]
        for root in (None, "/external contracts"):
            compiler = dict(argv=argv)
            if root is not None:
                compiler["contracts"] = root
            config = dict(compiler=compiler, budget=dict(timeoutSeconds=3))
            with self.subTest(root=root), patch("authoring_host.transport._compiler_list") as listing:
                listing.side_effect = [[dict(unconsumedClauses=[], partial=False)], ["DispatchLane"], []]
                transport.source_goal_coverage(argv, self.request, 3, contracts=root)
                self.assertEqual(["DispatchLane"], transport.target_ids(config))
                self.assertEqual([], transport.module_bindings(config))
                commands = [call.args[0] for call in listing.call_args_list]
                flags = ["--contracts", root] if root is not None else []
                self.assertEqual([*argv, "goal-contract", commands[0][2], "--explain", *flags], commands[0])
                self.assertEqual([*argv, "targets", "--ids", *flags], commands[1])
                self.assertEqual([*argv, "modules", "--bindings", *flags], commands[2])

    def test_configured_root_reaches_goal_and_proposal_only_on_the_compiler(self):
        with patch("authoring_host.transport.invoke", wraps=transport.invoke) as process, \
                patch("authoring_host.session.invoke", process):
            result = start(self.config, canonical(self.request), canonical(self.requirements), self.out, interactive=True)
        self.assertEqual("accepted", result["status"])
        commands = [call.args[0] for call in process.call_args_list]
        for kind in ("goal-contract", "proposal"):
            command, = [args for args in commands if kind in args]
            self.assertEqual(1, command.count("--contracts"))
            self.assertEqual(self.config["compiler"]["contracts"], command[command.index("--contracts") + 1])
        for kind in ("catalog", "provider"):
            command, = [args for args in commands if kind in args]
            self.assertNotIn("--contracts", command)

    def test_invalid_installed_target_ids_are_not_selectable(self):
        for names in (["foo", "foo"], ["  "], [" leading"], ["trailing "], ["line\nbreak"], [None]):
            with self.subTest(names=names), patch("authoring_host.transport._compiler_list", return_value=names):
                with self.assertRaisesRegex(HostError, "Invalid target inventory"):
                    transport.target_ids(self.config)

    def test_module_meanings_follow_selected_actions_without_changing_the_portable_catalog(self):
        from test_named_operations import ModuleOperationTests
        first = ModuleOperationTests.binding("ferry", "open", "READ_7", "on", "ready")
        other = ModuleOperationTests.binding("other", "open", "READ_7", "on", "ready")
        self.request["userText"] = "Use ferry.open ferry:READ_7 on=false"
        check = dict(kind="operation-at", position=1, implementation="ferry", action="open",
                     capability="ferry:READ_7", inputs={"on": False})
        rules = [dict(id="step-1", sourceQuote=self.request["userText"], check=check)]
        document = dict(formatVersion=9, request=self.request, origin="SOURCE_DECLARED",
                        confirmation="SOURCE_DEFINED", requirements=rules)
        coverage = dict(contract=dict(requirements=document), unconsumedClauses=[], partial=False)
        portable = [dict(capability="VERIFY")]
        self.responses.write_bytes(canonical([{"response": {"kind": "cannot-plan", "reason": "No candidate."}}]))
        with patch("authoring_host.transport._compiler_list", side_effect=[portable, [coverage], [first, other]]):
            start(self.config, canonical(self.request), None, self.out, interactive=True)
        payload = loads(read(self.out / "attempt-000/provider-request.json"))["input"]
        self.assertEqual([first], payload["moduleBindings"])
        self.assertEqual(portable + first["operations"], payload["capabilityCatalog"])
        self.assertEqual(portable, loads(read(self.out / "contracts.json"))["capabilityCatalog"])
        self.assertNotIn("requirements", payload)
        with patch("authoring_host.transport._compiler_list", side_effect=[portable, [coverage], [other]]):
            with self.assertRaises(HostError):
                start(self.config, canonical(self.request), None, self.root / "missing", interactive=True)
        self.assertEqual("1", self.counter.read_text())
        self.assertFalse((self.root / "missing").exists())

    def test_module_declaration_drift_blocks_paid_repair_and_saved_binding_replay(self):
        from test_named_operations import ModuleOperationTests
        action = ModuleOperationTests.binding("ferry", "open", "READ_7", "on", "ready")
        self.config["provider"]["includeModuleBindings"] = True
        self.responses.write_bytes(canonical([{"response": {"kind": "clarify", "questions": [{"question": "Which input?"}]}},
                                             {"marker": "accept"}]))
        with patch("authoring_host.session.module_bindings", return_value=[action]):
            state = start(self.config, canonical(self.request), canonical(self.requirements), self.out, interactive=True)
        decision = dict(runId=state["runId"], reviewerId="operator",
                        answers=[dict(id=state["pending"][0]["id"], answer="Input A")])
        changed = public_contracts(ROOT)
        changed["modules"]["ferry.yaml"] = "description: a changed contract"
        with patch("authoring_host.session.public_contracts", return_value=changed), self.assertRaisesRegex(HostError, "declarations changed"):
            resume(self.out, canonical(decision))
        self.assertEqual("1", self.counter.read_text())
        self.assertEqual(state, loads(read(self.out / "state.json")))
        self.assertFalse((self.out / "attempt-001").exists())

        statement = dict(uses="ferry.open", capability="ferry:READ_7")
        intent = dict(workflows=[dict(body=[dict(kind="condition", then=[statement])])])
        proposal = canonical(dict(response=dict(normalizedIntent=intent)))
        def replay(bindings):
            with patch("authoring_host.transport.module_bindings", return_value=bindings):
                operation_check._verify_module_operations(Path("/installed/flow-core"), self.out, proposal)
        replay([action])
        stale = copy.deepcopy(action)
        stale["operations"][0]["description"] = "A different meaning with the same signature"
        for inventory in ([], [stale], [dict(action, uses="ferry.close")]):
            with self.assertRaisesRegex(HostError, "binding changed"):
                replay(inventory)

    def test_qualified_replay_without_provider_binding_hints_needs_the_original_contracts(self):
        from authoring_host.session import _check_module_snapshot
        from test_named_operations import ModuleOperationTests
        binding = ModuleOperationTests.binding("ferry", "open", "READ_7", "on", "ready")
        contracts = {"modules": {"ferry.yaml": "first"}}
        self.out.mkdir()
        (self.out / "contracts.json").write_bytes(canonical(contracts))
        intent = dict(workflows=[dict(steps=[dict(uses="ferry.open", capability="ferry:READ_7")])])
        proposal = canonical(dict(response=dict(normalizedIntent=intent)))
        compiler = Path("/installed/flow-core")
        with patch("authoring_host.session.public_contracts", return_value={"modules": {}}):
            with self.assertRaisesRegex(HostError, "declarations changed"):
                _check_module_snapshot(self.config, contracts)
        with patch("authoring_host.transport.module_bindings", return_value=[binding]), \
                patch("authoring_host.operation_check.public_contracts", return_value=contracts):
            with self.assertRaisesRegex(HostError, "original module declarations"):
                operation_check._verify_module_operations(compiler, self.out, proposal)
            self.assertTrue(operation_check._verify_module_operations(compiler, self.out, proposal, contracts="/chosen"))
            with patch("authoring_host.operation_check.public_contracts", return_value={"modules": {}}):
                with self.assertRaisesRegex(HostError, "original module declarations"):
                    operation_check._verify_module_operations(compiler, self.out, proposal, contracts="/changed")

    def test_explicit_module_check_uses_only_the_chosen_installation_and_the_current_compiler(self):
        import argparse
        import io
        import shutil
        from contextlib import redirect_stdout, redirect_stderr
        from test_named_operations import ModuleOperationTests

        binding = ModuleOperationTests.binding("ferry", "open", "READ_7", "on", "ready")
        root = self.root / "authoring contracts"
        shutil.copytree(ROOT / "schemas", root / "schemas")
        (root / "modules").mkdir()
        descriptor = Path("modules/ferry.yml")
        (root / descriptor).write_text("effects: {reads: [inbox]}")
        self.config["compiler"]["contracts"] = str(root)
        self.request["userText"] = "Use ferry.open ferry:READ_7 on=false"
        step = dict(uses="ferry.open", capability="ferry:READ_7", params={"on": False})
        self.responses.write_bytes(canonical([dict(response=dict(
            normalizedIntent=dict(marker="accept", workflows=[dict(steps=[step])])))]))
        check = dict(kind="operation-at", position=1, implementation="ferry", action="open",
                     capability=step["capability"], inputs=step["params"])
        criteria = dict(formatVersion=9, request=self.request, origin="SOURCE_DECLARED", confirmation="SOURCE_DEFINED",
                        requirements=[dict(id="step-1", sourceQuote=self.request["userText"], check=check)])
        coverage = dict(contract=dict(requirements=criteria), unconsumedClauses=[], partial=False)
        with patch("authoring_host.transport._compiler_list", side_effect=[[dict(capability="VERIFY")], [coverage], [binding]]):
            state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual(state["status"], "accepted")
        root = root.rename(self.root / "different explicit root")
        current = self.root / "installed compiler"
        current.touch()
        parser = argparse.ArgumentParser()
        operation_check.add_command(parser.add_subparsers(dest="command"))
        options = ["check", "--run", str(self.out), "--contracts", str(root), "--json"]
        independent = self.root / "reviewed.json"
        independent.write_bytes(canonical(dict(criteria, confirmation="CONFIRMED", origin="REVIEWER_AUTHORED",
                                               reviewerId="separate-reviewer")))
        calls = []

        def listing(argv, *args):
            calls.append(argv)
            return [binding] if argv[1] == "modules" else [coverage]

        def compile_proposal(argv, *args):
            calls.append(argv)
            result = transport.invoke([sys.executable, str(PEER), "compiler", *argv[1:]], *args)
            path = Path(argv[argv.index("--out") + 1]) / "proposal-review.json"
            path.write_bytes(canonical(dict(loads(read(path)), artifacts=[])))
            return result

        with patch("authoring_host.transport._compiler_list", side_effect=listing), \
                patch("authoring_host.operation_check.invoke", side_effect=compile_proposal):
            for extra, mode, expected in (([], "source", ["modules", "proposal"]),
                                          (["--requirements", str(independent)], "independent", ["modules", "proposal"]),
                                          (["--forbid", "VERIFY"], "listed", ["modules", "goal-contract", "proposal"])):
                calls.clear()
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(operation_check.run(parser.parse_args(options + extra), current), 0)
                result = json.loads(output.getvalue())
                self.assertEqual(result["criteria"], mode)
                self.assertEqual(result["graphDigest"], state["attempts"][0]["review"]["graphDigest"])
                self.assertEqual([cmd[1] for cmd in calls], expected)
                for cmd in calls:
                    self.assertEqual(cmd[0], str(current))
                    self.assertEqual(cmd.count("--contracts"), 1)
                    self.assertEqual(cmd[cmd.index("--contracts") + 1], str(root))
                    self.assertNotIn("--render", cmd)
            self.assertEqual(self.counter.read_text(), "1")
            with self.assertRaisesRegex(HostError, "complete module operation check"):
                operation_check.run(parser.parse_args(options + ["--only", "--expect", "VERIFY"]), current)
            calls.clear()
            (root / descriptor).write_text("effects: {writes: [inbox]}")
            with self.assertRaisesRegex(HostError, "differs from the saved module declarations"):
                operation_check.run(parser.parse_args(options), current)
            self.assertFalse(calls)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(options + ["--placement"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["export", "--run", str(self.out), "--out", str(self.root / "artifact"), "--contracts", str(root)])

    def source_inventory(self, *targets):
        fields = {"url": "https://example.org/R.git", "branch": "Canary-9"}
        text = f"Write a bundle.spec to fetch branch {fields['branch']} from {fields['url']}."
        self.request = {"userText": text, "mode": "DRAFT", "context": {}}
        operation = dict(capability="CHECKOUT", parameters=fields)
        rules = [dict(id="checkout-scope", sourceQuote=text, check=dict(kind="sole-operation", capability="CHECKOUT"))]
        for field, value in fields.items():
            check = dict(kind="literal-parameter", selector=dict(capability="CHECKOUT", parameters={}),
                         parameter=field, expected=value, evaluationScope="EXECUTION")
            rules.append(dict(id=f"checkout-{field}", sourceQuote=value, check=check))
        document = dict(formatVersion=6, request=self.request, origin="SOURCE_DECLARED",
                        confirmation="SOURCE_DEFINED", requirements=rules)
        coverage = [dict(unconsumedClauses=[], partial=False, contract=dict(
            target=target, operation=operation, requirements=document)) for target in targets]
        return patch("authoring_host.transport._compiler_list",
                     side_effect=[[dict(capability="CHECKOUT")], *[[item] for item in coverage]])

    def test_source_only_render_keeps_the_captured_identity_without_inventing_a_cli_selection(self):
        with self.source_inventory("DispatchLane", "DispatchLane") as listing, \
                patch("authoring_host.session.invoke", wraps=transport.invoke) as dispatch:
            result = start(self.config, canonical(self.request), None, self.out, render=True)
        self.assertEqual("DispatchLane", result["target"])
        self.assertEqual("DispatchLane", loads(read(self.out / "contracts.json"))["sourceTarget"])
        for call in listing.call_args_list[1:]:
            self.assertEqual(["--explain", "--contracts", str(ROOT)], call.args[0][-3:])
        command, = [call.args[0] for call in dispatch.call_args_list if "proposal" in call.args[0]]
        self.assertIn("--render", command)
        self.assertNotIn("--target", command)
        self.assertEqual("target-blocked", result["status"])

    def test_reassigning_an_artifact_name_stops_render_before_proposal_compilation(self):
        with self.source_inventory("DispatchLane", "AnotherLane"), \
                patch("authoring_host.session.invoke", wraps=transport.invoke) as dispatch:
            result = start(self.config, canonical(self.request), None, self.out, render=True)
        self.assertEqual("provider-or-compiler-error", result["status"])
        self.assertIn("source target changed", result["attempts"][0]["diagnostic"])
        self.assertFalse(any("proposal" in call.args[0] for call in dispatch.call_args_list))

    def test_portable_preview_retains_source_identity_for_independent_export_replay(self):
        with self.source_inventory("DispatchLane", "AnotherLane") as listing:
            result = start(self.config, canonical(self.request), None, self.out, interactive=True)
            self.assertEqual("accepted", result["status"])
            self.assertIsNone(result["target"])
            args = SimpleNamespace(run=self.out, command="export", out=self.root / "artifact",
                                   expect=[], forbid=[], in_order=False, requirements=None)
            with self.assertRaisesRegex(HostError, "source target changed"):
                operation_check._saved_inputs(args, Path("/installed/flow-core"))
        command = listing.call_args_list[-1].args[0]
        self.assertEqual(["/installed/flow-core", "goal-contract"], command[:2])
        self.assertNotIn("--contracts", command)
        self.assertFalse(args.out.exists())

    def test_wire_decimal_round_trip_precedes_session_storage(self):
        for token in (b"9007199254740993.0", b"1e-800", b"1.00000000000000001"):
            with self.subTest(token=token), self.assertRaisesRegex(HostError, "lose precision"):
                loads(b'{"context":{"depth":' + token + b'}}')
        self.assertEqual([0.1, 7.0, 9_007_199_254_740_994], loads(b'[0.1,7.00,9007199254740994]'))

    def test_zero_provider_charges_keep_the_call_limit_and_reject_a_positive_rate(self):
        self.config["budget"].update(inputMicrousdPerMillionTokens=0, outputMicrousdPerMillionTokens=0,
                                     maxCostMicrousd=0, maxCalls=1)
        state = self.run_host([{"marker": "reject"}])
        self.assertEqual("budget-exhausted", state["status"])
        self.assertEqual(0, state["reservedCostMicrousd"])
        self.assertEqual("1", self.counter.read_text())
        self.config["budget"]["inputMicrousdPerMillionTokens"] = 1
        with self.assertRaises(HostError):
            validate_config(self.config)

    def test_provider_can_report_a_limitation_without_emitting_a_candidate(self):
        explanation = "The catalog has no operation that preserves this resource's retention lock."
        self.responses.write_bytes(canonical([{"response": {"kind": "cannot-plan", "reason": explanation}}]))
        state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual("provider-cannot-plan", state["status"])
        self.assertEqual(explanation, state["attempts"][0]["reason"])
        self.assertNotIn("review", state["attempts"][0])
        self.assertFalse((self.out / "attempt-000/proposal.json").exists())
        self.assertEqual("1", self.counter.read_text())

    def test_explicit_provider_receives_goals_previously_routed_to_a_packaged_reference(self):
        self.request["userText"] = ("Give me an AKS release pipeline. Reuse an existing cluster, sign the SBOM, "
                                    "and roll out only after a human approves the canary results.")
        self.responses.write_bytes(canonical([{"response": {"kind": "cannot-plan", "reason": "Missing binding."}}]))
        state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual("provider-cannot-plan", state["status"])
        self.assertEqual("1", self.counter.read_text())
        payload = loads(read(self.out / "attempt-000/provider-request.json"))
        self.assertEqual(payload["input"]["request"], self.request)
        self.assertFalse((self.out / "reference.json").exists())

    def test_invalid_dialogue_replies_do_not_reach_the_compiler(self):
        q = {"id": "owner", "question": "Which owner?"}
        for index, reply in enumerate(({"kind": "clarify", "questions": []},
                                       {"kind": "clarify", "questions": [{"question": " "}]},
                                       {"kind": "clarify", "questions": [q] * 33},
                                       {"kind": "clarify", "questions": [{**q, "id": ["x"]}]},
                                       {"kind": "clarify", "questions": [q], "normalizedIntent": {}},
                                       {"kind": "cannot-plan", "reason": "  "},
                                       {"kind": "invented", "reason": "unknown"})):
            with self.subTest(reply=reply):
                self.counter.unlink(missing_ok=True)
                folder = self.root / f"invalid-{index}"
                self.responses.write_bytes(canonical([{"response": reply}]))
                state = start(self.config, canonical(self.request), None, folder, interactive=True)
                self.assertEqual("provider-or-compiler-error", state["status"])
                self.assertEqual("provider", state["attempts"][0]["failurePhase"])
                self.assertEqual([], state["pending"])
                self.assertFalse((folder / "attempt-000/proposal.json").exists())
                self.assertEqual("1", self.counter.read_text())

    def test_overlong_unicode_dialogue_identifies_field_and_retains_original_response(self):
        long_text = "Ž" * 1001
        for field, reply, diagnostic in (
                ("reason", {"kind": "cannot-plan", "reason": long_text}, "Cannot-plan reason"),
                ("question", {"kind": "clarify", "questions": [{"question": long_text}]}, "Clarification question")):
            with self.subTest(field=field):
                self.counter.unlink(missing_ok=True)
                self.responses.write_bytes(canonical([{"response": reply}]))
                folder = self.root / field
                state = start(self.config, canonical(self.request), None, folder, interactive=True)
                self.assertEqual("provider-or-compiler-error", state["status"])
                self.assertIn(diagnostic, state["attempts"][0]["diagnostic"])
                retained = loads(read(folder / "attempt-000/provider-response.json"))
                self.assertEqual(reply, retained["result"])

    def test_question_only_turn_retains_independent_constraints_without_redisclosure(self):
        question = {"id": "owner", "question": "Who owns the backup?"}
        self.responses.write_bytes(canonical([{"response": {"kind": "clarify", "questions": [question]}},
                                             {"marker": "accept"}]))
        state = start(self.config, canonical(self.request), canonical(self.requirements), self.out, interactive=True)
        decision = {"runId": state["runId"], "reviewerId": "operator",
                    "answers": [{"id": state["pending"][0]["id"], "answer": "Operations"}]}
        state = resume(self.out, canonical(decision))
        self.assertEqual("accepted", state["status"])
        self.assertEqual("requirements-0.json", state["attempts"][1]["requirementsFile"])
        payload = loads(read(self.out / "attempt-001/provider-request.json"))["input"]
        self.assertNotIn("forbid-capability", json.dumps(payload))
        self.assertEqual([{**decision["answers"][0], "question": question["question"]}], payload["userAnswers"])

    def test_host_issues_answer_keys_independently_of_labels_and_grounds_each_reply(self):
        questions = ["Which source?", "Which target?", "Which source?", "Who approves?"]
        rows = [{"id": "userText", "question": q} for q in questions[:3]] + [{"question": questions[3]}]
        second = [{"question": q} for q in ("Who approves?", "Which target?", "What criterion?")]
        self.responses.write_bytes(canonical([{"response": {"kind": "clarify", "questions": qs}} for qs in
                                             (rows, second)] + [{"marker": "accept"}]))
        state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        first = state["pending"]
        self.assertEqual(["Which source?", "Which target?", "Who approves?"], [item["question"] for item in first])
        self.assertEqual(["1:decision-1", "1:decision-2", "1:decision-4"], [item["id"] for item in first])

        def answer(mapping):
            return resume(self.out, canonical({"runId": state["runId"], "reviewerId": "a",
                                               "answers": [{"id": q["id"], "answer": a} for q, a in mapping]}))
        resolved = list(zip(first, ("prod", "lab", "operator")))
        state = answer(reversed(resolved))
        question, = state["pending"]
        self.assertEqual({"id": "2:decision-3", "question": "What criterion?"}, question)
        with self.assertRaisesRegex(HostError, "every pending"):
            answer([(first[0], "wrong turn")])
        state = answer([(question, "readable")])
        confirmed = loads(read(self.out / "attempt-002/provider-request.json"))["input"]["userAnswers"]
        self.assertEqual({"Which source?": "prod", "Which target?": "lab", "Who approves?": "operator",
                          "What criterion?": "readable"}, {a["question"]: a["answer"] for a in confirmed})
        self.assertEqual(len(state["attempts"]), 3)

    def test_repeat_of_only_resolved_decisions_gets_one_budgeted_repair(self):
        q = {"kind": "clarify", "questions": [{"question": "Which vault?"}]}
        self.responses.write_bytes(canonical([{"response": q}, {"response": q}, {"response": q}]))
        state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        answers = {"runId": state["runId"], "reviewerId": "operator",
                   "answers": [{"id": state["pending"][0]["id"], "answer": "vault-one"}]}
        state = resume(self.out, canonical(answers))
        self.assertIn(state["status"], ("budget-exhausted", "repair-limit"))
        self.assertEqual(1, state["repairCount"])
        self.assertEqual([], state["pending"])
        self.assertEqual("answered-questions-repeated", state["attempts"][1]["status"])
        inputs = loads(read(self.out / "attempt-002/provider-request.json"))["input"]
        self.assertEqual("vault-one", inputs["userAnswers"][0]["answer"])
        self.assertIn("already have answers", inputs["compilerFeedback"]["dialogue"])

    def test_quoting_the_whole_request_as_a_question_uses_a_bounded_repair(self):
        goal = self.request["userText"]
        echo = {"response": {"kind": "clarify", "questions": [{"question": goal.replace(" ", "\n")}]}}
        next_question = "Which vault holds the retained backup?"
        self.responses.write_bytes(canonical([echo, {"response": {"kind": "clarify", "questions": [
            {"question": next_question}]}}]))
        state = start(self.config, canonical(self.request), canonical(self.requirements), self.out, interactive=True)
        self.assertEqual("awaiting-user", state["status"])
        self.assertEqual("goal-repeated-as-question", state["attempts"][0]["status"])
        self.assertEqual([{"id": "2:decision-1", "question": next_question}], state["pending"])
        self.assertEqual((1, 0), (state["repairCount"], state["clarificationCount"]))
        payload = loads(read(self.out / "attempt-001/provider-request.json"))
        self.assertIn("specific missing decision", payload["input"]["compilerFeedback"]["dialogue"])
        self.assertNotIn("test-reviewer", json.dumps(payload))

    def test_mixed_echo_and_real_decision_replays_only_the_answerable_question(self):
        question = "Which backup in the request is retained?"
        self.responses.write_bytes(canonical([{"response": {"kind": "clarify", "questions": [
            {"question": self.request["userText"]}, {"question": question}]}}, {"marker": "accept"}]))
        state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual([{"id": "1:decision-2", "question": question}], state["pending"])
        packet = {"runId": state["runId"], "reviewerId": "operator",
                  "answers": [{"id": "1:decision-2", "answer": "north-vault"}]}
        state = resume(self.out, canonical(packet))
        self.assertEqual("plan-ready-for-review", state["status"])
        self.assertEqual(0, state["repairCount"])
        self.assertEqual(question, state["answers"][0]["question"])

    def test_captured_v1_direct_questions_resume_with_their_original_keys(self):
        question = {"id": "operator", "question": "Who approves?"}
        self.responses.write_bytes(canonical([{"response": {"kind": "clarify", "questions": [question]}},
                                             {"marker": "accept"}]))
        with patch("authoring_host.dialogue.VERSION", "goal-dialogue/1"):
            state = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual("1:operator", state["pending"][0]["id"])
        decision = {"runId": state["runId"], "reviewerId": "owner",
                    "answers": [{"id": "1:operator", "answer": "night shift"}]}
        state = resume(self.out, canonical(decision))
        self.assertEqual("night shift", state["answers"][0]["answer"])

    def test_invalid_original_context_stops_before_spending_quota(self):
        for context in ({"knownSystems": {"archive": 42}}, {"unknownField": "archive"}):
            with self.subTest(context=context), self.assertRaises(HostError):
                start(self.config, canonical({**self.request, "context": context}), None, self.out, interactive=True)
        self.assertFalse(self.counter.exists())
        self.assertFalse(self.out.exists())

    def test_version_two_requirements_remain_independent_and_captured(self):
        self.requirements["formatVersion"] = 2
        self.requirements["requirements"][0]["check"] = {
            "kind": "capability-count", "selector": {"capability": "RESTORE", "parameters": {"subject": "production"}},
            "minimum": 0, "maximum": 0}
        state = self.run_host()
        self.assertEqual("accepted", state["status"])
        self.assertEqual(self.requirements, loads(read(self.out / "requirements-0.json")))
        prompt = loads(read(self.out / "attempt-000/provider-request.json"))
        self.assertNotIn("production", json.dumps(prompt))
        verify_inventory(self.out, state)

    def test_complete_repair_uses_compiler_feedback_and_never_the_oracle(self):
        state = self.run_host([{"marker": "reject"}, {"marker": "accept"}])
        self.assertEqual("accepted", state["status"])
        self.assertEqual(1, state["repairCount"])
        self.assertEqual(2, len(state["attempts"]))
        verify_inventory(self.out, state)
        first, second = [json.loads((self.out / a["directory"] / "provider-request.json").read_bytes())
                         for a in state["attempts"]]
        self.assertNotEqual(first["effect_id"], second["effect_id"])
        self.assertEqual(self.request, second["input"]["request"])
        self.assertEqual("reject", second["input"]["previousResponse"]["normalizedIntent"]["marker"])
        self.assertEqual("TEST_COMPILER_REJECTION", second["input"]["compilerFeedback"]["diagnostics"][0]["code"])
        self.assertNotIn("test-reviewer", json.dumps(second))
        self.assertNotIn("forbidden", json.dumps(second["input"]["compilerFeedback"]))
        self.assertNotIn("requestFidelity", second["input"]["compilerFeedback"])
        self.assertEqual(2 * reservation(validate_config(self.config))[0], state["reservedTokens"])

    def test_repeated_proposal_stops_and_retains_complete_replacement(self):
        state = self.run_host([{"marker": "reject"}])
        self.assertEqual("unchanged-proposal", state["status"])
        self.assertEqual(2, len(state["attempts"]))
        self.assertTrue((self.out / "attempt-001/proposal.json").is_file())

    def test_caller_owned_request_errors_stop_without_spending_a_repair(self):
        for index, field in enumerate(("$.request", "$.request.mode", "$.request.context.target")):
            with self.subTest(field=field):
                self.out = self.root / str(index)
                self.counter.unlink(missing_ok=True)
                state = self.run_host([{"marker": "input-error", "field": field}, {"marker": "accept"}])
                self.assertEqual("caller-input-error", state["status"])
                self.assertEqual(0, state["repairCount"])
                self.assertEqual(1, len(state["attempts"]))
                self.assertEqual("1", self.counter.read_text())
                verify_inventory(self.out, state)

    def test_candidate_input_errors_remain_repairable(self):
        for index, field in enumerate(("$.response.normalizedIntent", "$.requestSomething")):
            with self.subTest(field=field):
                self.out = self.root / str(index)
                self.counter.unlink(missing_ok=True)
                state = self.run_host([{"marker": "input-error", "field": field}, {"marker": "accept"}])
                self.assertEqual("accepted", state["status"])
                self.assertEqual(1, state["repairCount"])
                self.assertEqual("2", self.counter.read_text())

    def test_repair_limit_is_independent_of_total_call_limit(self):
        self.config["budget"].update(maxRepairs=1, maxCalls=10, maxTotalTokens=1_000_000)
        state = self.run_host([{"marker": "reject"}, {"marker": "reject-again"}, {"marker": "accept"}])
        self.assertEqual("repair-limit", state["status"])
        self.assertEqual("2", self.counter.read_text())

    def test_token_cost_and_call_caps_each_prevent_a_second_dispatch(self):
        for bound, value in (("maxTotalTokens", 108192), ("maxCostMicrousd", 132768), ("maxCalls", 1)):
            with self.subTest(bound=bound):
                self.out = self.root / bound
                self.config["budget"].update(maxTotalTokens=324576, maxCostMicrousd=1_000_000, maxCalls=3)
                self.config["budget"][bound] = value
                state = self.run_host([{"marker": "reject"}, {"marker": "accept"}])
                self.assertEqual("budget-exhausted", state["status"])
                self.assertEqual(1, len(state["attempts"]))
                self.counter.unlink()

    def test_budget_reservation_precedes_dispatch_and_interruption_never_replays(self):
        from authoring_host.session import invoke as real_invoke
        def interrupted(argv, data, timeout, env):
            if argv[-1] == "catalog":
                return real_invoke(argv, data, timeout, env)
            state = json.loads((self.out / "state.json").read_bytes())
            self.assertEqual("dispatched", state["status"])
            self.assertEqual(108192, state["reservedTokens"])
            raise KeyboardInterrupt()
        with patch("authoring_host.session.invoke", interrupted), self.assertRaises(KeyboardInterrupt):
            self.run_host()
        with self.assertRaisesRegex(HostError, "interrupted"):
            resume(self.out, b"{}", canonical(self.requirements))
        self.assertFalse(self.counter.exists())

    def test_timeout_malformed_output_and_process_errors_do_not_retry(self):
        self.config["budget"]["timeoutSeconds"] = 1
        for response in ("hang", "invalid", "large", "fail"):
            with self.subTest(response=response):
                self.out = self.root / response
                state = self.run_host([response])
                self.assertIn(state["status"], ("provider-error", "provider-or-compiler-error"))
                if response == "fail":
                    self.assertEqual(9, state["attempts"][0]["providerReturnCode"])
                else:
                    self.assertNotIn("providerReturnCode", state["attempts"][0])
                self.assertEqual(1, len(state["attempts"]))
                self.assertEqual(108192, state["reservedTokens"])

    def test_identity_and_token_usage_violations_fail_closed(self):
        for index, response in enumerate((
                {"marker": "accept", "provider": {"id": "other", "model": "test-model", "request_id": "x"}},
                {"marker": "accept", "usage": {"input_tokens": True}},
                {"marker": "accept", "usage": {"input_tokens": 10, "cached_input_tokens": 11}},
                {"marker": "accept", "usage": {"output_tokens": 8193}})):
            self.out = self.root / str(index)
            state = self.run_host([response])
            self.assertIn(state["status"], ("provider-or-compiler-error", "provider-budget-overrun"))
            self.assertEqual(1, len(state["attempts"]))

    def test_unknown_usage_keeps_full_reservation_and_is_not_zero_cost(self):
        state = self.run_host([{"marker": "accept", "usage": {}}])
        self.assertEqual("accepted", state["status"])
        self.assertNotIn("estimatedCostMicrousd", state["attempts"][0])
        self.assertEqual(132768, state["reservedCostMicrousd"])

    def test_credentials_are_isolated_and_json_escaped_echo_is_redacted(self):
        self.config["provider"]["credentialEnv"] = ["TEST_API_KEY"]
        with patch.dict(os.environ, {"TEST_API_KEY": "known-private-value", "UNRELATED_API_KEY": "must-not-inherit"}):
            state = self.run_host(["environment"])
            self.assertEqual("accepted", state["status"])
            self.out = self.root / "leak"
            state = self.run_host(["leak"])
            self.assertTrue(state["attempts"][0]["redacted"])
            self.assertEqual("provider-error", state["status"])
            retained = (self.out / "attempt-000/provider-response.json").read_bytes()
            self.assertNotIn(b"known-private-value", retained)
            self.assertEqual(digest(retained), state["attempts"][0]["responseSha256"])
            self.request["userText"] = "known-private-value"
            self.out = self.root / "secret-input"
            with self.assertRaisesRegex(HostError, "credential"):
                self.run_host()
            self.assertFalse(self.out.exists())

    def test_fidelity_violation_is_a_stop_not_oracle_guided_repair(self):
        state = self.run_host([{"marker": "violate"}, {"marker": "accept"}])
        self.assertEqual("fidelity-violation", state["status"])
        self.assertEqual(1, len(state["attempts"]))

    def test_public_revision_can_clarify_and_check_a_previously_unassessed_goal(self):
        self.config["compiler"]["argv"][-1] = "compiler-with-graph"
        question = "Which vault owns this backup?"
        self.responses.write_bytes(canonical([{"marker": "first"}, {"response": {"kind": "clarify", "questions": [
            {"question": question}]}}, {"marker": "corrected"}]))
        first = start(self.config, canonical(self.request), None, self.out, interactive=True)
        self.assertEqual("plan-ready-for-review", first["status"])
        original = read(self.out / "attempt-000/proposal.json")
        note = "Bind verification to the backup returned by this run."
        state = revise(self.out, "revision-reviewer", note, canonical(self.requirements),
                       graph_digest=first["attempts"][0]["review"]["graphDigest"])
        self.assertEqual("awaiting-user", state["status"])
        self.assertEqual(1, state["repairCount"])
        packet = loads(read(self.out / state["reviewerRevisions"][0]))
        self.assertEqual((digest(original), "revision-reviewer", note),
                         (packet["proposalSha256"], packet["reviewerId"], packet["feedback"]))
        answers = {"runId": state["runId"], "reviewerId": "operator", "answers": [
            {"id": state["pending"][0]["id"], "answer": "north-vault"}]}
        state = resume(self.out, canonical(answers))
        self.assertEqual("accepted", state["status"])
        for turn in (1, 2):
            payload = loads(read(self.out / f"attempt-{turn:03d}/provider-request.json"))
            self.assertIsNone(payload["input"]["compilerFeedback"])
            self.assertEqual(note, payload["input"]["userAnswers"][0]["answer"])
            self.assertEqual(self.request, payload["input"]["request"])
            self.assertEqual(loads(original)["response"], payload["input"]["previousResponse"])
            for private in ("revision-reviewer", "test-reviewer", '"forbidden"'):
                self.assertNotIn(private, json.dumps(payload))
        self.assertEqual("north-vault", payload["input"]["userAnswers"][1]["answer"])
        self.assertEqual(original, read(self.out / "attempt-000/proposal.json"))
        self.assertEqual(canonical(self.requirements), read(self.out / state["requirementsFile"]))
        self.assertEqual(3, len(state["attempts"]))
        verify_inventory(self.out, state)

    def test_revising_a_failed_check_preserves_private_criteria_budget_and_original_graph(self):
        self.config["compiler"]["argv"][-1] = "compiler-with-graph"
        self.config["budget"]["maxRepairs"] = 1
        self.responses.write_bytes(canonical([{"marker": "violate"}, {"marker": "accept"}]))
        first = start(self.config, canonical(self.request), canonical(self.requirements), self.out, interactive=True)
        self.assertEqual("fidelity-violation", first["status"])
        snapshot = read(self.out / "state.json")
        changed = copy.deepcopy(self.requirements)
        changed["requirements"][0]["check"]["capability"] = "OTHER"
        for arguments, error in (({"graph_digest": "outdated"}, "selected for revision"),
                                 ({"requirements_data": canonical(changed)}, "retained by this session")):
            with self.subTest(arguments=arguments), self.assertRaisesRegex(HostError, error):
                revise(self.out, "reviewer", "Correct the operation.", **arguments)
            self.assertEqual(snapshot, read(self.out / "state.json"))
            self.assertEqual("1", self.counter.read_text())
        state = revise(self.out, "reviewer", "Correct the operation.")
        self.assertEqual("accepted", state["status"])
        self.assertEqual("requirements-0.json", state["attempts"][-1]["requirementsFile"])
        prompt = loads(read(self.out / "attempt-001/provider-request.json"))
        self.assertIsNone(prompt["input"]["compilerFeedback"])
        snapshot = read(self.out / "state.json")
        with self.assertRaisesRegex(HostError, "repair-limit"):
            revise(self.out, "reviewer", "Try again.")
        self.assertEqual(snapshot, read(self.out / "state.json"))
        self.assertEqual("2", self.counter.read_text())

    def test_changed_report_with_unchanged_graph_leaves_requested_revision_unresolved(self):
        self.config["compiler"]["argv"][-1] = "compiler-with-graph"
        old = {"normalizedIntent": {"marker": "same"}, "report": {"explanation": "original"}}
        self.responses.write_bytes(canonical([{"response": old}, {"response": {**old, "report": {"explanation": "revised"}}}]))
        start(self.config, canonical(self.request), None, self.out, interactive=True)
        state = revise(self.out, "operator", "Make the verification consume the returned artifact.")
        self.assertEqual("revision-unchanged", state["status"])
        self.assertEqual("2", self.counter.read_text())
        self.assertIsNone(state["requirementsFile"])
        self.assertEqual("unassessed", state["attempts"][-1]["review"]["requestFidelity"])

    def test_interrupted_revision_is_reserved_once_and_is_never_replayed(self):
        start(self.config, canonical(self.request), None, self.out, interactive=True)
        with patch("authoring_host.session.invoke", side_effect=KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt):
            revise(self.out, "operator", "Use the artifact returned in this run.")
        state = loads(read(self.out / "state.json"))
        self.assertEqual("dispatched", state["status"])
        self.assertEqual((2, 1), (len(state["attempts"]), state["repairCount"]))
        self.assertEqual(2 * reservation(validate_config(self.config))[0], state["reservedTokens"])
        with self.assertRaisesRegex(HostError, "completed goal draft"):
            revise(self.out, "operator", "Use the artifact returned in this run.")
        self.assertEqual("1", self.counter.read_text())
        verify_inventory(self.out, state)

    def test_revision_recovers_preparation_before_and_after_its_checkpoint(self):
        self.config["compiler"]["argv"][-1] = "compiler-with-graph"
        from authoring_host.session import checkpoint as original_checkpoint
        for interrupted in ("ready-to-revise", "dispatched"):
            with self.subTest(interrupted=interrupted):
                self.out = self.root / interrupted
                self.counter.unlink(missing_ok=True)
                self.responses.write_bytes(canonical([{"marker": "first"}, {"marker": "corrected"}]))
                start(self.config, canonical(self.request), None, self.out, interactive=True)
                def interrupt_checkpoint(root, state):
                    if state["status"] == interrupted:
                        raise KeyboardInterrupt()
                    original_checkpoint(root, state)
                with patch("authoring_host.session.checkpoint", interrupt_checkpoint), self.assertRaises(KeyboardInterrupt):
                    revise(self.out, "operator", "Correct the graph.", canonical(self.requirements))
                self.assertEqual("1", self.counter.read_text())
                if interrupted == "dispatched":
                    with self.assertRaisesRegex(HostError, "same feedback"):
                        revise(self.out, "operator", "Different correction.")
                state = revise(self.out, "operator", "Correct the graph.", canonical(self.requirements))
                self.assertEqual("accepted", state["status"])
                self.assertEqual("2", self.counter.read_text())
                self.assertEqual((1, 1), (len(state["reviewerRevisions"]), state["repairCount"]))
                verify_inventory(self.out, state)

    def test_success_exit_cannot_substitute_for_semantic_and_fidelity_acceptance(self):
        state = self.run_host([{"marker": "false-success"}])
        self.assertEqual("compiler-error", state["status"])
        self.assertEqual(1, len(state["attempts"]))

    def test_unsupported_original_request_stops_even_if_candidate_is_invalid(self):
        self.requirements["requirements"][0]["check"] = {"kind": "unsupported", "blocker": "EXTERNAL_ATOMICITY"}
        state = self.run_host([{"marker": "reject"}, {"marker": "accept"}])
        self.assertEqual("representability-blocker", state["status"])
        self.assertEqual(1, len(state["attempts"]))

    def test_target_review_is_not_a_user_clarification(self):
        state = start(self.config, canonical(self.request), canonical(self.requirements), self.out,
                      target="jenkins", render=True)
        self.assertEqual("target-blocked", state["status"])
        self.assertEqual([], state["pending"])

    def test_clarification_requires_explicit_answer_and_confirmed_requirements(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        self.assertEqual("awaiting-user", state["status"])
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed; retain the original prohibition."} for p in state["pending"]]}
        with self.assertRaisesRegex(HostError, "caller-confirmed"):
            resume(self.out, canonical(answers), canonical(self.requirements))
        self.assertEqual("1", self.counter.read_text())
        self.requirements.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        state = resume(self.out, canonical(answers), canonical(self.requirements))
        self.assertEqual("accepted", state["status"])
        self.assertEqual(1, state["clarificationCount"])
        self.assertEqual(0, state["repairCount"])
        request = loads((self.out / "attempt-001/provider-request.json").read_bytes())
        self.assertEqual(answers["answers"], request["input"]["userAnswers"])
        self.assertEqual(self.request, request["input"]["request"])
        verify_inventory(self.out, state)

    def test_modified_evidence_and_stale_answers_cannot_resume(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        answers = {"runId": "wrong", "reviewerId": "r", "answers": []}
        with self.assertRaisesRegex(HostError, "another run"):
            resume(self.out, canonical(answers), canonical(self.requirements))
        (self.out / "request.json").write_bytes(b'{}')
        with self.assertRaisesRegex(HostError, "changed"):
            resume(self.out, canonical(answers), canonical(self.requirements))

    def test_snapshot_mutation_during_provider_call_cannot_change_the_oracle(self):
        from authoring_host.session import invoke as real_invoke
        def changed(argv, data, timeout, env):
            result = real_invoke(argv, data, timeout, env)
            (self.out / "requirements-0.json").write_bytes(b'{}')
            return result
        with patch("authoring_host.session.invoke", changed):
            state = self.run_host()
        self.assertEqual("provider-or-compiler-error", state["status"])
        self.assertEqual("Retained evidence changed", state["attempts"][0]["diagnostic"])
        self.assertNotIn("review", state["attempts"][0])

    def test_resume_preserves_captured_prompt_and_accumulates_reservations(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        self.requirements.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        with patch("authoring_host.session.INSTRUCTIONS", "A different future prompt"):
            resumed = resume(self.out, canonical(answers), canonical(self.requirements))
        self.assertEqual("accepted", resumed["status"])
        first = loads((self.out / "attempt-000/provider-request.json").read_bytes())
        second = loads((self.out / "attempt-001/provider-request.json").read_bytes())
        self.assertEqual(first["instructions"], second["instructions"])
        self.assertEqual(216384, resumed["reservedTokens"])

    def test_corrupted_reservation_counter_cannot_authorize_more_calls(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        state["reservedTokens"] = 0
        (self.out / "state.json").write_bytes(canonical(state))
        self.requirements.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        with self.assertRaisesRegex(HostError, "ledger"):
            resume(self.out, canonical(answers), canonical(self.requirements))
        self.assertEqual("1", self.counter.read_text())

    def test_simultaneous_resume_cannot_dispatch_a_second_call(self):
        import fcntl
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        self.run_host()
        with (self.out / "lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                resume(self.out, b'{}', canonical(self.requirements))
        self.assertEqual("1", self.counter.read_text())

    def test_invalid_configuration_and_json_are_rejected(self):
        for field, value in (("maxCalls", True), ("maxRepairs", 11), ("maxTotalTokens", 1), ("timeoutSeconds", 0)):
            config = copy.deepcopy(self.config)
            config["budget"][field] = value
            with self.subTest(field=field), self.assertRaises(HostError):
                validate_config(config)
        for data in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'{} {}', b'[' * 70 + b'0' + b']' * 70):
            with self.assertRaises(HostError):
                loads(data)
        self.config["provider"]["credentialEnv"] = ["PYTHON_TOKEN"]
        with self.assertRaises(HostError):
            validate_config(self.config)

    def test_output_schema_resolves_nested_intent_references_without_repo_paths(self):
        schema = public_contracts(ROOT)["outputSchema"]
        authored = loads(read(ROOT / "schemas/ai-proposal.schema.json"))
        names = [alt["$ref"] for alt in authored["properties"]["response"]["properties"]["normalizedIntent"]["oneOf"]]
        self.assertEqual([{"$ref": "#/$defs/" + name} for name in names],
                         schema["properties"]["normalizedIntent"]["oneOf"])
        self.assertEqual(set(names), set(schema["$defs"]))
        def resolve_refs(node):
            if isinstance(node, dict):
                if "$ref" in node:
                    target = schema
                    for segment in node["$ref"].removeprefix("#/").split("/"):
                        target = target[segment]
                    self.assertIsInstance(target, dict)
                for value in node.values():
                    resolve_refs(value)
            elif isinstance(node, list):
                for value in node:
                    resolve_refs(value)
        resolve_refs(schema)

    def test_provider_uses_only_intent_versions_declared_by_the_public_contract(self):
        schemas = self.root / "schemas"
        schemas.mkdir()
        (self.root / "modules").mkdir()
        (self.root / "modules/example.yaml").write_text("example")
        proposal = loads(read(ROOT / "schemas/ai-proposal.schema.json"))
        choice = proposal["properties"]["response"]["properties"]["normalizedIntent"]
        choice["oneOf"] = [{"$ref": "objects.json"}]
        (schemas / "ai-proposal.schema.json").write_bytes(canonical(proposal))
        (schemas / "objects.json").write_bytes(canonical({
            "properties": {"intentVersion": {"const": "test-version"}, "object": {"$ref": "#/$defs/resource"}},
            "$defs": {"resource": {"type": "string"}}}))
        contracts = public_contracts(self.root)
        self.assertEqual(["test-version"], contracts["intentVersions"])
        self.assertEqual({"objects.json"}, set(contracts["outputSchema"]["$defs"]))
        embedded = contracts["outputSchema"]["$defs"]["objects.json"]
        self.assertEqual("#/$defs/objects.json/$defs/resource", embedded["properties"]["object"]["$ref"])

    def test_conditional_requirements_survive_resume_without_candidate_oracle_access(self):
        self.requirements.update(formatVersion=3, confirmation="PROVISIONAL", reviewerId=None)
        check = {"kind": "on-path", "scope": [{"predicate": "window", "positive": True}],
                 "check": {"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1}}
        self.requirements["requirements"][0]["check"] = check
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        revised = copy.deepcopy(self.requirements)
        revised.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        before = read(self.out / "state.json")
        calls = self.counter.read_bytes()
        for mutation in (lambda c: c["scope"][0].update(positive=False),
                         lambda c: c["check"].update(minimum=0)):
            bad = copy.deepcopy(revised)
            mutation(bad["requirements"][0]["check"])
            with self.assertRaisesRegex(HostError, "established requirements"):
                resume(self.out, canonical(answers), canonical(bad))
            self.assertEqual(before, read(self.out / "state.json"))
            self.assertEqual(calls, self.counter.read_bytes())
        resumed = resume(self.out, canonical(answers), canonical(revised))
        self.assertEqual("accepted", resumed["status"])

    def test_frozen_corpus_integrity_and_suite_cost_cap_precede_dispatch(self):
        cases = corpus_cases(ROOT / "conformance/authoring/corpus.json")
        self.assertEqual(12, len(cases))
        self.assertEqual(6, sum(c[0]["split"] == "held-out" for c in cases))
        with self.assertRaisesRegex(HostError, "Suite budget"):
            evaluate(self.config, ROOT / "conformance/authoring/corpus.json", self.root / "suite",
                     target="jenkins", max_cost_microusd=1)
        self.assertFalse(self.counter.exists())

    def test_recovery_obligations_cannot_be_weakened_during_clarification(self):
        self.requirements.update(formatVersion=4, confirmation="PROVISIONAL", reviewerId=None)
        self.requirements["requirements"][0]["check"] = {
            "kind": "failure-region", "protected": [{"capability": "PROVISION"}],
            "handler": [{"capability": "NOTIFY"}], "disposition": "PROPAGATE"}
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        revised = copy.deepcopy(self.requirements)
        revised.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        before, calls = read(self.out / "state.json"), self.counter.read_bytes()
        for mutate in (lambda c: c.update(disposition="RECOVER"), lambda c: c.update(handler=[])):
            weakened = copy.deepcopy(revised)
            mutate(weakened["requirements"][0]["check"])
            with self.assertRaisesRegex(HostError, "established requirements"):
                resume(self.out, canonical(answers), canonical(weakened))
            self.assertEqual(before, read(self.out / "state.json"))
            self.assertEqual(calls, self.counter.read_bytes())
        self.assertEqual("accepted", resume(self.out, canonical(answers), canonical(revised))["status"])

    def test_evaluation_stops_on_transport_error_and_never_claims_live_completion(self):
        self.responses.write_text('["fail"]')
        value = evaluate(self.config, ROOT / "conformance/authoring/corpus.json", self.root / "suite",
                         target="jenkins", max_cost_microusd=36_000_000)
        self.assertEqual(1, value["completedRuns"])
        self.assertEqual(36, value["expectedRuns"])
        self.assertFalse(value["milestoneComplete"])
        self.assertEqual("deterministic-test", value["evidenceKind"])
        self.assertFalse(value["runs"][0]["costComplete"])
        run_state = self.root / "suite" / value["runs"][0]["directory"] / "state.json"
        run_state.write_bytes(b"{}")
        with self.assertRaisesRegex(HostError, "run changed"):
            summarize(self.root / "suite")

    def test_changed_public_catalog_stops_evaluation_before_another_paid_dispatch(self):
        with patch("authoring_host.session.capability_catalog", side_effect=[
                [{"capability": "VERIFY"}], [{"capability": "DIFFERENT"}]]):
            with self.assertRaisesRegex(HostError, "inputs changed before dispatch"):
                evaluate(self.config, ROOT / "conformance/authoring/corpus.json", self.root / "suite",
                         target="jenkins", max_cost_microusd=36_000_000)
        self.assertEqual("1", self.counter.read_text())
        manifest = loads(read(self.root / "suite/state.json"))
        self.assertEqual(1, len(manifest["runs"]))

    def test_evaluation_stops_after_caller_input_error(self):
        self.responses.write_text(json.dumps([{"marker": "input-error", "field": "$.request.context.target"}]))
        value = evaluate(self.config, ROOT / "conformance/authoring/corpus.json", self.root / "suite",
                         target="unknown", max_cost_microusd=36_000_000)
        self.assertEqual(1, value["completedRuns"])
        self.assertEqual("caller-input-error", value["runs"][0]["status"])
        self.assertEqual("1", self.counter.read_text())
        self.assertFalse(value["milestoneComplete"])

    def test_clarification_cannot_remove_replace_or_rename_established_requirements(self):
        self.requirements["requirements"].append({
            "id": "verify", "sourceQuote": "Verify retained backup", "check": {
                "kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1}})
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirm the original constraints."} for p in state["pending"]]}
        confirmed = copy.deepcopy(self.requirements)
        confirmed.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        mutations = []
        removed = copy.deepcopy(confirmed)
        removed["requirements"].pop(0)
        mutations.append(removed)
        for field, value in (("id", "renamed"), ("sourceQuote", "Verify retained backup"),
                             ("check", {"kind": "forbid-capability", "capability": "BUILD"})):
            changed = copy.deepcopy(confirmed)
            changed["requirements"][0][field] = value
            mutations.append(changed)
        duplicate = copy.deepcopy(confirmed)
        duplicate["requirements"].append(copy.deepcopy(duplicate["requirements"][0]))
        mutations.append(duplicate)
        before = read(self.out / "state.json")
        paths = {str(p.relative_to(self.out)) for p in self.out.rglob("*")}
        for index, changed in enumerate(mutations):
            with self.subTest(mutation=index), self.assertRaises(HostError):
                resume(self.out, canonical(answers), canonical(changed))
            self.assertEqual(before, read(self.out / "state.json"))
            self.assertEqual(paths, {str(p.relative_to(self.out)) for p in self.out.rglob("*")})
            self.assertEqual("1", self.counter.read_text())
            verify_inventory(self.out, state)
        resumed = resume(self.out, canonical(answers), canonical(confirmed))
        self.assertEqual("accepted", resumed["status"])
        self.assertEqual(1, resumed["clarificationCount"])
        self.assertEqual("2", self.counter.read_text())

    def test_clarification_preserves_complete_nested_checks_and_json_value_types(self):
        pairs = [
            ({"kind": "forbid-effect", "domain": "STATE_RECOVERY", "operation": "DELETE"},
             {"kind": "forbid-effect", "domain": "STATE_RECOVERY", "operation": "READ"}),
            ({"kind": "require-effect", "selector": {"capability": "VERIFY"},
              "domain": "STATE_RECOVERY", "operation": "READ", "resource": "backup"},
             {"kind": "require-effect", "selector": {"capability": "VERIFY"},
              "domain": "STATE_RECOVERY", "operation": "READ", "resource": "different"}),
            ({"kind": "literal-parameter", "selector": {"capability": "VERIFY"},
              "parameter": "resource", "expected": "backup"},
             {"kind": "literal-parameter", "selector": {"capability": "VERIFY"},
              "parameter": "resource", "expected": "different"}),
            ({"kind": "before", "before": {"capability": "APPROVE"}, "after": {"capability": "DEPLOY"}},
             {"kind": "before", "before": {"capability": "DEPLOY"}, "after": {"capability": "APPROVE"}}),
            ({"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1},
             {"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": True}),
            ({"kind": "capability-count", "selector": {"capability": "VERIFY"}, "maximum": 1},
             {"kind": "capability-count", "selector": {"capability": "VERIFY"}}),
        ]
        for index, (original, replacement) in enumerate(pairs):
            with self.subTest(check=original["kind"], index=index):
                self.out = self.root / str(index)
                self.counter.unlink(missing_ok=True)
                self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
                self.requirements["requirements"] = [{"id": "constraint", "sourceQuote": "Verify retained backup",
                                                     "check": original}]
                state = self.run_host()
                answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
                    {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
                revised = copy.deepcopy(self.requirements)
                revised.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
                revised["requirements"][0]["check"] = replacement
                before = read(self.out / "state.json")
                with self.assertRaisesRegex(HostError, "established requirements"):
                    resume(self.out, canonical(answers), canonical(revised))
                self.assertEqual(before, read(self.out / "state.json"))
                self.assertEqual("1", self.counter.read_text())

    def test_clarification_can_add_and_reorder_constraints_and_resolve_questions(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        self.requirements["requirements"].append({
            "id": "resource", "sourceQuote": "retained backup",
            "check": {"kind": "clarification", "question": "Which backup resource?"}})
        state = self.run_host()
        self.assertIn("requirement-resource", {p["id"] for p in state["pending"]})
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Use backup-2026; retain all existing constraints."} for p in state["pending"]]}
        confirmed = copy.deepcopy(self.requirements)
        confirmed.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        confirmed["requirements"][1]["check"] = {
            "kind": "literal-parameter", "selector": {"capability": "VERIFY"},
            "parameter": "resource", "expected": "backup-2026"}
        confirmed["requirements"].append({
            "id": "verify", "sourceQuote": "Verify retained backup",
            "check": {"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1}})
        confirmed["requirements"].reverse()
        state = resume(self.out, canonical(answers), canonical(confirmed))
        self.assertEqual("accepted", state["status"])
        self.assertEqual(confirmed, loads(read(self.out / state["requirementsFile"])))
        self.assertEqual("2", self.counter.read_text())
        payload = loads(read(self.out / "attempt-001/provider-request.json"))
        self.assertNotIn("forbid-capability", json.dumps(payload))
        self.assertEqual(answers["answers"], payload["input"]["userAnswers"])
        verify_inventory(self.out, state)

    def test_clarification_can_remove_answered_question_with_remaining_constraints(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        self.requirements["requirements"].append({
            "id": "question", "sourceQuote": "retained backup",
            "check": {"kind": "clarification", "question": "Confirm the backup selection."}})
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        self.requirements["requirements"].pop()
        self.requirements.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        state = resume(self.out, canonical(answers), canonical(self.requirements))
        self.assertEqual("accepted", state["status"])
        self.assertEqual("2", self.counter.read_text())

    def test_requirement_identities_are_unambiguous_before_any_provider_dispatch(self):
        original = copy.deepcopy(self.requirements)
        for index, identity in enumerate((None, "", [], "forbidden")):
            with self.subTest(identity=identity):
                self.out = self.root / str(index)
                self.requirements = copy.deepcopy(original)
                self.requirements["requirements"].append({
                    "id": identity, "sourceQuote": "Verify retained backup",
                    "check": {"kind": "forbid-capability", "capability": "BUILD"}})
                with self.assertRaises(HostError):
                    self.run_host()
                self.assertFalse(self.counter.exists())
                self.assertFalse(self.out.exists())

    def test_new_constraints_remain_protected_in_later_clarification_rounds(self):
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        question = {"response": {"normalizedIntent": {"marker": "accept"}, "report": {
            "openQuestions": [{"severity": "REQUIRED", "question": "Confirm retention of these requirements."}]}}}
        state = self.run_host([{"marker": "accept"}, question, {"marker": "accept"}])
        def answers_for(current):
            return canonical({"runId": current["runId"], "reviewerId": "test-reviewer", "answers": [
                {"id": p["id"], "answer": "Confirmed."} for p in current["pending"]]})
        confirmed = copy.deepcopy(self.requirements)
        confirmed.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        confirmed["requirements"].append({
            "id": "verify", "sourceQuote": "Verify retained backup",
            "check": {"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1}})
        state = resume(self.out, answers_for(state), canonical(confirmed))
        self.assertEqual("awaiting-user", state["status"])
        self.assertEqual(1, state["clarificationCount"])
        self.assertEqual("2", self.counter.read_text())
        weakened = copy.deepcopy(confirmed)
        weakened["requirements"].pop()
        answers = answers_for(state)
        before = read(self.out / "state.json")
        with self.assertRaisesRegex(HostError, "established requirements"):
            resume(self.out, answers, canonical(weakened))
        self.assertEqual(before, read(self.out / "state.json"))
        self.assertEqual("2", self.counter.read_text())
        state = resume(self.out, answers, canonical(confirmed))
        self.assertEqual("accepted", state["status"])
        self.assertEqual(2, state["clarificationCount"])
        self.assertEqual(0, state["repairCount"])
        self.assertEqual("3", self.counter.read_text())
        self.assertEqual(324576, state["reservedTokens"])
        verify_inventory(self.out, state)

    def test_resume_cli_reports_constraint_conflict_without_echoing_external_data(self):
        import subprocess
        self.requirements.update(confirmation="PROVISIONAL", reviewerId=None)
        state = self.run_host()
        answers = {"runId": state["runId"], "reviewerId": "test-reviewer", "answers": [
            {"id": p["id"], "answer": "Confirmed."} for p in state["pending"]]}
        confirmed = copy.deepcopy(self.requirements)
        confirmed.update(confirmation="CONFIRMED", reviewerId="test-reviewer")
        changed = copy.deepcopy(confirmed)
        changed["requirements"][0]["sourceQuote"] = "private-value-not-for-diagnostics"
        answers_path, requirements_path = self.root / "answers.json", self.root / "revision.json"
        answers_path.write_bytes(canonical(answers))
        requirements_path.write_bytes(canonical(changed))
        command = [sys.executable, str(TOOLS / "author_proposal.py"), "resume", "--run", str(self.out),
                   "--answers", str(answers_path), "--requirements", str(requirements_path)]
        before = read(self.out / "state.json")
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(2, result.returncode)
        self.assertIn("cannot remove or change established requirements", result.stderr)
        self.assertIn("start a new run", result.stderr)
        self.assertNotIn("private-value-not-for-diagnostics", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual("", result.stdout)
        self.assertEqual(before, read(self.out / "state.json"))
        self.assertEqual("1", self.counter.read_text())
        # Raw filesystem errors still suppress external paths and exception text.
        requirements_path.unlink()
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(2, result.returncode)
        self.assertNotIn(str(requirements_path), result.stderr)
        self.assertIn("failed closed", result.stderr)
        self.assertEqual(before, read(self.out / "state.json"))
        requirements_path.write_bytes(canonical(confirmed))
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("accepted", json.loads(result.stdout)["status"])
        self.assertEqual("2", self.counter.read_text())


if __name__ == "__main__":
    unittest.main()
