# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import compare_authoring_providers as compare
import evaluate_goal_scenarios as scenarios
from authoring_host.contracts import canonical, digest, loads, save


PASS = "plan-verified"
MISS = "provider-cannot-plan"


class ProviderComparisonTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        self.args = SimpleNamespace(config=root / "config", author=root / "flow-author", portfolio=root / "input",
                                    base_provider=root / "base.py", out=root / "aggregate.json")
        self.candidate = root / "candidate.py"
        self.config = dict(formatVersion=1,
                           compiler=dict(argv=[str(root / "flow-core")], commit="c" * 40, contracts=str(root)),
                           provider=dict(id="local-gguf", model="sha256:" + "d" * 64, version="local/v1",
                                         evidenceKind="live", credentialEnv=[], includeModuleBindings=True,
                                         argv=[sys.executable, str(self.candidate), "generate", "model", "--profile", "demo"]),
                           budget=dict(maxCalls=3, maxRepairs=1, timeoutSeconds=80, maxTotalTokens=6000,
                                       maxInputTokensPerCall=1800, maxOutputTokensPerCall=200,
                                       inputMicrousdPerMillionTokens=0, outputMicrousdPerMillionTokens=0, maxCostMicrousd=0))
        self.args.config.write_bytes(canonical(self.config))
        self.case = dict(id="private-name", goals=[f"private goal {i}" for i in range(4)], counts={"VERIFY": 1},
                         checks={"private-rule": {"kind": "forbid-capability", "capability": "BACKUP"}})
        self.args.portfolio.write_bytes(canonical(dict(formatVersion=1, scenarios=[self.case])))
        (root / "flow-core").write_bytes(b"synthetic compiler")
        self.compiler = compare.compiler_fingerprint(self.config)
        self.statuses = [[PASS, PASS, MISS, MISS], [PASS, MISS, PASS, MISS]]
        self.calls = []
        self.mutate = lambda report, state, payload: None
        self.alter_ledger = lambda row, state: None
        self.alter_review = lambda row, criteria, review: None
        self.alter_repair = lambda inputs: None
        self.operation_params = {}
        self.repeat = True
        self.selection = None

    def record_attempts(self, session, state, row, payload):
        """Write separate provider and compiler receipts, as the host does for each dispatch."""
        files = state["files"]
        previous = feedback = None
        for number, attempt in enumerate(state["attempts"]):
            folder = attempt["directory"]
            inputs = dict(payload["input"], previousResponse=previous, compilerFeedback=feedback, userAnswers=[])
            if number and len(self.calls) == 2:
                self.alter_repair(inputs)
            sent = canonical(dict(payload, effect_id=attempt["id"], input=inputs))
            save(session, folder + "/provider-request.json", sent, files)
            attempt["requestSha256"] = digest(sent)
            if attempt["status"] == MISS:
                result = dict(kind="cannot-plan", reason=attempt["reason"])
            elif attempt["status"] == "goal-repeated-as-question":
                result = dict(kind="clarify", questions=[dict(question=inputs["request"]["userText"])])
                feedback = dict(feedback or {}, dialogue=attempt["reason"])
            elif attempt["status"] == "clarification-requested":
                result = dict(kind="clarify", questions=[dict(question="Which record?")])
            else:
                review = attempt["review"]
                index = 0 if self.repeat and row["status"] == "unchanged-proposal" else number
                command = dict(id="item", kind="operation", capability="VERIFY", params=self.operation_params)
                workflow = dict(name="test", body=[command])
                result = dict(normalizedIntent=dict(revision=index, workflows=[workflow]), report={})
                if review["exitCode"] == 3:
                    result["report"]["missingDecisions"] = ["Which record?"]
                proposal = canonical(dict(formatVersion=1, providerId=state["provider"]["id"],
                                          request=payload["input"]["request"], response=result))
                attempt["proposalResponseSha256"] = digest(canonical(result))
                review["inputSource"] = dict(sha256=digest(proposal))
                save(session, folder + "/proposal.json", proposal, files)
                save(session, folder + "/review/proposal-review.json", canonical(review), files)
                if review.get("graphDigest"):
                    node = dict(semanticCapability="VERIFY", inputs=self.operation_params, kind="task",
                                body=[], errorHandler=[], then=[], otherwise=[], errorCase=[], defaultSteps=[],
                                cases=[], branches=[])
                    plans = canonical(dict(workflows=[dict(canonicalPlan=dict(nodes=[node]))]))
                    save(session, folder + "/review/workflow-execution-plan-set.json", plans, files)
                    row.update(graphDigest=review["graphDigest"], proposalSha256=digest(proposal), planSetSha256=digest(plans))
                previous = result
                feedback = {k: review[k] for k in ("stage", "semanticAcceptance", "diagnostics", "reviewItems")}
            data = canonical(dict(schema="command-reasoning/v2", result=result,
                                  provider=attempt["provider"], usage=attempt["usage"]))
            save(session, folder + "/provider-response.json", data, files)
            attempt["responseSha256"] = digest(data)

    def fake_evaluation(self, command, stdout, stderr, env):
        self.assertEqual((stdout, stderr), (subprocess.DEVNULL, subprocess.DEVNULL))
        self.assertEqual("1", env["FLOW_AUTHORING_COUNT_TURNS"])
        self.assertNotIn("--shard", command)
        self.assertNotIn("--sessions", command)

        def option(name):
            return command[command.index(name) + 1]

        config = loads(option("--config").read_bytes())
        portfolio = option("--portfolio").read_bytes()
        out = option("--out")
        side = len(self.calls)
        self.calls.append((config, portfolio, out))
        trials = list(compare.scenario_trials(loads(portfolio), {"VERIFY", "BACKUP"}))
        identifiers = [t.name for t in trials]
        selected = [command[i + 1] for i, flag in enumerate(command) if flag == "--trial"]
        self.assertEqual(selected, [name for name in identifiers if self.selection and name in self.selection])
        indices = [identifiers.index(name) for name in selected or identifiers]
        statuses = [self.statuses[side][i] for i in indices]
        rows = [dict(id=identifiers[i], status=self.statuses[side][i], reason="private refusal") for i in indices]
        report = dict(mode="live", selectedTrialIds=[r["id"] for r in rows], portfolioSha256=digest(portfolio),
                      countsByStatus=Counter(statuses), planned=len(rows), portfolioTrials=4, trials=rows)
        for i, row in zip(indices, rows, strict=True):
            session = out / row["id"] / "session"
            request = dict(userText=self.case["goals"][i], context={}, mode="DRAFT")
            payload = dict(input=dict(request=request, capabilityCatalog=["public"]), model=config["provider"]["model"],
                           effect_id=f"private-{side}-{i}")
            repair = bool(side and i == 1) or row["status"] in {"repair-limit", "unchanged-proposal"}
            assessed = row["status"] in compare.ASSESSED_PLANS
            attempts = []
            for number in range(int(repair) + 1):
                ready = assessed and number == int(repair)
                identity = {k: config["provider"][k] for k in ("id", "model")}
                review = dict(exitCode=0 if ready else 4, semanticAcceptance="accepted" if ready else "rejected",
                              graphDigest="a" * 64 if ready else None, requestFidelity="unassessed", reviewItems=[],
                              diagnostics=[], stage="INTENT_VALIDATION", targetDisposition="not-requested",
                              renderAuthorized=False, renderRequested=False)
                attempts.append(dict(kind="repair" if number else "initial", directory=f"attempt-{number:03d}",
                                     id=f"{payload['effect_id']}-{number}", status="reviewed", review=review,
                                     provider=dict(identity, request_id=str(number)), reservedTokens=2000,
                                     reservedCostMicrousd=0, latencyMs=11 + number, usage=dict(input_tokens=100, output_tokens=20)))
            if row["status"] == "awaiting-user":
                attempts[-1].update(status="clarification-requested")
                attempts[-1].pop("review")
                row["questions"] = [dict(id=f"{len(attempts)}:decision-1", question="Which record?")]
            if row["status"] == MISS:
                attempts[-1].update(status=MISS, reason=row["reason"])
                attempts[-1].pop("review")
            state = dict(provider={k: config["provider"][k] for k in ("id", "model", "version")}, answers=[],
                         dialogueProtocol="goal-dialogue/2", pending=row.get("questions", []),
                         status="plan-ready-for-review" if assessed else row["status"],
                         reservedTokens=2000 * len(attempts), reservedCostMicrousd=0,
                         reportedUsage=[dict(a["usage"]) for a in attempts],
                         compilerDigest=self.compiler, compilerCommit=config["compiler"]["commit"],
                         files={}, requirementsFile=None, repairCount=int(repair), evidenceKind="live",
                         attempts=attempts, settings={"configSha256": digest(canonical(config))})
            if side and i == indices[-1]:
                self.mutate(report, state, payload)
            self.record_attempts(session, state, row, payload)
            if assessed:
                criteria = trials[i].criteria
                review = dict(exitCode=0, sessionStatus="plan-ready-for-review", criteria="independent",
                              state="REQUIREMENTS_SATISFIED", reviewItems=[], unmetChecks={},
                              requirements=[dict(id=r["id"], state="SATISFIED") for r in criteria["requirements"]])
                for key in ("graphDigest", "proposalSha256", "planSetSha256"):
                    review[key] = row[key]
                row["unmet"] = []
                if row["status"] == "properties-failed":
                    rule = criteria["requirements"][0]
                    review["requirements"][0].update(state="VIOLATED")
                    review.update(state="VIOLATED", exitCode=4, unmetChecks={rule["id"]: rule["check"]})
                    row["unmet"] = [rule["id"]]
                if row["status"] == "review-required":
                    review["reviewItems"] = [dict(severity="HIGH")]
                if side and i == indices[-1]:
                    self.alter_review(row, criteria, review)
                data = canonical(criteria)
                row["requirementsSha256"] = review["requirementsSha256"] = digest(data)
                (session.parent / "requirements.json").write_bytes(data)
                (session.parent / "review.json").write_bytes(canonical(review))
            save(session, "config.json", canonical(config), state["files"])
            save(session, "request.json", canonical(request), state["files"])
            if side and i == indices[-1]:
                self.alter_ledger(row, state)
            (session / "state.json").write_bytes(canonical(state))
        (out / "report.json").write_bytes(canonical(report))
        return SimpleNamespace(returncode=0 if all(s in (PASS, "plan-simulated") for s in statuses) else 4)

    def evaluate(self, expected_inputs=None):
        self.calls.clear()

        def revision(script):
            return dict(commit=("c" if script == self.candidate else "a") * 40, providerTree="f" * 40)

        stream = io.StringIO()
        with patch.object(compare, "revision", revision), patch.object(compare, "read_capability_catalog",
                return_value=[dict(capability="VERIFY"), dict(capability="BACKUP")]), \
                patch.object(subprocess, "run", self.fake_evaluation), redirect_stdout(stream), redirect_stderr(stream):
            code = compare.main(self.args, selection=self.selection, expected_inputs=expected_inputs)
        self.diagnostic = stream.getvalue()
        self.assertNotIn("private", self.diagnostic)
        self.assertTrue(all(not out.exists() for _, _, out in self.calls))
        if code == 1:
            self.assertFalse(self.args.out.exists())
            return code, None
        self.assertEqual(self.args.out.read_text(), stream.getvalue())
        return code, loads(self.args.out.read_bytes())

    def test_equal_totals_do_not_mask_regressions_and_repair_budgets_are_preserved(self):
        code, result = self.evaluate()
        self.assertEqual(code, 4)
        self.assertEqual(result["pairs"], dict(bothPassed=1, gained=1, regressed=1, bothFailed=1))
        self.assertEqual(result["base"]["dispatches"], 4)
        self.assertEqual(result["candidate"]["dispatches"], 5)
        self.assertEqual(result["candidate"]["repairs"], 1)
        self.assertEqual(result["candidate"]["assessedPlans"], 2)
        self.assertEqual(result["candidate"]["variantRobustness"],
                         dict(allPassed=0, nonePassed=0, mixed=1, incomplete=0))
        self.assertEqual(result["candidate"]["countsByStatus"], {PASS: 2, MISS: 2})
        self.assertEqual(result["candidate"]["countsByOutcome"], {"correct": 2, "refusal": 2})
        self.assertEqual(result["candidate"]["diagnosticsByOutcome"], {
            "correct": dict(dispatches=2, repairs=0, inputTokens=200, outputTokens=40, reservedTokens=4000,
                            atOutputLimit=0, terminalStages={"assessment": 2}, providerLatencyMs=22),
            "refusal": dict(dispatches=3, repairs=1, inputTokens=300, outputTokens=60, reservedTokens=6000,
                            atOutputLimit=0, terminalStages={"provider": 2}, providerLatencyMs=34,
                            providerSignals={"unclassified": 2})})
        self.assertEqual(result["transitions"]["correct"], {"correct": 1, "refusal": 1})
        for (config, portfolio, _), script in zip(self.calls, (self.args.base_provider, self.candidate), strict=True):
            self.assertEqual(config["provider"]["argv"][1], str(script))
            config["provider"]["argv"][1] = str(self.candidate)
            self.assertEqual(config, self.config)
            self.assertEqual(portfolio, self.args.portfolio.read_bytes())

    def test_complete_candidate_passes_even_if_baseline_refused(self):
        self.statuses[1] = [PASS] * 4
        code, result = self.evaluate()
        self.assertEqual(code, 0)
        self.assertEqual(result["pairs"]["gained"], 2)
        self.assertEqual(result["candidate"]["variantRobustness"]["allPassed"], 1)

    def observe_last(self, row, state, *, change=None):
        session = self.calls[-1][2] / row["id"] / "session"
        for attempt in state["attempts"]:
            frame = dict(formatVersion=1, effect=attempt["id"], responseSha256=attempt["responseSha256"],
                         phases=[[3, 1, 100, 20, 40, 0, 0, 0, 0]], events=[0, 1] + [0] * 8)
            if change:
                change(frame)
            raw = canonical(frame)
            save(session, attempt["directory"] + "/turn-observations.json", raw, state["files"])
            attempt["turnObservationSha256"] = digest(raw)

    def test_paired_turn_counters_cover_repair_dispatches_without_disclosing_effect_ids(self):
        self.selection = {"private-name-2"}
        self.alter_ledger = self.observe_last
        code, result = self.evaluate()
        self.assertEqual(4, code)
        baseline = result["base"]["turnDiagnosticsByOutcome"]["correct"]
        self.assertEqual(dict(observedDispatches=0, unobservedDispatches=1, phases={}, events={}), baseline)
        measured = result["candidate"]["turnDiagnosticsByOutcome"]["refusal"]
        self.assertEqual((2, 0), (measured["observedDispatches"], measured["unobservedDispatches"]))
        self.assertEqual({"inputAmbiguous": 2}, measured["events"])
        self.assertEqual({"binding": dict(turns=2, inputTokens=200, outputTokens=40, allowance=80,
                                          capStops=0, earlyStops=0, structuredRestarts=0, enlargedDrafts=0)},
                         measured["phases"])
        self.assertEqual({"refusal": 1}, result["candidate"]["countsByOutcome"])
        self.assertNotIn("effect", self.diagnostic)

    def test_retry_evidence_never_relabels_a_legacy_ambiguity_as_a_known_cause(self):
        self.selection = {"private-name-2"}
        for version, events, expected in (
                (1, [0] * 6 + [1, 0, 0, 0], {"retryAmbiguous": 2}),
                (2, [0] * 10 + [1, 2, 3], {"retryCountUnclear": 2, "retryCountConflict": 4,
                                             "retryPlacementAmbiguous": 6}),
                (3, [0] * 13 + [1, 2, 3, 4, 5, 6], {"outcomeConditional": 2, "outcomeUncited": 4,
                                                     "outcomeQualified": 6, "activationUnbound": 8,
                                                     "activationUncertain": 10, "activationConfirmed": 12})):
            self.args.out = self.args.out.with_name(f"comparison-v{version}.json")

            def update(frame):
                frame.update(formatVersion=version, events=events)
            self.alter_ledger = lambda row, state: self.observe_last(row, state, change=update)
            code, result = self.evaluate()
            self.assertEqual(4, code)
            self.assertEqual(expected, result["candidate"]["turnDiagnosticsByOutcome"]["refusal"]["events"])

    def test_unmatched_and_corrupt_turn_frames_cannot_be_credited_as_a_success_or_a_miss(self):
        self.statuses = [[PASS] * 4, [PASS] * 4]
        self.selection = {"private-name-2"}
        for change in (lambda f: f.update(effect="unrelated"),
                       lambda f: f.update(responseSha256="a" * 64),
                       lambda f: f["phases"][0].__setitem__(0, "private"),
                       lambda f: f["phases"][0].__setitem__(3, 19),
                       lambda f: f["phases"][0].__setitem__(0, 9),
                       lambda f: f["phases"][0].__setitem__(8, 1),
                       lambda f: f.update(events={"private": 1})):
            self.alter_ledger = lambda row, state: self.observe_last(row, state, change=change)
            self.assertEqual((1, None), self.evaluate())
            self.assertIn("invalid-turn-observations", self.diagnostic)
        for mode in ("remove", "swap"):
            def detach(row, state):
                self.observe_last(row, state)
                first, last = state["attempts"]
                if mode == "remove":
                    last.pop("turnObservationSha256")
                else:
                    last["turnObservationSha256"] = first["turnObservationSha256"]
            self.alter_ledger = detach
            self.assertEqual((1, None), self.evaluate())
            self.assertIn("invalid-turn-observations", self.diagnostic)

    def test_selects_only_named_historical_cases_in_original_order_on_both_sides(self):
        self.selection = frozenset({"private-name-3", "private-name-2"})
        inputs = [digest(canonical(dict(input=dict(request=dict(userText=goal, context={}, mode="DRAFT"),
                                                    capabilityCatalog=["public"], userAnswers=[], previousResponse=None,
                                                    compilerFeedback=None), model=self.config["provider"]["model"])))
                  for goal in self.case["goals"][1:3]]
        self.assertEqual(self.evaluate(inputs[::-1]), (1, None))
        code, result = self.evaluate(inputs)
        self.assertEqual(code, 4)
        self.assertEqual((result["planned"], result["selected"], result["total"]), (2, 2, 4))
        self.assertEqual(result["pairs"], dict(bothPassed=0, bothFailed=0, gained=1, regressed=1))
        self.assertEqual(result["candidate"]["dispatches"], 3)
        self.assertEqual(result["candidate"]["variantRobustness"]["incomplete"], 1)
        self.assertEqual(result["candidate"]["variantRobustness"],
                         dict(allPassed=0, nonePassed=0, mixed=0, incomplete=1))

    def test_never_expands_a_missing_or_invalid_historical_selection_to_a_full_run(self):
        for self.selection in (set(), {"private-unknown"}, ["private-name-1", "private-name-1"]):
            self.assertEqual(self.evaluate(), (1, None))
            self.assertEqual(self.calls, [])

    def test_count_ambiguity_budget_and_refusal_separately_and_preserve_transitions(self):
        self.statuses[0] = [PASS, "awaiting-user", "repair-limit", MISS]
        self.statuses[1] = ["properties-failed", MISS, PASS, MISS]
        def set_budget_reason(r, s, p):
            reason = "The model reached its response limit during private."
            r["trials"][-1].update(reason=reason)
            s["attempts"][-1].update(reason=reason)

        self.mutate = set_budget_reason
        code, result = self.evaluate()
        self.assertEqual(code, 4)
        self.assertEqual(result["transitions"], {"correct": {"incorrectPlan": 1}, "ambiguity": {"refusal": 1},
                                                 "budgetExhausted": {"correct": 1}, "refusal": {"budgetExhausted": 1}})
        self.assertEqual(result["base"]["countsByOutcome"],
                         dict(correct=1, ambiguity=1, budgetExhausted=1, refusal=1))
        main = result["base"]["diagnosticsByOutcome"]
        candidate = result["candidate"]["diagnosticsByOutcome"]
        self.assertEqual({"provider": 1}, main["ambiguity"]["terminalStages"])
        self.assertEqual({"hostRepairs": 1}, main["budgetExhausted"]["limitSignals"])
        self.assertEqual({"host": 1}, main["budgetExhausted"]["terminalStages"])
        self.assertEqual({"phaseOutputLimit": 1}, candidate["budgetExhausted"]["limitSignals"])
        self.assertEqual({"assessment": 1}, candidate["incorrectPlan"]["terminalStages"])

    def test_source_diagnostics_use_fixed_groups_even_when_a_phase_contains_private_text(self):
        self.selection = {"private-name-4"}
        for reason, outcome, expected in (
                ("Ambiguous source identifier.", "ambiguity", "inputBinding"),
                ("The model reached its response limit during source review.", "budgetExhausted", "sourceReview"),
                ("Insufficient remaining output budget for source review private.", "budgetExhausted", "unclassified"),
                ("Source operations missing: private", "refusal", "operationInventory"),
                ("private.destination contradicts its direct source operand.", "refusal", "inputBinding"),
                ("Changed the source retry boundary or policy.", "refusal", "retryPlacement"),
                ("The workflow needs the retry around the work requested in: private", "refusal", "retryPlacement"),
                ("Every retry region must be backed by an active source policy.", "refusal", "retryPlacement"),
                ("Invalid clause verdicts. private", "refusal", "unclassified"),
                ("Correct these source discrepancies: private", "refusal", "sourceReview")):
            def set_reason(report, state, payload):
                report["trials"][-1].update(reason=reason)
                state["attempts"][-1].update(reason=reason)

            with self.subTest(expected=expected):
                self.mutate = set_reason
                code, result = self.evaluate()
                self.assertEqual(4, code)
                group = result["candidate"]["diagnosticsByOutcome"][outcome]
                self.assertEqual({expected: 1}, group["providerSignals"])
                self.assertNotIn("private", str(result))
                self.args.out.unlink()

    def test_refusal_signals_require_a_complete_diagnostic_and_do_not_change_scoring(self):
        examples = {
            "inputBinding": (
                "The disputed source inputs require a complete matching source reading.",
                "A quoted operand cannot supply another input from only part of its wording.",
                "A result review cannot replace an independently bound input.",
                "A required input has no source-supported result binding.",
                "A repair cannot discard or replace a source-bound input or result.",
                "The source clause does not supply s12.delivery_address.",
                "Unknown source or output for s1.path.",
                "SEND.channel was copied from a different source occurrence.",
                "SEND.channel needs an exact supplied value. Omit an unspecified optional field.",
            ),
            "sourceReview": ("Invalid clause verdicts.", "An operation in the workflow lacks a source instruction."),
            "operationInventory": ("Changed the selected source operation.",
                                   "No supported operation was identified in the request."),
            "operationOrder": ("The requested operation order contains a cycle.",),
            "controlSelection": ("Keep the requested failure action in its handler.",),
            "retryPlacement": ("Changed the source retry boundary or policy.",),
            "drafting": ("The workflow exceeds the statement limit.",),
            "clarificationReview": ("Ask a question about the missing essential information.",),
        }
        for label, reasons in examples.items():
            for reason in reasons:
                with self.subTest(reason=reason):
                    self.assertEqual("refusal", compare.outcome(dict(status=MISS, reason=reason)))
                    self.assertEqual(label, compare._provider_signal(reason))
                    for altered in ("Quoted " + reason, reason + " private", reason + "\n"):
                        self.assertEqual("unclassified", compare._provider_signal(altered))

    def test_handler_refusals_come_from_the_verified_reason_and_never_from_turn_counts(self):
        self.selection = {"private-name-4"}

        def counters(frame):
            frame.update(formatVersion=2, events=[0] * 13,
                         phases=[[2, 4, 60, 12, 100, 0, 0, 0, 0], [4, 3, 40, 8, 90, 0, 0, 0, 0]])
        self.alter_ledger = lambda row, state: self.observe_last(row, state, change=counters)
        for reason, label in (
                ("The source does not isolate a failure trigger from a further condition.", "failureBoundary"),
                ("A conditional continuation needs an explicit control region.", "conditionalContinuation"),
                ("The failure outcome has conflicting source evidence.", "failureOutcome"),
                ("Missing clause evidence after handler activation.", "failureOutcome"),
                ("A recovery instruction needs a source clause.", "recoveryEvidence"),
                ("A handler requires a reviewed outcome.", "pendingOutcome"),
                ("A repair must retain the complete source layout.", "pendingLayout"),
                ("Only the retry can activate the exhaustion handler.", "failureBoundary"),
                ("A terminal operation is on the wrong path.", "terminalActionScope"),
                ("A direct retry policy cannot be dismissed as background.", "retryPlacement"),
                ("The sketch must preserve the independent source declarations.", "retryDeclarations"),
                ("Missing or additional failure outcome.", "controlSelection"),
                ("The cited clause does not confirm unconditional recovery.", "controlSelection"),
                ("A handler requires a reviewed outcome. private", "unclassified")):
            def refuse(report, state, payload):
                report["trials"][-1].update(reason=reason)
                state["attempts"][-1].update(reason=reason)

            with self.subTest(label=label, reason=reason):
                self.mutate = refuse
                code, result = self.evaluate()
                self.assertEqual(4, code)
                self.assertEqual({"refusal": {"refusal": 1}}, result["transitions"])
                self.assertEqual(1, result["pairs"]["bothFailed"])
                candidate = result["candidate"]
                self.assertEqual({"refusal": 1}, candidate["countsByOutcome"])
                self.assertEqual({label: 1}, candidate["diagnosticsByOutcome"]["refusal"]["providerSignals"])
                turns = candidate["turnDiagnosticsByOutcome"]["refusal"]
                self.assertEqual({}, turns["events"])
                self.assertEqual({"control": 4, "retry": 3}, {k: v["turns"] for k, v in turns["phases"].items()})
                self.assertNotIn(reason, self.diagnostic)
                self.args.out.unlink()

    def test_fixed_signals_are_disjoint_and_reject_extra_text(self):
        seen = set()
        for label, messages in compare._REFUSAL_SIGNALS.items():
            for reason in messages:
                with self.subTest(label=label, reason=reason):
                    self.assertNotIn(reason, seen)
                    seen.add(reason)
                    self.assertEqual("refusal", compare.outcome(dict(status=MISS, reason=reason)))
                    self.assertEqual(label, compare._provider_signal(reason))
                    for altered in ("private " + reason, reason + " private", reason + "\n", reason[:-1]):
                        self.assertEqual("unclassified", compare._provider_signal(altered))

    def test_interrupted_handler_and_retry_turns_use_exact_phase_names_and_remain_budget_limits(self):
        for phase, label in (
                ("failure boundary evidence", "failureBoundary"), ("handler activation review", "failureBoundary"),
                ("failure outcome alignment", "failureOutcome"), ("recovery evidence review", "recoveryEvidence"),
                ("terminal action scope", "terminalActionScope"), ("retry policy alignment", "retryPlacement"),
                ("source declaration census", "retryDeclarations")):
            for prefix in ("The model reached its response limit during ", "Insufficient remaining output budget for "):
                with self.subTest(phase=phase, prefix=prefix):
                    reason = prefix + phase + "."
                    self.assertEqual("budgetExhausted", compare.outcome(dict(status=MISS, reason=reason)))
                    self.assertEqual(label, compare._provider_signal(reason))
                    for altered in (prefix + "private " + phase + ".", reason + " private.", reason + "\n"):
                        self.assertEqual("unclassified", compare._provider_signal(altered))

    def test_free_form_and_malformed_refusals_are_not_diagnostic_keys(self):
        for reason in (None, {}, "", "Someone requires assistance.", "A corrected input needs private data.",
                       "The source clause does not supply literal text.",
                       "The source clause does not supply s1.private.data.",
                       "The source clause does not supply s1.\nprivate.",
                       "Source operations missing: " + "x" * 1000):
            with self.subTest(reason=reason):
                self.assertEqual("unclassified", compare._provider_signal(reason))

    def test_limit_signals_use_fixed_labels_and_usage_follows_the_verified_dispatches(self):
        self.selection = {"private-name-2"}  # Two candidate dispatches with distinct usage.
        for reason, signal in [("The model reached its response limit during private.", "phaseOutputLimit"),
                               ("Insufficient remaining output budget for private.", "insufficientOutput"),
                               ("The local model reached its output token limit before private.", "providerOutputLimit")]:
            with self.subTest(signal=signal):
                def set_limit(report, state, payload):
                    report["trials"][-1].update(reason=reason)
                    state["attempts"][-1].update(reason=reason)
                    for i, usage in enumerate([dict(input_tokens=821, output_tokens=200, cached_input_tokens=44),
                                               dict(input_tokens=243, output_tokens=13)]):
                        state["attempts"][i]["usage"] = state["reportedUsage"][i] = usage

                self.mutate = set_limit
                code, result = self.evaluate()
                self.assertEqual(4, code)
                self.assertEqual({"budgetExhausted": dict(dispatches=2, repairs=1, inputTokens=1064, outputTokens=213,
                                                           reservedTokens=4000, atOutputLimit=1, providerLatencyMs=23,
                                                           providerSignals={"unclassified": 1},
                                                           terminalStages={"provider": 1}, limitSignals={signal: 1})},
                                 result["candidate"]["diagnosticsByOutcome"])
                self.args.out.unlink()

    def test_host_call_limit_and_reservation_are_distinct_from_provider_output_limits(self):
        self.selection = {"private-name-4"}
        self.statuses[1][-1] = "budget-exhausted"
        for budget, signal in [(dict(maxCalls=1), "hostCalls"),
                               (dict(maxCalls=3, maxTotalTokens=3999), "hostReservation")]:
            self.config["budget"].update(budget)
            self.args.config.write_bytes(canonical(self.config))
            code, result = self.evaluate()
            self.assertEqual(4, code)
            self.assertEqual({signal: 1}, result["candidate"]["diagnosticsByOutcome"]["budgetExhausted"]["limitSignals"])
            self.args.out.unlink()

    def test_classification_uses_only_known_diagnostics_and_leaves_free_text_private(self):
        for reason, expected in [
                ("The source does not uniquely identify the retry placement.", "ambiguity"),
                ("The number of requested SOMETHING operations needs clarification or correction.", "ambiguity"),
                ("A local retry needs one unambiguous total and interval.", "ambiguity"),
                ("An ordered source operation requires one unambiguous occurrence.", "ambiguity"),
                ("Ambiguous source result identifier.", "ambiguity"),
                ("Ambiguous failure ownership.", "ambiguity"),
                ("Ambiguous service route assignment.", "ambiguity"),
                ("Ambiguous instruction for a returned value.", "ambiguity"),
                ("Ambiguous record tables for the requested fields.", "ambiguity"),
                ("An omitted input has no unambiguous source.", "ambiguity"),
                ("An omitted input has no unambiguous source. private", "refusal"),
                ("Ambiguous arbitrary provider text.", "refusal"),
                ("Insufficient remaining output budget for private details.", "budgetExhausted"),
                ("A user mentioned 'Insufficient remaining output budget for private details.'", "refusal")]:
            self.assertEqual(compare.outcome(dict(status=MISS, reason=reason)), expected)
        for code, expected in [("FIDELITY_AMBIGUOUS_PRODUCER", "ambiguity"), ("private", "incorrectPlan")]:
            review = dict(requirements=[dict(code=code)])
            self.assertEqual(compare.outcome(dict(status="properties-failed"), review), expected)

    def test_changed_evidence_is_never_scored(self):
        for mutate in [
                lambda r, s, p: r.update(mode="recheck"),
                lambda r, s, p: r.update(portfolioSha256="0" * 64),
                lambda r, s, p: r["trials"].pop(),
                lambda r, s, p: r["trials"][-1].update(id=r["trials"][-2]["id"]),
                lambda r, s, p: r.update(countsByStatus={PASS: 4}),
                lambda r, s, p: s.update(compilerDigest="b" * 64),
                lambda r, s, p: s["provider"].update(version="another"),
                lambda r, s, p: s["attempts"][0]["provider"].update(model="other"),
                lambda r, s, p: s["settings"].update(configSha256="b" * 64),
                lambda r, s, p: s.update(answers=["private"]),
                lambda r, s, p: s.update(repairCount=2),
                lambda r, s, p: s.update(status="provider-error"),
                lambda r, s, p: s["attempts"][-1].update(reason="Ambiguous failure ownership."),
                lambda r, s, p: s.update(reservedTokens=4000),
                lambda r, s, p: s["attempts"][0].update(reservedCostMicrousd=1),
                lambda r, s, p: s["attempts"][0].update(latencyMs=True),
                lambda r, s, p: s["attempts"][0].update(latencyMs=-1),
                lambda r, s, p: s["attempts"][0].pop("latencyMs"),
                lambda r, s, p: s["reportedUsage"].clear(),
                lambda r, s, p: [usage.update(output_tokens=201) for usage in
                                 (s["reportedUsage"][0], s["attempts"][0]["usage"])],
                lambda r, s, p: p["input"].update(capabilityCatalog=["different"]),
                lambda r, s, p: p["input"]["request"].update(userText="private alteration")]:
            with self.subTest(line=mutate.__code__.co_firstlineno):
                self.mutate = mutate
                self.assertEqual(self.evaluate(), (1, None))

    def test_compiler_request_for_user_decision_remains_an_ambiguity_and_blocks_a_pass(self):
        self.statuses[0] = [PASS] * 4
        self.statuses[1] = [PASS] * 3 + ["awaiting-user"]

        def pending(report, state, payload):
            state["pending"][0]["id"] = "1:decision-0"
            review = dict(exitCode=3, semanticAcceptance="accepted", diagnostics=[], reviewItems=[],
                          requestFidelity="unassessed", stage="INTENT_VALIDATION")
            state["attempts"][-1].update(status="reviewed", review=review)

        self.mutate = pending
        code, result = self.evaluate()
        self.assertEqual(4, code)
        self.assertEqual({"correct": 3, "ambiguity": 1}, result["candidate"]["countsByOutcome"])
        self.assertEqual({"compiler": 1}, result["candidate"]["diagnosticsByOutcome"]["ambiguity"]["terminalStages"])
        self.assertEqual(1, result["pairs"]["regressed"])
        self.args.out.unlink()

        def completed(report, state, payload):
            pending(report, state, payload)
            state["attempts"][-1]["review"].update(exitCode=0, graphDigest="a" * 64,
                                                   targetDisposition="not-requested")

        self.mutate = completed
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("pending-review-mismatch", self.diagnostic)

    def test_only_fixed_codes_leave_an_invalid_comparison(self):
        for status, reason, label in [
                ("provider-error", "process-timeout", "provider-timeout"),
                ("provider-error", "private text", "provider-error"),
                ("provider-budget-overrun", "private text", "provider-overrun"),
                ("private status", "private text", "invalid-trial")]:
            self.statuses[1][-1] = status
            self.mutate = lambda r, s, p: r["trials"][-1].update(reason=reason)
            self.assertEqual((1, None), self.evaluate())
            self.assertEqual(f"Comparison unavailable ({label}).\n", self.diagnostic)

    def test_infrastructure_errors_and_unknown_labels_cannot_be_counted_as_improvements(self):
        self.statuses[1] = [PASS] * 4
        for status in ("provider-error", "private error", "plan-simulated", "review-error"):
            with self.subTest(status=status):
                self.statuses[0][0] = status
                self.assertEqual(self.evaluate(), (1, None))

    def test_pass_row_requires_completed_compiler_review(self):
        self.statuses[1] = [PASS] * 4
        for mutate in [
                lambda r, s, p: s.update(status="provider-cannot-plan"),
                lambda r, s, p: s.update(pending=[dict(question="Which record?")]),
                lambda r, s, p: s["attempts"][-1]["review"].update(exitCode=3),
                lambda r, s, p: s["attempts"][-1]["review"].update(reviewItems=[dict(severity="HIGH")]),
                lambda r, s, p: s["attempts"][-1]["review"].update(semanticAcceptance="rejected"),
                lambda r, s, p: s["attempts"][-1]["review"].update(requestFidelity="violated")]:
            with self.subTest(line=mutate.__code__.co_firstlineno):
                self.mutate = mutate
                self.assertEqual(self.evaluate(), (1, None))
                self.assertRegex(self.diagnostic, "missing-review|session-mismatch")

    def test_attempts_and_final_score_must_match_retained_receipts(self):
        self.selection = {"private-name-2"}  # The candidate repairs a rejected draft.
        self.statuses[1] = [PASS] * 4
        for change in [
                lambda row, s: row.update(graphDigest="b" * 64),
                lambda row, s: row.update(proposalSha256="b" * 64),
                lambda row, s: row.update(planSetSha256="b" * 64),
                lambda row, s: s["attempts"][0]["review"].update(exitCode=0),
                lambda row, s: s["attempts"][1].update(id=s["attempts"][0]["id"]),
                lambda row, s: s["attempts"][1].update(requestSha256="b" * 64),
                lambda row, s: s["attempts"][0].update(responseSha256="b" * 64),
                lambda row, s: s["attempts"][1].update(proposalResponseSha256="b" * 64),
                lambda row, s: s["files"].pop("attempt-001/review/proposal-review.json"),
                lambda row, s: [usage.update(output_tokens=0)
                                for usage in (s["reportedUsage"][0], s["attempts"][0]["usage"])]]:
            with self.subTest(line=change.__code__.co_firstlineno):
                self.alter_ledger = change
                self.assertEqual((1, None), self.evaluate())

    def test_a_completed_trial_cannot_hide_a_later_dispatch(self):
        self.selection = {"private-name-2"}
        self.statuses[1] = [PASS] * 4

        def finish_first(report, state, payload):
            state["attempts"][0]["review"].update(exitCode=0, semanticAcceptance="accepted", graphDigest="b" * 64)

        self.mutate = finish_first
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("invalid-dispatch", self.diagnostic)

        def extra_dispatch(row, state):
            session = self.calls[-1][2] / row["id"] / "session"
            save(session, "attempt-002/provider-request.json", canonical({"extra": True}), state["files"])

        self.mutate = lambda report, state, payload: None
        self.alter_ledger = extra_dispatch
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("invalid-dispatch", self.diagnostic)

    def test_a_repair_must_preserve_static_inputs_and_match_the_previous_response_and_feedback(self):
        self.selection = {"private-name-2"}
        for mutation in [lambda inputs: inputs.update(userAnswers=["private"]),
                         lambda inputs: inputs.update(capabilityCatalog=["different"]),
                         lambda inputs: inputs.update(previousResponse=None),
                         lambda inputs: inputs["previousResponse"]["normalizedIntent"].update(revision=False),
                         lambda inputs: inputs["compilerFeedback"].update(diagnostics=[{"code": "private"}]),
                         lambda inputs: inputs.update(compilerFeedback=None)]:
            with self.subTest(line=mutation.__code__.co_firstlineno):
                self.alter_repair = mutation
                self.assertEqual((1, None), self.evaluate())
                self.assertIn("invalid-dispatch", self.diagnostic)

    def test_a_repeated_goal_repair_carries_only_the_host_correction(self):
        self.selection = {"private-name-2"}
        self.statuses[1][1] = PASS

        def echoed(report, state, payload):
            first = state["attempts"][0]
            first.pop("review")
            first.update(status="goal-repeated-as-question", reason="private dialogue correction", filteredRequestEcho=True)

        self.mutate = echoed
        self.alter_repair = lambda inputs: inputs.update(compilerFeedback=None)
        self.assertEqual((1, None), self.evaluate())
        self.alter_repair = lambda inputs: None
        code, result = self.evaluate()
        self.assertEqual(0, code)
        self.assertEqual(1, result["candidate"]["diagnosticsByOutcome"]["correct"]["repairs"])

    def test_live_usage_requires_both_integer_counters_even_when_ledger_and_response_agree(self):
        self.statuses[1] = [PASS] * 4
        for usage in ({}, dict(input_tokens=42), dict(output_tokens=0), dict(input_tokens=True, output_tokens=1),
                      dict(input_tokens=3, output_tokens=False), dict(input_tokens=1, output_tokens=1.5),
                      dict(input_tokens=1, output_tokens=1, cached_input_tokens=2)):
            with self.subTest(usage=usage):
                def incomplete(report, state, payload):
                    state["attempts"][-1]["usage"] = state["reportedUsage"][-1] = usage

                self.mutate = incomplete
                self.assertEqual(self.evaluate(), (1, None))

    def test_a_pass_cannot_replace_the_independent_criteria_or_contradict_their_verdict(self):
        self.statuses[1] = [PASS] * 4
        for change in [
                lambda row, criteria, review: row.update(unmet=["private-rule"]),
                lambda row, criteria, review: criteria["requirements"].pop(),
                lambda row, criteria, review: criteria["requirements"][0].update(check={"kind": "other"}),
                lambda row, criteria, review: review["requirements"].pop(),
                lambda row, criteria, review: review["requirements"][0].update(state="VIOLATED"),
                lambda row, criteria, review: review.update(graphDigest="d" * 64),
                lambda row, criteria, review: review.update(exitCode=3),
                lambda row, criteria, review: review.update(reviewItems=[dict(severity="REQUIRED")]),
                lambda row, criteria, review: review.update(unmetSourceRequirements=["private-source"]),
                lambda row, criteria, review: review.update(state="REVIEW_REQUIRED")]:
            with self.subTest(line=change.__code__.co_firstlineno):
                self.alter_review = change
                self.assertEqual((1, None), self.evaluate())
                self.assertIn("review-mismatch", self.diagnostic)

    def test_invalid_failing_assessments_cannot_manufacture_gains_or_regressions(self):
        self.selection = {"private-name-4"}
        self.statuses[1][-1] = "properties-failed"
        for mutation in [lambda row, rules, review: row.update(unmet=[]),
                         lambda row, rules, review: row["unmet"].append("ambiguous-operand:private"),
                         lambda row, rules, review: rules["requirements"][0].update(check={}),
                         lambda row, rules, review: review["requirements"][0].update(state="NOT_EVALUATED"),
                         lambda row, rules, review: review.update(state="REQUIREMENTS_SATISFIED"),
                         lambda row, rules, review: review.update(exitCode=0),
                         lambda row, rules, review: review.update(unmetChecks={}),
                         lambda row, rules, review: review.update(proposalSha256="a" * 64)]:
            with self.subTest(line=mutation.__code__.co_firstlineno):
                self.alter_review = mutation
                self.assertEqual((1, None), self.evaluate())
                self.assertIn("review-mismatch", self.diagnostic)
        self.alter_review = lambda row, rules, review: None
        self.statuses[0][-1] = "plan-outcomes-failed"  # No probe was specified.
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("review-mismatch", self.diagnostic)

    def test_a_satisfied_compiler_review_cannot_hide_a_local_field_or_count_violation(self):
        self.selection = {"private-name-4"}
        self.statuses = [[PASS] * 4, [PASS] * 4]
        self.case["allowedParameters"] = {"VERIFY": ["allowed"]}
        self.operation_params = {"private": "unexpected"}
        self.args.portfolio.write_bytes(canonical(dict(formatVersion=1, scenarios=[self.case])))
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("review-mismatch", self.diagnostic)
        self.operation_params = {}
        self.case["declaredCounts"] = self.case.pop("counts")
        self.case["declaredCounts"]["VERIFY"] = 2
        self.args.portfolio.write_bytes(canonical(dict(formatVersion=1, scenarios=[self.case])))
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("review-mismatch", self.diagnostic)

    def test_simulation_must_reproduce_the_same_effects_not_only_the_world_count(self):
        self.selection = {"private-name-4"}
        self.case["planProbe"] = "readiness"
        self.args.portfolio.write_bytes(canonical(dict(formatVersion=1, scenarios=[self.case])))
        self.statuses[1][-1] = "plan-simulated"
        observation = dict(worlds=[dict(event="private")])

        def persist_effects(row, state):
            folder = self.calls[-1][2] / row["id"]
            row["simulatedWorlds"] = 1
            (folder / "plan-outcomes.json").write_bytes(canonical(observation))

        self.alter_ledger = persist_effects
        with patch("evaluate_goal_scenarios.probe_plan", return_value=dict(worlds=[dict(event="different")])):
            self.assertEqual((1, None), self.evaluate())
            self.assertIn("review-mismatch", self.diagnostic)
        with patch("evaluate_goal_scenarios.probe_plan", return_value=observation):
            code, result = self.evaluate()
            self.assertEqual(0, code)
            self.assertEqual({"simulation": 1}, result["candidate"]["diagnosticsByOutcome"]["correct"]["terminalStages"])

    def test_public_evaluation_and_paired_recheck_agree_on_review_and_local_counts(self):
        saved = self.args.out.parent / "saved"
        saved.mkdir()
        request = dict(userText="private check", mode="DRAFT", context={})
        criteria = dict(request=request, requirements=[])
        for name, value in [("request", request), ("state", {}), ("proposal", {}), ("plan", {"workflows": []})]:
            (saved / (name + ".json")).write_bytes(canonical(value))
        proposed = dict(status="plan-ready-for-review", graphDigest="a" * 64, evidenceKind="live",
                        planFile=str(saved / "plan.json"), proposalFile=str(saved / "proposal.json"))
        reviewed = dict(state="REQUIREMENTS_SATISFIED", graphDigest=proposed["graphDigest"], requirements=[], reviewItems=[],
                        requirementsSha256=digest(canonical(criteria)), proposalSha256=digest(canonical({})),
                        planSetSha256=digest(canonical({"workflows": []})), exitCode=0)
        for index, (process_code, declared, expected) in enumerate([(0, None, PASS), (0, {"VERIFY": 1}, "properties-failed"),
                                                                    (3, None, "review-error")]):
            with patch.object(scenarios, "call", side_effect=[(3, canonical(proposed), ""),
                                                                (process_code, canonical(reviewed), "")]):
                row = scenarios.trial("flow-author", saved.parent / str(index), None, criteria, None,
                                      declared=declared, saved=saved)
            self.assertEqual(expected, row["status"])
            if declared:
                self.assertEqual(["declared-operation-counts"], row["unmet"])

    def test_a_premature_limit_or_unchanged_result_cannot_create_a_gain(self):
        self.selection = {"private-name-4"}
        self.statuses[1] = [PASS] * 4
        self.statuses[0][-1] = "budget-exhausted"
        self.assertEqual((1, None), self.evaluate())
        self.config["budget"].update(maxCalls=1)
        self.args.config.write_bytes(canonical(self.config))
        self.assertEqual(0, self.evaluate()[0])
        self.args.out.unlink()

        self.config["budget"].update(maxCalls=3, maxRepairs=2)
        self.args.config.write_bytes(canonical(self.config))
        self.statuses[0][-1] = "repair-limit"
        self.assertEqual((1, None), self.evaluate())
        self.statuses[0][-1] = "unchanged-proposal"
        self.assertEqual(0, self.evaluate()[0])
        self.args.out.unlink()

        self.repeat = False
        self.assertEqual((1, None), self.evaluate())
        self.assertIn("session-mismatch", self.diagnostic)

    def test_refuse_non_plan_portfolios_before_running_providers(self):
        self.case["target"] = "private-target"
        self.args.portfolio.write_bytes(canonical(dict(formatVersion=1, scenarios=[self.case])))
        self.assertEqual(self.evaluate(), (1, None))
        self.assertEqual(self.calls, [])
