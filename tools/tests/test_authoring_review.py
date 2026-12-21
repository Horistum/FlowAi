# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Coverage and publication boundaries for independent review of a saved candidate."""
from contextlib import redirect_stdout
import fcntl
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from authoring_host.contracts import HostError, canonical, digest, validate_goal_context
    from authoring_host.operation_expectations import expected_checks
    from authoring_host.operation_check import _show_findings
    from authoring_host.target_output import export_result
    from evaluate_goal_scenarios import scenario_trials, select_trials, shard_trials, trial, unexpected_parameters, verified_clarification
finally:
    sys.path.pop(0)


class ClarificationScenarioTests(unittest.TestCase):
    def test_only_the_declared_compiler_block_and_user_decision_satisfy_a_negative_trial(self):
        catalog = [{"capability": "PRUNE", "requiredDesignQuestions": ["Which retention interval?"]}]
        expected = {"capability": "PRUNE", "diagnostic": "RETENTION_MISSING"}
        pending = {"status": "awaiting-user", "questions": [{"question": "Which retention interval?"}]}
        review = {"semanticAcceptance": "rejected", "targetDisposition": "withheld", "renderAuthorized": False,
                  "diagnostics": [{"code": "RETENTION_MISSING", "severity": "ERROR"}]}
        def verifies(view, *reviews):
            return verified_clarification(view, {"attempts": [{"review": r} for r in reviews]}, catalog, expected)

        self.assertTrue(verifies(pending, review))
        for view in (dict(pending, questions=[]), dict(pending, questions=[{"question": "Which resource?"}]),
                     dict(pending, planFile="plan.json"), dict(pending, status="provider-error")):
            self.assertFalse(verifies(view, review))
        self.assertFalse(verifies(pending))
        for change in ({"renderAuthorized": True}, {"semanticAcceptance": "accepted"}, {"targetDisposition": "ready"},
                       {"diagnostics": [*review["diagnostics"], {"code": "UNRELATED", "severity": "ERROR"}]}):
            self.assertFalse(verifies(pending, review, dict(review, **change)))

    def test_pending_decision_precedes_plan_scoring_even_with_a_compiler_admitted_graph(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            saved = root / "saved"
            saved.mkdir()
            request = {"userText": "Inspect the supplied record"}
            (saved / "request.json").write_bytes(canonical(request))
            review = dict(exitCode=3, semanticAcceptance="accepted", graphDigest="retained")
            state = dict(status="awaiting-user", attempts=[dict(status="reviewed", review=review)])
            (saved / "state.json").write_bytes(canonical(state))
            view = dict(status="awaiting-user", evidenceKind="live", questions=[dict(question="Which record?")],
                        proposalFile=str(saved / "proposal.json"), planFile=str(saved / "plan.json"),
                        graphDigest=review["graphDigest"])
            for index, status in enumerate(("awaiting-user", "plan-ready-for-review")):
                with patch("evaluate_goal_scenarios.call", return_value=(3, json.dumps(dict(view, status=status)), "")) as call:
                    result = trial("flow-author", root / str(index), None, {"request": request}, None, saved=saved)
                self.assertEqual(("awaiting-user", "session-changed")[index], result["status"])
                self.assertEqual(1, call.call_count)
                if index == 0:
                    self.assertEqual(view["questions"], result["questions"])

    def test_a_negative_trial_cannot_skip_positive_checks_or_carry_a_target(self):
        example = {"id": "missing-input", "goals": ["Prune the archive."],
                   "expectedClarification": {"capability": "PRUNE", "diagnostic": "RETENTION_MISSING"}}
        def parse(case):
            return list(scenario_trials({"formatVersion": 1, "scenarios": [case]}, {"PRUNE"}))
        case, = parse(example)
        self.assertEqual({"request"}, set(case.criteria))
        for field, value in (("checks", {}), ("target", "jenkins"), ("counts", {"PRUNE": 1})):
            with self.assertRaises(HostError):
                parse(dict(example, **{field: value}))


class OperationCoverageTests(unittest.TestCase):
    catalog = [{"capability": name, "requiredParams": [], "optionalParams": ["resource", "scope"]}
               for name in ("VERIFY", "BACKUP", "NEW_OPERATION")]

    def test_all_occurrences_count_and_new_catalog_operations_are_excluded(self):
        checks = expected_checks([["verify", "resource=a"], ["VERIFY", "resource=b"], ["VERIFY", "resource=a"]],
                                 [], False, self.catalog, only=True)
        self.assertEqual([({"resource": "a"}, 2, 2), ({"resource": "b"}, 1, 1), ({}, 3, 3)],
                         [(r["selector"]["parameters"], r["minimum"], r["maximum"])
                          for r in checks if r["kind"] == "capability-count"])
        self.assertEqual(["BACKUP", "NEW_OPERATION"], [r["capability"] for r in checks if r["kind"] == "forbid-capability"])

    def test_one_node_cannot_satisfy_two_ambiguous_slots_or_order_itself(self):
        for terms, ordered in (([["VERIFY", "resource=a"], ["VERIFY", "scope=b"]], False),
                               ([["VERIFY", "resource=a"], ["VERIFY", "resource=a"]], True)):
            with self.subTest(terms=terms), self.assertRaises(HostError):
                expected_checks(terms, [], ordered, self.catalog, only=True)

    def test_generated_rules_count_towards_the_compiler_limit(self):
        catalog = self.catalog + [dict(self.catalog[0], capability=f"EXTRA_{i}") for i in range(256)]
        with self.assertRaisesRegex(HostError, "256 checks"):
            expected_checks([["BACKUP"]], [], False, catalog, only=True)

    def test_existing_partial_and_negative_only_checks_keep_their_meaning(self):
        self.assertEqual([{"kind": "forbid-capability", "capability": "VERIFY"}],
                         expected_checks([], ["VERIFY"], False, self.catalog))
        self.assertNotIn("maximum", expected_checks([["VERIFY"]], [], False, self.catalog)[0])
        with self.assertRaises(HostError):
            expected_checks([], ["VERIFY"], False, self.catalog, only=True)

    def test_failed_value_link_displays_the_expected_producer_and_authored_consumer_argument(self):
        check = {"kind": "value-from", "producer": {"capability": "BACKUP"}, "consumer": {"capability": "RESTORE"},
                 "parameter": "recoveryPoint"}
        intent = {"workflows": [{"name": "restore", "steps": [{"id": "use", "capability": "RESTORE",
                  "params": {"recoveryPoint": "previous-night"}}]}]}
        stream = io.StringIO()
        with redirect_stdout(stream):
            _show_findings([{"id": "linked", "check": check}],
                           [{"id": "linked", "state": "VIOLATED", "code": "FIDELITY_REQUIREMENT_VIOLATED"}],
                           "independent", intent)
        for phrase in ("linked", "BACKUP", "recoveryPoint", "previous-night", "FIDELITY_REQUIREMENT_VIOLATED"):
            self.assertIn(phrase, stream.getvalue())

    def test_saved_reviewer_assisted_result_is_excluded_from_unassisted_benchmark(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            saved = root / "saved"
            saved.mkdir()
            request = {"userText": "verify the returned backup"}
            (saved / "request.json").write_bytes(canonical(request))
            for field in ("reviewerRevisions", "answeredDecisions"):
                ledger = {"answers": [{"id": "1", "answer": "north-vault"}]}
                if field == "reviewerRevisions":
                    ledger["reviewerRevisions"] = ["revision.json"]
                (saved / "state.json").write_bytes(canonical(ledger))
                status = {"evidenceKind": "live", "status": "accepted"}
                with patch("evaluate_goal_scenarios.call", return_value=(0, json.dumps(status), "")) as call:
                    result = trial("flow-author", root / field, None, {"request": request}, None, saved=saved)
                self.assertEqual({"status": "reviewer-assisted", field: 1}, result)
                self.assertEqual(1, call.call_count)

    def test_focused_run_keeps_portfolio_order_and_the_original_private_criteria(self):
        cases = [(key, object()) for key in ("backup-1", "backup-2", "check-1")]
        self.assertEqual([cases[0], cases[2]], select_trials(cases, ["check-1", "backup-1"]))
        self.assertEqual(cases, select_trials(cases, None))
        for invalid in (["backup"], ["backup-1", "backup-1"]):
            with self.subTest(invalid=invalid), self.assertRaises(HostError):
                select_trials(cases, invalid)

    def test_public_runtime_context_is_preserved_without_copying_private_acceptance_rules(self):
        source = {"id": "runtime-context", "goals": ["Run the configured test."], "counts": {"VERIFY": 1},
                  "checks": {"private-check": {"kind": "trigger-kinds", "kinds": ["MANUAL"]}},
                  "context": {"knownSystems": {"ci": "A test integration is installed."}}, "target": "jenkins",
                  "nativeProbe": "jenkins-helm-regression"}
        case, = scenario_trials({"formatVersion": 1, "scenarios": [source]}, {"VERIFY"})
        self.assertEqual(source["context"], case.criteria["request"]["context"])
        validate_goal_context(case.criteria["request"], Path(__file__).resolve().parents[2])
        self.assertNotIn("checks", case.criteria["request"])
        self.assertEqual("jenkins-helm-regression", case.native_probe)
        with TemporaryDirectory() as directory, patch("evaluate_goal_scenarios.call", return_value=(2, "", "stopped")) as call:
            trial("flow-author", Path(directory) / "trial", "config", case.criteria, case.target)
            self.assertEqual(("flow-author", "plan", "--request"), call.call_args.args[:3])
            self.assertEqual(case.criteria["request"], json.loads(call.call_args.args[3].read_bytes()))

    def test_committed_scenario_contexts_match_the_actual_public_request_contract(self):
        root = Path(__file__).resolve().parents[2]
        for path in (root / "conformance/goal-scenarios").glob("*.json"):
            document = json.loads(path.read_bytes())
            for case in document.get("scenarios", []) if isinstance(document, dict) else []:
                for goal in case["goals"]:
                    validate_goal_context(dict(userText=goal, mode="DRAFT", context=case.get("context", {})), root)
        with self.assertRaises(HostError):
            validate_goal_context(dict(userText="Test.", context={"runtime": "An unknown context field"}), root)

    def test_shards_cover_every_formulation_exactly_once(self):
        trials = list(range(7))
        shards = [shard_trials(trials, f"{i}/3") for i in range(1, 4)]
        self.assertEqual([[0, 3, 6], [1, 4], [2, 5]], shards)
        for invalid in ("0/3", "4/3", "1/8", "one", "1/0"):
            with self.assertRaises(HostError):
                shard_trials(trials, invalid)

    def test_parameter_policy_applies_to_each_occurrence_and_honors_reviewer_aliases(self):
        def operation(name, **params):
            return {"capability": "VERIFY", "id": name, "params": params}

        intent = {"workflows": [{"name": "check", "body": [
            operation("primary", resource="orders"), {"kind": "attempt", "body": [operation("inside", target="vault")],
            "onFailure": [{"kind": "branch", "then": [operation("recheck", subject="backup", environment="unrequested")],
                           "otherwise": [operation("other", target="copy", environment="also-unrequested")]}]}]}]}
        aliases = {"VERIFY": {"resource": ["target", "subject"]}}
        actual = list(unexpected_parameters(intent, {"VERIFY": ["resource"]}, aliases))
        self.assertEqual([("check", name, "VERIFY", "environment") for name in ("recheck", "other")],
                         [(x["workflow"], x["step"], x["capability"], x["parameter"]) for x in actual])
        self.assertEqual([], list(unexpected_parameters(intent, {"VERIFY": ["resource", "environment"]}, aliases)))

    def test_portfolio_rejects_invalid_parameter_policy_before_authoring(self):
        scenario = {"id": "inspect", "goals": ["Inspect ledger."], "counts": {"VERIFY": 1},
                    "checks": {"selected": {"kind": "capability-count", "selector": {"capability": "VERIFY"}, "minimum": 1}}}
        for policy in (None, {"BACKUP": []}, {"VERIFY": "target"}, {"VERIFY": ["target", "target"]}, {"VERIFY": [""]}):
            with self.subTest(policy=policy), self.assertRaises(HostError):
                list(scenario_trials({"formatVersion": 1, "scenarios": [dict(scenario, allowedParameters=policy)]},
                                     {"BACKUP", "VERIFY"}))

    def test_a_matching_graph_cannot_certify_different_simulator_input(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            saved = root / "saved"
            saved.mkdir()
            request = {"userText": "Inspect the returned snapshot"}
            criteria = {"request": request, "requirements": []}
            proposal = canonical({"request": request})
            plan = canonical({"workflows": []})
            for name, data in (("request.json", canonical(request)), ("state.json", b"{}"),
                               ("proposal.json", proposal), ("plan.json", plan)):
                (saved / name).write_bytes(data)
            status = {"evidenceKind": "live", "status": "accepted", "graphDigest": "graph",
                      "proposalFile": str(saved / "proposal.json"), "planFile": str(saved / "plan.json")}
            review = {"graphDigest": "graph", "proposalSha256": digest(proposal),
                      "requirementsSha256": digest(canonical(criteria)), "planSetSha256": digest(b"other projection")}
            with patch("evaluate_goal_scenarios.call", side_effect=[
                    (0, json.dumps(status), ""), (0, json.dumps(review), "")]), patch("evaluate_goal_scenarios.probe_plan") as probe:
                result = trial("flow-author", root / "recheck", None, criteria, None, saved=saved, plan_probe="readiness")
            self.assertEqual("plan-not-reproduced", result["status"])
            self.assertEqual(digest(plan), result["savedPlanSetSha256"])
            self.assertEqual(review["planSetSha256"], result["reviewedPlanSetSha256"])
            probe.assert_not_called()

    def test_benchmark_skips_a_session_being_revised(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            saved = root / "saved"
            saved.mkdir()
            (saved / "state.json").write_bytes(b"{}")
            with (saved / "lock").open("wb") as lock, patch("evaluate_goal_scenarios.call") as call:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = trial("flow-author", root / "check", None, {}, None, saved=saved)
            self.assertEqual({"status": "session-busy"}, result)
            call.assert_not_called()


class TargetOutputTests(unittest.TestCase):
    def test_inconsistent_receipts_do_not_publish_files(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "exports"
            name = "workflow.yml"
            (root / name).write_bytes(b"rendered file\n")
            receipt_path = root / "target-artifact-evidence.json"
            receipt = {"target": "target-a", "kind": "EXECUTABLE_TARGET", "renderMode": "EXECUTABLE",
                       "artifactFileName": name, "artifactSha256": digest((root / name).read_bytes())}
            review = {"semanticAcceptance": "accepted", "graphDigest": "graph", "target": "target-a", "renderRequested": True, "renderAuthorized": True, "exitCode": 0,
                      "requestFidelity": "requirements-satisfied", "artifacts": [receipt_path.name, name]}
            fidelity = {"state": "REQUIREMENTS_SATISFIED"}
            for bad in ({"kind": "REVIEW_EVIDENCE"}, {"artifactSha256": "0" * 64}, {"target": "target-b"},
                        {"artifactFileName": "../workflow.yml"}, {"renderMode": "REVIEW_ONLY"}):
                with self.subTest(bad=bad), self.assertRaises(HostError):
                    receipt_path.write_bytes(canonical({**receipt, **bad}))
                    export_result("target-a", output, root, review, fidelity)
                self.assertFalse(output.exists())
            receipt_path.write_bytes(canonical(receipt))
            with redirect_stdout(io.StringIO()):
                export_result("target-a", output, root, review, fidelity)
            self.assertEqual((root / name).read_bytes(), (output / name).read_bytes())
            with self.assertRaisesRegex(HostError, "already exists"):
                export_result("target-a", output, root, review, fidelity)
            self.assertEqual([output / name], list(output.iterdir()))
