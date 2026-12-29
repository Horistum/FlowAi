# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import copy
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host import infrastructure as scope, session
from authoring_host.contracts import canonical, digest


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

    def test_exact_target_ids_precede_only_unambiguous_normalized_spellings(self):
        self.source["orchestrationTarget"] = None
        self.inventory["scopeTargets"] = ["dispatch", "dispatchfile", "Build-Hub", "build_hub", "Review-Lane",
                                          "Portable", "portable"]
        for answer in self.inventory["scopeTargets"]:
            with self.subTest(answer=answer):
                result = self.review(("scope-target", answer))
                self.assertEqual(answer, result["scope"]["orchestrationTarget"])
        self.assertEqual("Review-Lane", self.review(("scope-target", "review lane"))["scope"]["orchestrationTarget"])
        for answer in ("Build hub", "build-hub", "PORTABLE", "review-lanefile", "dispatchfilefile", "dispatch-", "unknown"):
            with self.subTest(answer=answer), self.assertRaises(scope.InvalidScopeAnswer):
                self.review(("scope-target", answer))

    def test_old_target_answers_are_read_only_in_the_captured_inventory(self):
        self.source["orchestrationTarget"] = None
        packet = {"answers": [{"id": "scope-target", "answer": "Dispatchfile"}]}
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "contracts.json").write_bytes(canonical({**self.inventory, "infrastructureGoal": self.source}))
            (root / "scope-answer-1.json").write_bytes(canonical(packet))
            state = {"files": {"scope-answer-1.json": digest(canonical(packet))}}
            self.assertEqual("dispatch", session._scope_review(root, state)["scope"]["orchestrationTarget"])
            with self.assertRaises(scope.InvalidScopeAnswer):
                session._scope_review(root, {"files": {}}, packet["answers"])
            self.assertEqual(canonical(packet), (root / "scope-answer-1.json").read_bytes())

    def test_continuation_does_not_redirect_a_recorded_answer_to_a_new_adapter(self):
        self.source["orchestrationTarget"] = None
        captured = {**self.inventory, "infrastructureGoal": self.source}
        request = {"userText": "ส่งข้อความถึงทีม"}
        answers = [("scope-target", "Dispatchfile"), ("scope-input-options", "{}"), ("scope-input-receipt", "false")]
        previous = self.review(("scope-target", "dispatch"), *answers[1:])
        self.assertEqual(scope.READY, previous["status"])
        files = {"request.json": request, "contracts.json": captured}
        for number, (question, answer) in enumerate(answers, 1):
            files[f"scope-answer-{number}.json"] = dict(runId="old", reviewerId="operator",
                                                      answers=[dict(id=question, answer=answer)])
        state = dict(runId="old", hostVersion="bounded-authoring-host/6", status=scope.READY, provider=None,
                     infrastructureReview=previous, files={name: digest(canonical(value)) for name, value in files.items()})
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name, value in {**files, "state.json": state}.items():
                (root / name).write_bytes(canonical(value))
            history, _ = session._restore_scope(root, canonical(request), dict(self.source), captured)
            self.assertEqual("Dispatchfile", history[0]["answers"][0]["answer"])
            changed = {**captured, "scopeTargets": ["dispatch", "dispatchfile"]}
            with self.assertRaisesRegex(scope.HostError, "inventory has changed"):
                session._restore_scope(root, canonical(request), dict(self.source), changed)

    def test_legacy_replay_has_only_the_original_decision_and_cannot_invent_a_new_catalog(self):
        self.source["orchestrationTarget"] = None
        previous = self.review(("scope-target", "dispatch"), ("scope-input-options", "{}"),
                               ("scope-input-receipt", "false"))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            contracts = dict(infrastructureGoal=self.source, moduleBindings=[self.action])
            (root / "contracts.json").write_bytes(canonical(contracts))
            packet = dict(answers=[dict(id="scope-target", answer="Dispatchfile"),
                                   dict(id="scope-input-options", answer="{}"),
                                   dict(id="scope-input-receipt", answer="false")])
            (root / "scope-answer-1.json").write_bytes(canonical(packet))
            state = {"infrastructureReview": previous, "files": {"scope-answer-1.json": digest(canonical(packet))}}
            self.assertEqual(previous, session._scope_review(root, state))
            self.assertNotIn("scopeTargets", scope.loads((root / "contracts.json").read_bytes()))
            with self.assertRaisesRegex(scope.HostError, "target inventory"):
                session._scope_review(root, {"files": {}}, [dict(id="scope-target", answer="dispatch")])
            with self.assertRaisesRegex(scope.HostError, "target inventory"):
                scope.assess(self.source, contracts, [])

    def test_explicit_scope_binds_the_same_operations_across_languages(self):
        self.inventory["scopeTargets"] = ["DispatchLane", "portable"]
        declarations = [dict(uses="messenger.deliver", capability="NOTIFY",
                             inputs=dict(channel=channel, receipt=False, options={})) for channel in ("Red", "Blue")]
        source = dict(implementation="messenger", cluster="Office")
        for target, expected in (("DispatchLane", "DispatchLane"), ("portable", "portable"), (":portable", None)):
            answers = [dict(id="scope-cluster-role", answer="runner"), dict(id="step-1-scope-target", answer=target)]
            reference = None
            for prose in ("Po uzávěrce informuj obě směny.", "閉店後に両方のチームへ連絡してください。", "أبلغ الفريقين بعد الإغلاق."):
                with self.subTest(target=target, prose=prose):
                    captured = scope.capture(source, None, None, self.inventory["scopeTargets"], declarations, prose)
                    scope.retain_named_fields(captured, self.inventory["moduleBindings"], prose)
                    result = scope.assess(captured, self.inventory, answers)
                    self.assertEqual(scope.READY, result["status"])
                    steps = result["scope"]["operations"]
                    self.assertEqual([expected, expected], [step["orchestrationTarget"] for step in steps])
                    self.assertEqual([row["inputs"] for row in declarations], [step["parameters"] for step in steps])
                    self.assertEqual([row["uses"] for row in declarations], [step["selectedBinding"] for step in steps])
                    if reference is None:
                        reference = result
                    self.assertEqual(reference, result)


class ScopedSequenceTests(unittest.TestCase):
    def setUp(self):
        self.repository = "https://github.com/field-ops/report-pack.git"
        self.branch = "release/audit-27"
        self.source = {"cluster": "Praha", "implementation": "git", "operation": None, "managedResource": None,
                       "clusterRole": None, "clusterState": None, "orchestrationTarget": "jenkins"}
        def binding(name, cap, fields):
            return {"uses": name, "capabilities": [cap], "inputs": fields, "requiredInputs": [], "sensitiveInputs": [],
                    "requiredSystemConfig": {name.split(".")[0]: []}, "literalKinds": {"text": ["text"]}}
        self.contracts = {"moduleBindings": [binding("git.checkout", "CHECKOUT", {"url": "text", "branch": "text"}),
                                              binding("helm.upgrade", "DEPLOY", {"chart": "text", "namespace": "text"})],
                          "scopeTargets": ["jenkins"], "capabilityCatalog": [{"capability": c} for c in ("CHECKOUT", "DEPLOY")]}
        self.declarations = [{"uses": "git.checkout", "capability": "CHECKOUT",
                              "inputs": {"url": self.repository, "branch": self.branch}},
                             {"uses": "helm.upgrade", "capability": "DEPLOY", "inputs": {"chart": "./chart", "namespace": "audit"}}]

    def review(self, source, *answers):
        return scope.assess(source, self.contracts, [{"id": key, "answer": value} for key, value in answers])

    def test_original_operands_survive_free_prose_and_refuse_substitutions(self):
        prose = f"Připrav ruční checkout repozitáře {self.repository} z větve {self.branch} pro audit."
        source = scope.capture(self.source, None, None, ["jenkins"], original_prose=prose)
        role = ("scope-cluster-role", "runner to checkout url " + self.repository)
        pending = self.review(source, role)
        self.assertEqual("scope-named-inputs", pending["questions"][0]["id"])
        self.assertIn(self.branch, pending["questions"][0]["question"])
        for wrong in ("{}", '{"branch":"main"}'):
            with self.assertRaises(scope.InvalidScopeAnswer):
                self.review(source, role, ("scope-named-inputs", wrong))
        complete = self.review(source, role, ("scope-named-inputs", '{"branch":"release/audit-27"}'))
        self.assertEqual(scope.READY, complete["status"])
        self.assertEqual(self.declarations[0]["inputs"], complete["scope"]["parameters"])

    def test_unmapped_resource_must_select_a_field(self):
        source = {**self.source, "operation": "checkout", "managedResource": "repository " + self.repository,
                  "clusterRole": "runner", "clusterState": "existing"}
        self.assertEqual(self.review(source)["questions"][0]["id"], "scope-resource-field")
        resolved = self.review(source, ("scope-resource-field", "url"))
        self.assertEqual(resolved["scope"]["parameters"], {"url": self.repository})

    def test_sequence_collects_installed_actions_and_checks_the_compiled_edges(self):
        entry = ("scope-cluster-role", "runner sequence")
        answers = [entry]
        for index, item in enumerate(self.declarations, 1):
            answers.append((f"scope-step-{index}", scope.canonical(item).decode()))
        result = self.review(self.source, *answers, ("scope-step-3", "done"))
        self.assertEqual(scope.READY, result["status"])
        steps = result["scope"]["operations"]
        self.assertEqual([row["selectedBinding"] for row in steps], ["git.checkout", "helm.upgrade"])
        nodes = [dict(kind="task", id=str(i), dependencies=[] if i == 0 else [str(i-1)], module=d["uses"].split(".")[0],
                      action=d["uses"].split(".")[1], semanticCapability=d["capability"],
                      inputs={k: scope.canonical(v) for k, v in d["inputs"].items()}) for i, d in enumerate(self.declarations)]
        plan = {"workflows": [{"canonicalPlan": {"nodes": nodes}}]}
        self.assertIsNone(scope.candidate_mismatch(result["scope"], plan))
        nodes[1]["dependencies"] = []
        self.assertIsNotNone(scope.candidate_mismatch(result["scope"], plan))
        nodes[1]["dependencies"] = ["0"]
        del nodes[1]["inputs"]["namespace"]
        self.assertIsNotNone(scope.candidate_mismatch(result["scope"], plan))
        with self.assertRaises(scope.HostError):
            self.review(self.source, entry, ("scope-step-1", '{"uses":"git.checkout","capability":"CHECKOUT","inputs":{"token":"secret"}}'))

    def test_source_resource_and_tool_constraints_also_apply_to_declared_steps(self):
        source = {**self.source, "operation": "checkout", "managedResource": "url " + self.repository,
                  "clusterRole": "runner", "clusterState": "existing"}
        wrong = copy.deepcopy(self.declarations)
        wrong[0]["inputs"]["url"] = "https://example.org/incorrect.git"
        with self.assertRaises(scope.HostError):
            self.review(scope.capture(source, None, None, ["jenkins"], wrong))
        self.assertEqual(scope.READY, self.review(scope.capture(source, None, None, ["jenkins"], self.declarations))["status"])

    def test_large_declared_and_interactive_sequences_keep_every_step_and_producer(self):
        self.contracts["moduleBindings"][0]["requiredOutputs"] = ["path"]
        self.contracts["moduleBindings"][0]["outputs"] = {"path": "text"}
        steps = [{"uses": "git.checkout", "capability": "CHECKOUT", "inputs": {"url": self.repository, "branch": f"release/{i}"}}
                 for i in range(1, 24)]
        steps.append({"uses": "helm.upgrade", "capability": "DEPLOY", "inputs": {"namespace": "audit"},
                      "valueFrom": {"chart": {"step": 17, "output": "path"}}})
        source = scope.capture(self.source, None, None, ["jenkins"], steps)
        scope.validate_declarations(source, self.contracts)
        declared = self.review(source, ("scope-cluster-role", "runner"))
        answers = [(f"scope-step-{i}", scope.canonical(step).decode()) for i, step in enumerate(steps, 1)]
        interactive = self.review(self.source, ("scope-cluster-role", "runner sequence"), *answers, ("scope-step-25", "done"))
        self.assertEqual(scope.READY, declared["status"])
        self.assertEqual(declared, interactive)
        operations = declared["scope"]["operations"]
        self.assertEqual([step["inputs"] for step in steps], [op["parameters"] for op in operations])
        self.assertEqual(steps[-1]["valueFrom"], operations[-1]["valueFrom"])
        steps[16]["valueFrom"] = {"branch": {"step": 18, "output": "path"}}
        del steps[16]["inputs"]["branch"]
        with self.assertRaisesRegex(scope.HostError, "preceding producer"):
            scope.validate_declarations(source, self.contracts)

    def test_typed_reference_needs_a_matching_native_expression_and_value_edge(self):
        self.contracts["moduleBindings"][0]["requiredOutputs"] = ["path"]
        self.contracts["moduleBindings"][0]["outputs"] = {"path": "text", "ok": "boolean"}
        first, second = copy.deepcopy(self.declarations)
        second["inputs"].pop("chart")
        second["valueFrom"] = {"chart": {"step": 1, "output": "path"}}
        source = {**self.source, "clusterRole": "runner"}
        get = lambda: self.review(scope.capture(source, None, None, ["jenkins"], [first, second]))["scope"]
        captured = get()
        first_node = {"id": "a", "module": "git", "action": "checkout", "resultName": "fetched",
                      "semanticCapability": "CHECKOUT", "inputs": {k: scope.canonical(v) for k, v in first["inputs"].items()}}
        second_node = {"id": "b", "module": "helm", "action": "upgrade", "semanticCapability": "DEPLOY", "dependencies": ["a"],
                       "inputs": {"chart": "fetched.path", "namespace": '"audit"'}}
        edge = {"sourceNodeId": "a", "targetNodeId": "b", "kind": "VALUE", "resolution": "RESOLVED", "channel": "fetched"}
        plan = {"workflows": [{"canonicalPlan": {"nodes": [first_node, second_node], "dependencyRelations": [edge]}}]}
        self.assertIsNone(scope.candidate_mismatch(captured, plan))
        edge["resolution"] = "AMBIGUOUS"
        self.assertIsNotNone(scope.candidate_mismatch(captured, plan))
        edge["resolution"] = "RESOLVED"
        second_node["inputs"]["chart"] = '"fetched.path"'
        self.assertIsNotNone(scope.candidate_mismatch(captured, plan))
        for field in ("ok", "other"):
            second["valueFrom"]["chart"]["output"] = field
            with self.assertRaisesRegex(scope.HostError, "unavailable or has an incompatible"):
                get()
        second["valueFrom"]["chart"] = {"step": 2, "output": "path"}
        with self.assertRaisesRegex(scope.HostError, "preceding producer"):
            get()

    def test_explicit_assignments_remain_ordered_tuples_across_modules(self):
        def review(prose, operations):
            source = scope.capture(dict(self.source, clusterRole="runner", clusterState="existing"),
                                   None, None, ["jenkins"], operations, prose)
            scope.retain_named_fields(source, self.contracts["moduleBindings"], prose)
            return self.review(source)["status"]

        clauses = ['url="https://lab.invalid/v2?a=1&branch=test" branch=main',
                   'chart=./rain namespace="East Gate"', 'branch=frost url=https://lab.invalid/a']
        steps = [dict(self.declarations[0], inputs=dict(url="https://lab.invalid/v2?a=1&branch=test", branch="main")),
                 dict(self.declarations[1], inputs=dict(chart="./rain", namespace="East Gate")),
                 dict(self.declarations[0], inputs=dict(branch="frost", url="https://lab.invalid/a"))]
        for separator in [". ", "; ", " then ", " potom ", " dann ", "\n", " 并且 ", " => ", " later_42 "]:
            original = separator.join(clauses)
            self.assertEqual(review(original, steps), scope.READY)
            for crossed in ([steps[2], steps[1], steps[0]], [steps[0], steps[2], steps[1]]):
                self.assertEqual(review(original, crossed), scope.BLOCKED)
            self.assertEqual(review(original + separator + clauses[-1], steps), scope.BLOCKED)
            self.assertEqual(review(original, steps + [steps[-1]]), scope.BLOCKED)
            self.assertEqual(review(original + separator + clauses[-1], steps + [steps[-1]]), scope.READY)
            for field in ("branch", "url"):
                mutant = copy.deepcopy(steps)
                first, last = mutant[0]["inputs"], mutant[-1]["inputs"]
                first[field], last[field] = last[field], first[field]
                self.assertEqual(review(original, mutant), scope.BLOCKED)

    def test_adjacent_fields_need_a_common_owner_and_keep_quoted_text_opaque(self):
        labels = self.contracts["moduleBindings"]
        def capture(prose):
            source = scope.capture(self.source, None, None, ["jenkins"], original_prose=prose)
            scope.retain_named_fields(source, labels, prose)
            return source

        # No punctuation or connective separates the two module-specific sets.
        original = 'url="https://lab.invalid/v2?branch=other", branch=Blue chart=charts/x namespace="West Gate"'
        rows = [dict(url="https://lab.invalid/v2?branch=other", branch="Blue"), dict(chart="charts/x", namespace="West Gate")]
        self.assertEqual(rows, capture(original)["operandRows"])
        for text in ("'branch=other'", '"url=/outside branch=production"', '`namespace=ignored`'):
            with self.subTest(text=text):
                self.assertEqual(rows, capture(text + " " + original)["operandRows"])
        self.assertEqual([dict(url="/A", branch="Night")], capture("url /A and branch Night.")["operandRows"])
        self.assertEqual([dict(branch="Blue")], capture("Other label: branch=Blue")["operandRows"])

    def test_operator_role_grammar_preserves_legacy_qualifiers_without_reclassifying_work(self):
        for answer in ("runner", "runner the cluster", "runner an existing cluster"):
            result = self.review(self.source, ("scope-cluster-role", answer + " to CHECKOUT url " + self.repository))
            self.assertEqual(result["status"], scope.READY)
            self.assertEqual(result["scope"]["parameters"], {"url": self.repository})
            self.assertEqual(result["scope"]["clusterRole"], "runner")
        for answer in ("reuse existing cluster to checkout url A then deploy B", "create existing cluster",
                       "runner a new cluster", "reuse to", "provision to checkout url A", "manage-existing cluster"):
            with self.subTest(answer=answer), self.assertRaises(scope.InvalidScopeAnswer):
                self.review(self.source, ("scope-cluster-role", answer))

    def test_order_is_rebuilt_from_the_original_request_for_legacy_scope_files(self):
        prose = "url=/a branch=blue. Then url=/b branch=green."
        rows = [dict(self.declarations[0], inputs=dict(url="/a", branch="green")),
                dict(self.declarations[0], inputs=dict(url="/b", branch="blue"))]
        source = scope.capture(dict(self.source, clusterRole="runner", clusterState="existing"),
                               None, None, ["jenkins"], rows, prose)
        # A saved column-only capture can satisfy every individual field with the wrong pair.
        source["fieldEvidence"] = dict(url=["/a", "/b"], branch=["blue", "green"])
        self.assertEqual(self.review(source)["status"], scope.READY)
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "request.json").write_bytes(canonical(dict(userText=prose)))
            (root / "contracts.json").write_bytes(canonical(dict(self.contracts, infrastructureGoal=source)))
            result = session._scope_review(root, {"files": {}})
            self.assertEqual(result["status"], scope.BLOCKED)

    def test_named_optional_field_must_be_bound_even_without_path_punctuation(self):
        prose = "Install our chart in namespace audit."
        source = scope.capture({**self.source, "implementation": "helm"}, None, None, ["jenkins"], original_prose=prose)
        scope.retain_named_fields(source, self.contracts["moduleBindings"], prose)
        role = ("scope-cluster-role", "runner to deploy chart ledger")
        self.assertEqual(self.review(source, role)["questions"][0]["id"], "scope-named-inputs")
        for answer in ("{}", '{"namespace":"production"}'):
            with self.assertRaises(scope.InvalidScopeAnswer):
                self.review(source, role, ("scope-named-inputs", answer))
        result = self.review(source, role, ("scope-named-inputs", '{"namespace":"audit"}'))
        self.assertEqual(result["scope"]["parameters"], {"chart": "ledger", "namespace": "audit"})
        quoted = "Use chart `ledger.`."
        source = scope.capture({**self.source, "implementation": "helm"}, None, None, ["jenkins"], original_prose=quoted)
        scope.retain_named_fields(source, self.contracts["moduleBindings"], quoted)
        self.assertEqual(source["fieldEvidence"], {"chart": ["ledger."]})

    def test_old_completed_scope_reconfirms_omitted_branch_and_compares_recorded_binding_fields(self):
        request = {"userText": f"Checkout {self.repository}, branch {self.branch}.",
                   "context": {"operationScope": {"subject": "Praha", "implementation": "git"}}}
        old_source = scope.capture(self.source, None, None, ["jenkins"])
        old = {**self.contracts, "infrastructureGoal": old_source}
        packet = {"runId": "old", "reviewerId": "operator",
                  "answers": [{"id": "scope-cluster-role", "answer": "runner to checkout url " + self.repository}]}
        previous = scope.assess(old_source, old, packet["answers"])
        self.assertEqual(previous["status"], scope.READY)
        current_source = scope.capture(self.source, None, None, ["jenkins"], original_prose=request["userText"])
        updated = copy.deepcopy(old)
        updated["moduleBindings"][0]["outputs"] = {"path": "text"}
        scope.retain_named_fields(current_source, updated["moduleBindings"], request["userText"])
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            files = {"request.json": request, "contracts.json": old, "scope-answer-1.json": packet}
            state = {"runId": "old", "hostVersion": "bounded-authoring-host/6", "status": scope.READY, "provider": None,
                     "infrastructureReview": previous, "files": {name: digest(canonical(value)) for name, value in files.items()}}
            for name, value in {**files, "state.json": state}.items():
                (folder / name).write_bytes(canonical(value))
            _, restored = session._restore_scope(folder, canonical(request), current_source, updated)
            pending = scope.assess(current_source, updated, restored)
            self.assertEqual(pending["questions"][0]["id"], "scope-named-inputs")
            self.assertIn(self.branch, pending["questions"][0]["question"])
            updated["moduleBindings"][0]["inputs"].pop("url")
            with self.assertRaisesRegex(scope.HostError, "selected action changed"):
                session._restore_scope(folder, canonical(request), current_source, updated)
