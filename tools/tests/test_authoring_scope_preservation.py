# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise clause ownership across source projections, sketches and input corrections."""
import json
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_catalog_author import inputs, Model, grammar_stub, SCOPE
from catalog_author import ControlSelection, RequestedOperations, catalog_completion, catalog_draft
from operation_graph import Call, Region
from source_control_review import review_control_policy
from source_sequence import source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def fixture(text):
    data = inputs()
    data["input"]["request"]["userText"] = text
    return catalog_draft(StagedDialogue(data))


def complete(data, replies):
    model = Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
    with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
        proposal, _, _ = catalog_completion(model, data, 4096)
    return proposal["normalizedIntent"]["workflows"][0]["body"]


class ScopePreservationTests(TestCase):
    def setUp(self):
        self.text = ("Sample reader-9 up to 3 attempts 8 seconds apart. On failure deliver to relay-3 and recover. "
                     "Sample reader-5 up to 2 attempts 5 seconds apart. On failure deliver to relay-4 and fail the run.")
        self.draft = fixture(self.text)
        self.clauses = ClauseSelection(self.draft.dialogue).clauses

    def test_only_a_failure_attached_to_the_same_handler_can_resolve_an_overlapping_branch(self):
        dialogue = self.draft.dialogue
        selection = RequestedOperations(dialogue)
        branch, failure = "returned boolean branch", "failure-only work"
        packet = dict(SCOPE, **{"bounded retry": "c1", failure: "c2", branch: "c2"})
        for choice in ("previous operation failed", "value returned by an operation", "unclear"):
            ask = Mock(return_value={"condition": choice})
            result = ControlSelection.resolve_controls(packet, self.clauses, dialogue, selection, ask)
            self.assertIn(failure, result["controls"])
            self.assertIn("bounded retry", result["controls"])
            self.assertEqual(choice != "previous operation failed", branch in result["controls"])
        for owner in ("absent", "c4"):
            ask = Mock(return_value={"condition": "previous operation failed"})
            with self.assertRaises(ValueError):
                ControlSelection.resolve_controls({**packet, failure: owner}, self.clauses, dialogue, selection, ask)

    def test_repair_grammar_keeps_the_confirmed_order_limits_and_handler_exits(self):
        from operation_graph import ForEach
        blocks = tuple(Region((Region((Call("SAMPLE", self.clauses[work]),), retry=bounds),),
                              (Call("DELIVER", self.clauses[handler]),), disposition)
                       for work, handler, bounds, disposition in (
                           ("c1", "c2", (3, 8), "recover"), ("c3", "c4", (2, 5), "propagate")))
        for manual in (False, True):
            active = ["bounded retry", "failure-only work"] + (["on-demand workflow start"] if manual else [])
            narrowed = ControlSelection.project(self.draft, {}, {"controls": active})
            def root(program):
                rules = dict(line.split(" ::= ", 1) for line in narrowed.grammar(
                    program=program, source_literals=True).splitlines())
                return rules["root"]
            self.assertIn("block-", root(None))
            self.assertEqual(root(None), root((ForEach((), blocks),)))
            for order in (blocks, blocks[::-1]):
                rule = root(order)
                self.assertEqual(manual, "on_demand_start" in rule)
                self.assertNotIn("block-", rule)
                self.assertIn("| decision", rule)
                self.assertNotIn("reader-9", rule)
                self.assertEqual(2, rule.count('"SAMPLE("'))
                self.assertEqual(2, rule.count('"DELIVER("'))
                self.assertEqual(1, rule.count("raise"))
                self.assertEqual(2, rule.count("except Failure:"))
                self.assertEqual(4, rule.count('(variable " = ")?'))
                first = order[0].disposition == "recover"
                self.assertEqual(first, rule.index("delay=8") < rule.index("delay=5"))
                self.assertEqual(first, rule.index("raise") > rule.index("delay=8"))

    def test_binding_failure_keeps_actual_repair_decoder_and_postcheck_on_the_same_tree(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample isle-98 for at most 5 attempts 7 seconds apart. On failure deliver to pier-41 and recover.")
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        selected = {"retry_c1": {"work": "SAMPLE", "workClause": "c1",
                                 "onExhaustion": "DELIVER", "exhaustionClause": "c2"}}
        correct = ('try:\n    with retry(attempts=5, delay=7):\n        SAMPLE(resource="isle-98")\n'
                   'except Failure:\n    DELIVER(destination="pier-41")')
        rejected = 'SAMPLE(resource="isle-98")\nDELIVER(destination="pier-41")'
        replies = [scope, selected, {"resource": "invented"}, {"s1": {"resource": {"quote": "invented"}}},
                   rejected, "SAMPLE(resource)\nDELIVER(destination)", correct, {"retry_c1": "region2"},
                   {"c1": "satisfied", "c2": "satisfied"}]
        model = Model([v if isinstance(v, str) else json.dumps(v) for v in replies])
        grammar = grammar_stub()
        grammar.from_string = lambda text, verbose: text
        with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar)}):
            result, _, _ = catalog_completion(model, data, 4096)
        repairs = [call["grammar"] for call in model.calls if isinstance(call.get("grammar"), str)]
        self.assertEqual(2, len(repairs))
        for grammar in repairs:
            root = dict(line.split(" ::= ", 1) for line in grammar.splitlines())["root"]
            self.assertIn("with retry(attempts=5, delay=7)", root)
            self.assertIn("except Failure:", root)
            self.assertNotIn("raise", root)
        region, = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("recover", region["disposition"])
        self.assertEqual("pier-41", region["onFailure"][0]["params"]["destination"])

    def test_partial_projection_must_leave_room_for_an_earlier_independent_command(self):
        draft = fixture("Sample plaza-9. Sample pulse-7 up to 3 attempts 8 seconds apart. "
                        "On failure deliver to relay-32 and recover.")
        clauses = ClauseSelection(draft.dialogue).clauses
        narrow = {"retry_c2": {"work": "SAMPLE", "workClause": "c2",
                               "onExhaustion": "DELIVER", "exhaustionClause": "c3"}}
        partial = {"ordinary": [{"operation": "SAMPLE", "clause": "c2", "policy": "retry_c2"}],
                   "onFailure": [{"operation": "DELIVER", "clause": "c3"}]}
        selection = RequestedOperations(draft.dialogue)
        args = draft, selection, {"SAMPLE", "DELIVER"}, clauses, False
        self.assertIsNone(source_sequence(*args, Mock(side_effect=[narrow, partial]),
                                         protected=True, policies=draft.source_retries))
        self.assertIsNone(selection.expected_program)
        partial["ordinary"].insert(0, {"operation": "SAMPLE", "clause": "c1", "policy": "once"})
        wrong = dict(partial, ordinary=[dict(partial["ordinary"][0], policy="retry_c2"),
                                        dict(partial["ordinary"][1], policy="once")])
        self.assertIsNone(source_sequence(*args, Mock(side_effect=[narrow, wrong]),
                                         protected=True, policies=draft.source_retries))
        self.assertIsNone(selection.expected_program)
        model = Mock(side_effect=[narrow, partial, {"resource": "plaza-9"}, {"resource": "pulse-7"},
                                  {"destination": "relay-32", "content": None}])
        proposal, names = source_sequence(*args, model, protected=True, policies=draft.source_retries)
        selection.check(proposal["normalizedIntent"], names)
        first, retry = proposal["normalizedIntent"]["workflows"][0]["body"][0]["body"]
        self.assertEqual("plaza-9", first["params"]["resource"])
        self.assertEqual("pulse-7", retry["body"][0]["params"]["resource"])

    def test_crossed_local_exhaustion_actions_cannot_be_frozen_by_the_full_reader(self):
        blocks = [{"ordinary": [{"operation": "SAMPLE", "clause": work, "policy": "retry_" + work}],
                   "onFailure": [{"operation": "DELIVER", "clause": action}]}
                  for work, action in (("c1", "c4"), ("c3", "c2"))]
        selection = RequestedOperations(self.draft.dialogue)
        with self.assertRaisesRegex(ValueError, "local failure"):
            source_sequence(self.draft, selection, {"SAMPLE", "DELIVER"}, self.clauses, False,
                            Mock(side_effect=[{}, {"blocks": blocks}]), protected=True, policies=self.draft.source_retries)
        self.assertIsNone(selection.expected_program)

    def test_sketch_review_restores_outcomes_only_for_the_owning_operations(self):
        for left, right in (("relay-3", "relay-4"), ("relay-4", "relay-3")):
            program = "".join(f'try:\n    with retry_{key}():\n        SAMPLE("{item}")\n'
                              f'except Failure:\n    DELIVER("{destination}")\n'
                              for key, item, destination in (("c1", "reader-9", left), ("c3", "reader-5", right)))
            proposal = self.draft.read(program)
            review = Mock(side_effect=[{"retry_c1": "region2", "retry_c3": "region4"}])
            if left != "relay-3":
                with self.assertRaisesRegex(ValueError, "local failure"):
                    review_control_policy(proposal, self.draft, self.clauses, review)
                continue
            review_control_policy(proposal, self.draft, self.clauses, review)
            regions = proposal["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual(["recover", "propagate"], [region["disposition"] for region in regions])

    def test_a_confirmed_outline_survives_an_ungrounded_first_extraction(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample north-88 up to 3 attempts 5 seconds apart. On failure deliver to box-16 and recover.")
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}),
                   {"retry_c1": {"workClause": "c1", "work": "SAMPLE",
                                 "exhaustionClause": "c2", "onExhaustion": "DELIVER"}},
                   {"resource": "invented"}, {"s1": {"resource": {"quote": "north-88"}}},
                   {"s2": {"destination": {"quote": "box-16"}}}, {"c1": "satisfied", "c2": "satisfied"}]
        region, = complete(data, replies)
        repeat, = region["body"]
        self.assertEqual((3, 5, "recover"), (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))
        self.assertEqual({"resource": "north-88"}, repeat["body"][0]["params"])
        self.assertEqual({"destination": "box-16"}, region["onFailure"][0]["params"])

    def test_numeric_evidence_in_an_unfamiliar_word_order_uses_the_same_operation_tree(self):
        for text, count, delay in (("Sample reed-94 with a 7s pause and a total of 4 attempts.", 4, 7),
                                   ("Změř reed-94, limit 6 pokusů, prodleva 12 sekund.", 6, 12),
                                   ("Prüfe reed-94 mit 5 Versuchen und 14 Sekunden Pause.", 5, 14)):
            data = inputs()
            data["input"]["request"]["userText"] = text + " On failure deliver to relay-3 and recover."
            replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}),
                       {"c1": "total attempts and interval"},
                       {"retry_c1": {"workClause": "c1", "work": "SAMPLE",
                                     "exhaustionClause": "c2", "onExhaustion": "DELIVER"}},
                       {"resource": "reed-94"}, {"destination": "relay-3", "content": None},
                       {"c1": "satisfied", "c2": "satisfied"}]
            with self.subTest(text=text):
                region, = complete(data, replies)
                repeat, = region["body"]
                self.assertEqual((count, delay, "recover"),
                                 (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))

    def test_quantity_roles_cannot_invent_missing_or_conflicting_limits(self):
        from source_retry import confirm_quantities
        for source in ("Inspect sensor-23 with 3s delay.", "Inspect 2 cells for -4s.", "Wait −5s for 3.", "Wait - 5s for 3.", "Wait 3.2s for 4 readings.",
                       "Measure 8 times with 4s or 6s pauses.", "Up to 101 samples every 8s.", "Wait 3601s for 8 rows.",
                       'Send "Measure 3 times every 2s".', "Inspect /groups/2/5 after 8s.", "Inspect 5 with 8ms delay."):
            with self.subTest(source=source):
                self.assertEqual({}, confirm_quantities(self.draft.dialogue, {"a": source}, "a", Mock(side_effect=[])))
        for response in ("timeout or schedule", "extra retries", "unclear", "invented", None):
            clauses = {"a": "Sample node-7 twice and 2 more times. Timeout 8s."}
            with self.subTest(response=response):
                self.assertEqual({}, confirm_quantities(self.draft.dialogue, clauses, "a",
                                                        Mock(return_value={"a": response})))

    def test_normalizing_an_unrequested_optional_field_cannot_hide_a_duplicate(self):
        data = inputs()
        data["input"]["capabilityCatalog"][0]["optionalParams"] = ["region"]
        data["input"]["request"]["userText"] = (
            "Sample amber-4 up to 3 attempts 5 seconds apart. On failure deliver to box-16 and recover.")
        sketch = ('try:\n    with retry_c1():\n        SAMPLE("amber-4")\n'
                  '        SAMPLE(resource="amber-4", region="amber-4")\nexcept Failure:\n    DELIVER("box-16")')
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}), {}, {}, sketch,
                   {"s1": "c1", "s2": "c1", "s3": "c2"}, {"s2.region": "specified"},
                   {"placement": "single retried operation"}, {"s1": "c1", "s3": "c2"},
                   {"resource": "amber-4", "region": None}, {"destination": "box-16", "content": None},
                   {"retry_c1": "region2"}, {"c1": "satisfied", "c2": "satisfied"}]
        region, = complete(data, replies)
        repeat, = region["body"]
        action, = repeat["body"]
        self.assertEqual({"resource": "amber-4"}, action["params"])

    def test_disputed_quantity_roles_cannot_fall_through_to_an_unbounded_sketch(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample summit-6 for 3 extra retries 5s apart. On failure deliver to relay-3 and recover.")
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        for verdict in ("extra retries", "timeout or schedule", "unclear", "unrelated"):
            model = Model([json.dumps(scope), json.dumps({"c1": verdict})])
            with self.subTest(verdict=verdict), patch.dict(
                    sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
                proposal, _, _ = catalog_completion(model, data, 4096)
                self.assertEqual("cannot-plan", proposal["kind"])
                self.assertIn("total attempts and interval", proposal["reason"])
                self.assertEqual(3, len(model.calls))

    def test_equal_outcomes_cannot_merge_two_separately_protected_actions(self):
        draft = fixture(self.text.replace("fail the run", "recover"))
        selection = RequestedOperations(draft.dialogue)
        clauses = ClauseSelection(draft.dialogue).clauses
        merged = {"ordinary": [{"operation": "SAMPLE", "clause": key, "policy": "retry_" + key}
                               for key in ("c1", "c3")],
                  "onFailure": [{"operation": "DELIVER", "clause": key} for key in ("c2", "c4")]}
        with self.assertRaisesRegex(ValueError, "local failure"):
            source_sequence(draft, selection, {"SAMPLE", "DELIVER"}, clauses, False,
                            Mock(side_effect=[{}, {"blocks": [merged]}]), protected=True, policies=draft.source_retries)
        self.assertIsNone(selection.expected_program)
        code = ('try:\n    with retry_c1():\n        SAMPLE("reader-9")\n    with retry_c3():\n'
                '        SAMPLE("reader-5")\nexcept Failure:\n    DELIVER("relay-3")\n    DELIVER("relay-4")')
        with self.assertRaisesRegex(ValueError, "local failure"):
            review_control_policy(draft.read(code), draft, clauses,
                                  Mock(side_effect=[{"retry_c1": "region2", "retry_c3": "region3"}]))

    def test_a_reviewer_cannot_redirect_another_named_objects_retry_policy(self):
        from copy import deepcopy
        code = ('try:\n    with retry_c1():\n        SAMPLE("reader-9")\nexcept Failure:\n    DELIVER("relay-3")\n'
                'try:\n    with retry_c3():\n        SAMPLE("reader-5")\nexcept Failure:\n    DELIVER("relay-4")')
        proposal = self.draft.read(code)
        old = deepcopy(proposal)
        with self.assertRaisesRegex(ValueError, "policy attached"):
            review_control_policy(proposal, self.draft, self.clauses,
                                  Mock(side_effect=[{"retry_c1": "region4", "retry_c3": "region2"}]))
        self.assertEqual(old, proposal)

    def test_reverse_mapping_keeps_the_declared_actions_after_a_whole_retry_block_was_copied(self):
        for size in (1, 2, 4):
            data = inputs()
            sentences, programs, positions, bindings = [], [], {}, []
            for index in range(size):
                item, who = f"observatory-{index + 71}", f"dispatch-{index + 29}"
                work, handler = f"c{2 * index + 1}", f"c{2 * index + 2}"
                policy = "retry_" + work
                sentences.extend([f"Sample {item} up to 3 attempts 8 seconds apart.",
                                  f"On failure deliver to {who} and recover."])
                programs.append(f'try:\n    with {policy}():\n        SAMPLE("{item}")\n'
                                f'except Failure:\n    DELIVER("{who}")')
                positions[work] = {"placement": "repeat " + policy, "operation": "SAMPLE"}
                positions[handler] = {"placement": "failure " + policy, "operation": "DELIVER"}
                bindings.extend([{"resource": item}, {"destination": who, "content": None}])
            data["input"]["request"]["userText"] = " ".join(sentences)
            sketch = "\n".join([programs[0], *programs])
            replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}), {}, {}, sketch,
                       {"placement": "single retried operation"}, positions, *bindings, dict.fromkeys(positions, "satisfied")]
            with self.subTest(size=size):
                regions = complete(data, replies)
                self.assertEqual(len(regions), size)
                for i, block in enumerate(regions):
                    repeat, = block["body"]
                    ordinary, = repeat["body"]
                    action, = block["onFailure"]
                    self.assertEqual((ordinary["params"], action["params"], block["disposition"]),
                                     ({"resource": f"observatory-{i+71}"}, {"destination": f"dispatch-{i+29}"}, "recover"))

    def test_separate_limit_and_interval_require_a_matching_source_decision(self):
        from source_retry import distributed_policy
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample water-78 for at most 5 attempts. Wait 11 seconds between attempts. "
            "After exhaustion deliver to relay-3 and fail the run.")
        draft = catalog_draft(StagedDialogue(data))
        clauses = ClauseSelection(draft.dialogue).clauses
        self.assertFalse(draft.source_retries)
        for limit, delay in (("c1", "c1"), ("c2", "c1"), ("neither", "neither"), ("c1", "c3")):
            self.assertEqual({}, distributed_policy(draft.dialogue, clauses,
                                                     Mock(return_value={"limit": limit, "interval": delay})))
        self.assertEqual({}, distributed_policy(draft.dialogue, {"c1": "Sample node-dvakrát.", "c2": clauses["c2"]},
                                                Mock(side_effect=[])))
        for text in ("Wait 10 seconds.", "15 more tries.", "Wait −3 seconds.", "Wait -9 seconds.", "Wait 5.5 seconds."):
            self.assertEqual({}, distributed_policy(draft.dialogue, dict(clauses, c4=text), Mock(side_effect=[])))
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c3"}),
                   {"limit": "c1", "interval": "c2"}, {}, {}, 'SAMPLE("water-78")',
                   {"c1": {"placement": "repeat retry_c1", "operation": "SAMPLE"},
                    "c2": {"placement": "no action", "operation": "none"},
                    "c3": {"placement": "failure retry_c1", "operation": "DELIVER"}},
                   {"resource": "water-78"}, {"destination": "relay-3", "content": None},
                   dict.fromkeys(clauses, "satisfied")]
        region, = complete(data, replies)
        repeat, = region["body"]
        self.assertEqual((5, 11, "propagate"), (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))

    def test_unsettled_inventory_and_borrowed_local_anchors_never_become_source_evidence(self):
        from copy import deepcopy
        template = {"c1": {"placement": "repeat retry_c1", "operation": "SAMPLE"},
                    "c2": {"placement": "failure retry_c1", "operation": "DELIVER"},
                    "c3": {"placement": "repeat retry_c3", "operation": "SAMPLE"},
                    "c4": {"placement": "failure retry_c3", "operation": "DELIVER"}}
        for key, field, value in (("c1", "placement", "repeat retry_c3"), ("c1", "operation", "none"),
                                  ("c2", "placement", "repeat retry_c1"), ("c2", "operation", []),
                                  ("c2", "placement", "failure retry_c3"), ("c3", "placement", "unresolved"),
                                  ("c4", "operation", "unknown"), ("c4", "placement", "no action")):
            candidate = deepcopy(template)
            candidate[key][field] = value
            authority = RequestedOperations(self.draft.dialogue)
            with self.subTest(key=key, field=field, value=value):
                self.assertIsNone(source_sequence(self.draft, authority, {"SAMPLE", "DELIVER"}, self.clauses,
                                                 False, Mock(side_effect=[candidate]), protected=True,
                                                 policies=self.draft.source_retries, indexed=True))
                self.assertIsNone(authority.expected_program)

    def test_one_operation_with_a_split_limit_never_accepts_an_unchecked_policy(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample water-78 for at most 5 attempts. Wait 11 seconds between attempts.")
        scope = dict(SCOPE, **{"bounded retry": "c1"})
        sketch = 'with retry(attempts=9, delay=127):\n    SAMPLE("water-78")'
        for approved in (True, False):
            decision = {"limit": "c1", "interval": "c2"} if approved else {"limit": "neither", "interval": "neither"}
            replies = [json.dumps(scope), json.dumps(decision), "{}", sketch,
                       '{"retry_c1":"region1"}', '{"c1":"satisfied","c2":"satisfied"}']
            model = Model(replies, selected=("SAMPLE",))
            with self.subTest(approved=approved), patch.dict(
                    sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
                proposal, _, _ = catalog_completion(model, data, 4096)
                if approved:
                    repeat, = proposal["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual((5, 11), (repeat["maxAttempts"], repeat["delaySeconds"]))
                else:
                    self.assertEqual("cannot-plan", proposal["kind"])
                    self.assertEqual(3, len(model.calls))

    def test_explicit_followup_can_supply_the_missing_quantity(self):
        data = inputs()
        data["input"]["request"]["userText"] = "Sample cargo-14 for at most 5 attempts."
        data["input"]["userAnswers"] = [{"question": "How long between attempts?",
                                         "answer": "Wait 11 seconds between attempts."}]
        scope = dict(SCOPE, **{"bounded retry": "c1"})
        sketch = 'with retry(attempts=9, delay=127):\n    SAMPLE("cargo-14")'
        model = Model([json.dumps(scope), '{"limit":"c1","interval":"answer1"}', "{}", sketch,
                       '{"retry_c1":"region1"}', '{"c1":"satisfied","answer1":"satisfied"}'], selected=("SAMPLE",))
        with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
            proposal, _, _ = catalog_completion(model, data, 4096)
        repeat, = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual((5, 11), (repeat["maxAttempts"], repeat["delaySeconds"]))

    def test_contradictory_quantities_cannot_delegate_the_policy_to_the_sketch(self):
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c3"})
        sketch = ('try:\n    with retry(attempts=9, delay=127):\n        SAMPLE("water-78")\n'
                  'except Failure:\n    DELIVER("relay-3")\n    raise')
        for conflict in ("Wait 10 seconds instead.", "Wait -9 seconds instead.", "Wait 5.5 seconds instead.",
                         "Make 18 attempts instead."):
            data = inputs()
            data["input"]["request"]["userText"] = (
                "Sample water-78 for at most 5 attempts. Wait 11 seconds between attempts. "
                "After exhaustion deliver to relay-3 and fail the run. " + conflict)
            verdict = dict.fromkeys(("c1", "c2", "c3", "c4"), "satisfied")
            model = Model([json.dumps(scope), sketch, json.dumps(verdict)])
            with self.subTest(conflict=conflict), patch.dict(
                    sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
                result, _, _ = catalog_completion(model, data, 4096)
                self.assertNotIn("normalizedIntent", result)
                self.assertEqual("cannot-plan", result["kind"])
                self.assertIn("total attempts and interval", result["reason"])
                self.assertEqual(2, len(model.calls))

    def test_a_complete_retry_cannot_silence_a_competing_source_quantity(self):
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        source = ("Sample north-88 up to 3 attempts 5 seconds apart. "
                  "On failure deliver to box-16 and recover. ")
        for conflict in ("Wait 10 seconds instead.", "Make 18 attempts instead.",
                         "Místo toho počkej 6 sekund.", "Statt dessen 7 Versuche."):
            data = inputs()
            data["input"]["request"]["userText"] = source + conflict
            model = Model([json.dumps(scope)])
            with self.subTest(conflict=conflict), patch.dict(
                    sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
                proposal, _, _ = catalog_completion(model, data, 4096)
                self.assertEqual("cannot-plan", proposal["kind"])
                self.assertIn("competing", proposal["reason"])

    def test_data_and_independent_retry_policies_are_not_corrections(self):
        from source_retry import check_policy_qualifiers, source_retries
        clauses = {"c1": "Probe unit-75 no more than 5 attempts 7 seconds apart.",
                   "c2": "Probe unit-91 up to 4 attempts 6 seconds apart.",
                   "c3": "On failure send 「Wait 12 seconds instead.」 to depot-7.",
                   "c4": "If unsuccessful, forward the result to receiver-22s."}
        policies = source_retries(clauses)
        self.assertEqual({"retry_c1": (5, 7), "retry_c2": (4, 6)}, policies)
        check_policy_qualifiers(clauses, policies)

    def test_an_unscoped_sketch_cannot_supply_its_own_policy(self):
        draft = fixture("Sample cargo-14.")
        proposal = draft.read('with retry(attempts=7, delay=53):\n    SAMPLE("cargo-14")')
        source = ClauseSelection(draft.dialogue).clauses
        with self.assertRaisesRegex(ValueError, "source policy"):
            review_control_policy(proposal, draft, source, Mock(side_effect=[]))

    def test_inverse_mapping_cannot_add_an_exclusion_or_a_once_only_action_to_a_retry(self):
        for prefix in ("Never sample parcel-1.", "Sample parcel-1 once only."):
            draft = fixture(prefix + " Sample mint-12 up to 3 attempts 8 seconds apart. "
                            "On failure deliver to relay-3 and recover.")
            positions = {"c1": {"placement": "repeat retry_c2", "operation": "SAMPLE"},
                         "c2": {"placement": "repeat retry_c2", "operation": "SAMPLE"},
                         "c3": {"placement": "failure retry_c2", "operation": "DELIVER"}}
            selection = RequestedOperations(draft.dialogue)
            with self.subTest(prefix=prefix):
                self.assertIsNone(source_sequence(draft, selection, {"SAMPLE", "DELIVER"},
                                                 ClauseSelection(draft.dialogue).clauses, False,
                                                 Mock(side_effect=[positions]), protected=True,
                                                 policies=draft.source_retries, indexed=True))
                self.assertIsNone(selection.expected_program)

    def test_an_omitted_failure_action_needs_local_confirmation_even_during_repair(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample probe-7 at most 4 times, 6 seconds apart. On failure deliver to relay-23 and recover.")
        positions = {"c1": {"placement": "repeat retry_c1", "operation": "SAMPLE"},
                     "c2": {"placement": "failure retry_c1", "operation": "DELIVER"}}
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        replies = [scope, {}, {}, 'SAMPLE("probe-7")', positions,
                   {"handler": "deliver to relay-23"}, {"action": "DELIVER"},
                   {"resource": "probe-7"}, {"destination": "relay-23", "content": None},
                   dict.fromkeys(positions, "satisfied")]
        model = Model([x if isinstance(x, str) else json.dumps(x) for x in replies], selected=("SAMPLE",))
        with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
            proposal, _, _ = catalog_completion(model, data, 4096)
        region, = proposal["normalizedIntent"]["workflows"][0]["body"]
        retry, = region["body"]
        work, = retry["body"]
        handler, = region["onFailure"]
        self.assertEqual((4, 6, "recover"), (retry["maxAttempts"], retry["delaySeconds"], region["disposition"]))
        self.assertEqual(("SAMPLE", {"resource": "probe-7"}), (work["capability"], work["params"]))
        self.assertEqual(("DELIVER", {"destination": "relay-23"}), (handler["capability"], handler["params"]))

        draft = catalog_draft(StagedDialogue(data))
        clauses = ClauseSelection(draft.dialogue).clauses
        wrong = dict(positions, c1=dict(positions["c1"], operation="DELIVER"))
        for answers in ([wrong], [positions, {"handler": None}],
                        [positions, {"handler": "deliver to relay-23"}, {"action": "SAMPLE"}]):
            authority = RequestedOperations(draft.dialogue)
            with self.subTest(answers=answers):
                self.assertIsNone(source_sequence(draft, authority, {"SAMPLE"}, clauses, False,
                                                 Mock(side_effect=answers), protected=True,
                                                 policies=draft.source_retries, indexed=True))
                self.assertIsNone(authority.expected_program)

    def test_indexed_positions_survive_a_failed_work_or_handler_binding(self):
        scope = dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"})
        narrow = {"retry_c1": {"work": "SAMPLE", "workClause": "unresolved",
                               "onExhaustion": "DELIVER", "exhaustionClause": "c2"}}
        full = {"ordinary": [{"operation": "SAMPLE", "clause": "unresolved", "policy": "retry_c1"}],
                "onFailure": [{"operation": "DELIVER", "clause": "c2"}]}
        positions = {"c1": {"placement": "repeat retry_c1", "operation": "SAMPLE"},
                     "c2": {"placement": "failure retry_c1", "operation": "DELIVER"}}
        for target, recipient, attempts, delay, outcome in (
                ("aurora-91", "basin-124", 6, 9, "recover"),
                ("turbine-701", "operator-128", 4, 15, "propagate")):
            data = inputs()
            terminal = "recover" if outcome == "recover" else "fail the run"
            data["input"]["request"]["userText"] = (
                f"Sample {target} at most {attempts} times, {delay} seconds apart. "
                f"On failure deliver to {recipient} and {terminal}.")
            work = f'        SAMPLE(resource="{target}")\n'
            handler = f'except Failure:\n    DELIVER(destination="{recipient}")\n'
            opening = "try:\n    with retry_c1():\n"
            if outcome == "recover":
                # Removing either copy of the work would strand its handler.
                sketch = [(opening + work + handler) * 2, {"placement": "single retried operation"}]
                failed_binding = [{"resource": None}]
            else:
                sketch = [opening + work * 2 + handler + "    raise", {"placement": "unclear"},
                          {"c1": "unclear", "c2": "other"}]
                failed_binding = [{"resource": target}, {"destination": None, "content": None}]
            replies = [scope, narrow, full, *sketch, positions, *failed_binding,
                       {"s1": {"resource": {"quote": target}}}, {"s2": {"destination": {"quote": recipient}}},
                       dict.fromkeys(positions, "satisfied")]
            with self.subTest(outcome=outcome):
                region, = complete(data, replies)
                retry, = region["body"]
                action, = retry["body"]
                fallback, = region["onFailure"]
                self.assertEqual((attempts, delay, outcome),
                                 (retry["maxAttempts"], retry["delaySeconds"], region["disposition"]))
                self.assertEqual(("SAMPLE", {"resource": target}), (action["capability"], action["params"]))
                self.assertEqual(("DELIVER", {"destination": recipient}), (fallback["capability"], fallback["params"]))

    def test_a_rejected_interpretation_cannot_freeze_extra_work_in_a_later_repair(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample river-82 up to 5 attempts 11 seconds apart. On failure deliver to relay-3 and fail the run. "
            "The old destination was relay-4.")
        positions = {"c1": {"placement": "repeat retry_c1", "operation": "SAMPLE"},
                     "c2": {"placement": "failure retry_c1", "operation": "DELIVER"},
                     "c3": {"placement": "failure retry_c1", "operation": "DELIVER"}}
        corrected = ('try:\n    with retry_c1():\n        SAMPLE("river-82")\n'
                     'except Failure:\n    DELIVER("relay-3")\n    raise')
        rejected = dict.fromkeys(positions, "satisfied") | {"c3": "extra operation or argument"}
        rebind = [{"resource": None}, {"source": "supplied operands"}, {"s1": {"resource": "river-82"}}]
        failures = {
            "original review": [{"resource": "river-82"}, {"destination": "relay-3", "content": None},
                                {"destination": "relay-4", "content": None}, rejected],
            "rebound review": [*rebind, {"s2": {"destination": "relay-3"}},
                               {"s3": {"destination": "relay-4"}}, rejected],
            "foreign operand": [*rebind, {"s2": {"destination": "relay-4"}}],
        }
        for reason, steps in failures.items():
            replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}), {}, {},
                       'SAMPLE("river-82")', positions, *steps,
                       "SAMPLE(resource)\nDELIVER(destination)", corrected, {"retry_c1": "region2"},
                       dict.fromkeys(positions, "satisfied")]
            with self.subTest(reason=reason):
                region, = complete(data, replies)
                action, = region["onFailure"]
                self.assertEqual({"destination": "relay-3"}, action["params"])

    def test_disputed_inputs_can_be_rechecked_without_regenerating_an_accepted_retry_boundary(self):
        data = inputs()
        data["input"]["request"]["userText"] = (
            "Sample north-88 up to 3 attempts 5 seconds apart. On failure deliver to box-16 and recover.")
        data["input"]["capabilityCatalog"][1]["optionalParams"] = ["content"]
        replies = [dict(SCOPE, **{"bounded retry": "c1", "failure-only work": "c2"}),
                   {"retry_c1": {"workClause": "c1", "work": "SAMPLE",
                                 "exhaustionClause": "c2", "onExhaustion": "DELIVER"}},
                   {"resource": "north-88"}, {"destination": "box-16", "content": "recover"},
                   {"c1": "satisfied", "c2": "extra operation or argument"},
                   {"s1": {"resource": {"quote": "north-88"}}},
                   {"s2": {"destination": {"quote": "box-16"}}}, {"c1": "satisfied", "c2": "satisfied"}]
        region, = complete(data, replies)
        repeat, = region["body"]
        self.assertEqual((3, 5, "recover"), (repeat["maxAttempts"], repeat["delaySeconds"], region["disposition"]))
        self.assertEqual({"destination": "box-16"}, region["onFailure"][0]["params"])
