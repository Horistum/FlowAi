# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise both model decisions and their translation through the local provider."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

EXAMPLES = Path(__file__).resolve().parents[2] / "examples/goal-authoring"
sys.path.insert(0, str(EXAMPLES))
from local_gguf import staged_completion, structured_workflow_completion
from workflow_source_review import confirm_optional_text, review_failure_scope
from workflow_draft import WorkflowDraft
from staged_profile import ClauseSelection, SlotArguments, StagedDialogue, local_retry_policy


def capability(name, fields, *, lowering="standard"):
    return {"capability": name, "requiredParams": fields, "optionalParams": [],
            "description": name, "bindingOnlyParams": [], "requiredDesignQuestions": [],
            "loweringStrategy": lowering}


def clause(*actions, on_failure=(), controls=()):
    return {"actions": list(actions), "onFailure": list(on_failure), "controls": list(controls)}


def operation(name, evidence):
    return {"do": name, "for": evidence}


class StagedProviderTests(unittest.TestCase):
    def setUp(self):
        request = {"mode": "DRAFT", "context": {}, "userText":
                   "Read «catalog-east». After approval, inspect its result. On failure notify “duty-team”."}
        reader = {"uses": "catalog.read", "capabilities": ["READ"], "inputs": {"item": "text"},
                  "outputs": {"record": "text", "ok": "boolean"}, "requiredOutputs": ["record"],
                  "requiredInputs": ["item"], "requiredSystemConfig": {"catalog": [], "remote": ["endpoint"]},
                  "literalKinds": {"text": ["text"]}, "sensitiveInputs": [], "additionalParams": False,
                  "continuity": {"requires": [], "provides": []}}
        self.payload = {"output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]},
                        "input": {"request": request, "userAnswers": [], "compilerFeedback": None, "previousResponse": None,
                                  "capabilityCatalog": [capability("READ", ["item"]), capability("INSPECT", ["source"]),
                                                        capability("NOTICE", ["recipient"]),
                                                        capability("APPROVE", [], lowering="approval-gate")],
                                  "moduleBindings": [reader]}}
        self.dialogue = StagedDialogue(self.payload)
        self.body = [operation("catalog.read@catalog", "catalog-east"), operation("APPROVE", "approval"),
                     operation("INSPECT", "result")]

    def test_workflow_sketch_reuses_typed_outputs_and_closes_handler_scopes(self):
        self.payload["input"]["request"]["userText"] += " Use catalog.read."
        draft = WorkflowDraft(StagedDialogue(self.payload))
        text = ('with manual():\n'
                '    try:\n'
                '        result1 = action("catalog.read@catalog", item="catalog-east")\n'
                '        APPROVE()\n'
                '        INSPECT(source=result1.record)\n'
                '    except Failure:\n'
                '        NOTICE(recipient="duty-team")\n'
                '        raise')
        intent = draft.read(text)["normalizedIntent"]
        region, = intent["workflows"][0]["body"]
        self.assertEqual("propagate", region["disposition"])
        self.assertEqual("catalog.read", region["body"][0]["uses"])
        self.assertEqual({"source": "ref:s1.record"}, region["body"][-1]["params"])
        self.assertEqual(["s2", "s1"], region["body"][-1]["requires"])
        self.assertEqual("MANUAL", intent["triggers"][0]["type"])
        self.assertEqual("duty-team", region["onFailure"][0]["params"]["recipient"])
        for bad in (text.replace('recipient="duty-team"', 'recipient=result1.record'),
                    text.replace("source=result1.record", "source=result1.undeclared"),
                    text.replace("catalog-east", "catalog-west"),
                    text.replace("source=result1.record", 'other="result"'),
                    text.replace("APPROVE()", "APPROVE(**parameters)"),
                    text.replace("except Failure:", "finally:")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                draft.read(bad)

    def test_repeated_same_operand_is_lossless_and_conflicting_operands_are_rejected(self):
        draft = WorkflowDraft(self.dialogue)
        intent = draft.read('READ(item="catalog-east", item="catalog-east")')["normalizedIntent"]
        self.assertEqual({"item": "catalog-east"}, intent["workflows"][0]["body"][0]["params"])
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            draft.read('READ(item="catalog-east", item="result")')

    def test_unrequested_implementation_and_display_fields_do_not_enter_the_sketch(self):
        request = self.payload["input"]["request"]
        request["userText"] = "Inspect catalog-east. Ask for approval."
        gate = self.payload["input"]["capabilityCatalog"][-1]
        gate["optionalParams"] = ["message"]
        def scope(wording):
            draft = WorkflowDraft(StagedDialogue(self.payload))
            draft.select_scope({"approvalWording": wording, "repeat": False, "manualLaunch": False,
                                "failureHandler": False, "dataBranch": False})
            return draft

        draft = scope(False)
        self.assertNotIn("catalog.read@catalog", draft.choices)
        self.assertNotIn("message", draft.choices["APPROVE"].fields)
        with self.assertRaisesRegex(ValueError, "no field"):
            draft.read('APPROVE(message="approval")')
        request["userText"] += ' Use catalog.read and display "Review the item".'
        draft = scope(True)
        self.assertIn("catalog.read@catalog", draft.choices)
        intent = draft.read('APPROVE(message=quote("Review the item"))')["normalizedIntent"]
        self.assertEqual("Review the item", intent["workflows"][0]["body"][0]["params"]["message"])

    def test_sketch_checks_required_control_and_nested_output_visibility(self):
        draft = WorkflowDraft(self.dialogue)
        draft.select_scope({"repeat": True, "manualLaunch": False, "failureHandler": False, "dataBranch": False})
        with self.assertRaisesRegex(ValueError, "Expected controls"):
            draft.read('READ(item="catalog-east")')
        with self.assertRaisesRegex(ValueError, "earlier result"):
            draft.read('with retry(attempts=2, delay=1):\n    result1 = READ(item="catalog-east")\nINSPECT(source=result1)')

    def test_identical_normal_and_failure_actions_require_source_occurrences(self):
        draft = WorkflowDraft(self.dialogue)
        sketch = ('try:\n    with retry(attempts=3, delay=8):\n        READ(item="catalog-east")\n'
                  '    NOTICE(recipient="duty-team")\nexcept Failure:\n    NOTICE(recipient="duty-team")\n    raise')
        self.assertTrue(draft.repeats_on_both_paths(draft.read(sketch)))
        self.assertFalse(draft.repeats_on_both_paths(draft.read(sketch.replace('    NOTICE(recipient="duty-team")\nexcept', 'except'))))
        different = sketch.replace('except Failure:\n    NOTICE(recipient="duty-team")', 'except Failure:\n    NOTICE(recipient="catalog-east")')
        self.assertFalse(draft.repeats_on_both_paths(draft.read(different)))

    def test_error_scope_localizes_handler_work_before_removing_stop_only_sentences(self):
        grammar = SimpleNamespace(from_json_schema=lambda value, verbose: value)
        for last, phrase, expected in (
                ("Stop on failure.", "Read catalog-east.", (False, {"c2"})),
                ("On failure notify duty and stop.", "notify duty", (True, set())),
                ("On failure notify duty and stop.", "unmentioned", (True, set()))):
            self.payload["input"]["request"]["userText"] = "Read catalog-east. " + last
            clauses = ClauseSelection(StagedDialogue(self.payload))
            model = Mock()
            model.create_chat_completion.side_effect = [
                {"id": "test", "usage": {"prompt_tokens": 8, "completion_tokens": 4},
                 "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}]}
                for value in ({"c1": "ordinary", "c2": "stop"}, {"extraWork": phrase})]
            usage = {"prompt_tokens": 0, "completion_tokens": 0}
            with self.subTest(last=last, phrase=phrase), patch.dict(sys.modules, llama_cpp=SimpleNamespace(LlamaGrammar=grammar)):
                self.assertEqual(expected, review_failure_scope(model, clauses, usage, 128))
                self.assertEqual({"prompt_tokens": 16, "completion_tokens": 8}, usage)

    def test_role_extraction_rejects_echoes_and_requires_requested_display_wording(self):
        cap = self.payload["input"]["capabilityCatalog"][-1]
        cap["optionalParams"] = ["message"]
        self.payload["input"]["request"]["userText"] = 'First get approval. Read catalog-east.'
        draft = WorkflowDraft(StagedDialogue(self.payload))
        grammar = SimpleNamespace(from_json_schema=lambda value, verbose: value)
        for value, required, status in (("First get approval", False, "draft"), (None, True, "clarify"),
                                        ("fabricated", None, "cannot-plan")):
            proposed = draft.read('APPROVE(message="First")')
            turns = [{"message": value}]
            if required is not None:
                turns.append({"requiresCustomMessage": required})
            model = Mock()
            model.create_chat_completion.side_effect = [
                {"id": "test", "usage": {"prompt_tokens": 3, "completion_tokens": 4},
                 "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data)}}]} for data in turns]
            with self.subTest(value=value), patch.dict(sys.modules, llama_cpp=SimpleNamespace(LlamaGrammar=grammar)):
                result, usage, _ = confirm_optional_text(model, draft, ClauseSelection(draft.dialogue), proposed,
                    {"prompt_tokens": 0, "completion_tokens": 0}, "initial", 128)
                self.assertEqual(status, result.get("kind", "draft"))
                if status == "draft":
                    self.assertEqual({}, result["normalizedIntent"]["workflows"][0]["body"][0]["params"])
                self.assertEqual(4 * len(turns), usage["completion_tokens"])

    def test_sentence_bound_criterion_is_preserved_without_another_inference(self):
        self.payload["input"]["request"]["userText"] = "Inspect catalog-east for the ready criterion. Stop on failure."
        self.payload["input"]["capabilityCatalog"][1]["optionalParams"] = ["criteria"]
        draft = WorkflowDraft(StagedDialogue(self.payload))
        proposed = draft.read('INSPECT(source="catalog-east", criteria="ready")')
        model = Mock()
        usage = {"prompt_tokens": 17, "completion_tokens": 12}
        result, totals, request_id = confirm_optional_text(model, draft, ClauseSelection(draft.dialogue),
            proposed, usage, "bound", 128, clause_bound=True)
        params = result["normalizedIntent"]["workflows"][0]["body"][0]["params"]
        self.assertEqual({"source": "catalog-east", "criteria": "ready"}, params)
        self.assertEqual(({"prompt_tokens": 17, "completion_tokens": 12}, "bound"), (totals, request_id))
        model.create_chat_completion.assert_not_called()

    def test_whole_request_draft_repairs_against_the_original_budget(self):
        self.payload["input"]["request"]["userText"] = "Read catalog-east. Inspect the result."
        grammar = SimpleNamespace(from_string=lambda value, verbose: value, from_json_schema=lambda value, verbose: value)
        scope = {"failureHandler": False, "repeat": False,
                 "manualLaunch": False, "dataBranch": False}
        answers = [json.dumps(scope), 'READ(item="invented")', 'result1 = READ(item="catalog-east")\nINSPECT(source=result1)']
        model = Mock()
        model.create_chat_completion.side_effect = [
            {"id": str(i), "usage": {"prompt_tokens": 11, "completion_tokens": 20},
             "choices": [{"finish_reason": "stop", "message": {"content": reply}}]} for i, reply in enumerate(answers)]
        prior = ({"kind": "cannot-plan", "reason": "ambiguous operation"}, {"prompt_tokens": 4, "completion_tokens": 7}, "previous")
        with patch.dict(sys.modules, llama_cpp=SimpleNamespace(LlamaGrammar=grammar)), patch("local_gguf.staged_completion", return_value=prior):
            result, usage, _ = structured_workflow_completion(model, self.payload, output_tokens=200)
        steps = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:s1", steps[1]["params"]["source"])
        self.assertEqual({"prompt_tokens": 37, "completion_tokens": 67}, usage)
        calls = model.create_chat_completion.call_args_list
        self.assertEqual([100, 173, 153], [c.kwargs["max_tokens"] for c in calls])
        self.assertIn("exact supplied value", calls[2].args[0][-1]["content"])

    def test_bound_result_survives_approval_and_failure_handler_has_separate_scope(self):
        details = self.dialogue.details({"manual": True, "body": [
            {"attempt": self.body, "onFailure": [operation("NOTICE", "duty-team")], "disposition": "propagate"}]})
        fields = {"s1": {"item": "catalog-east"}, "s2": {}, "s3": {"source": {"from": "s1.record"}},
                  "s4": {"recipient": "duty-team"}}
        intent = details.reply(fields)["normalizedIntent"]
        protected = intent["workflows"][0]["body"][0]
        read, approval, inspect = protected["body"]
        self.assertEqual("catalog.read", read["uses"])
        self.assertEqual("catalog", intent["systems"][0]["type"])
        self.assertEqual([read["id"]], approval["requires"])
        self.assertEqual([approval["id"], read["id"]], inspect["requires"])
        self.assertEqual("ref:s1.record", inspect["params"]["source"])
        self.assertEqual("propagate", protected["disposition"])
        self.assertEqual("duty-team", protected["onFailure"][0]["params"]["recipient"])
        self.assertEqual("main", intent["workflows"][0]["name"])
        self.assertEqual([{"id": "start", "type": "MANUAL", "workflows": ["main"]}], intent["triggers"])
        for consumer, field, producer in (("s1", "item", "s3"), ("s3", "source", "s2"),
                                          ("s3", "source", "s1.private"), ("s4", "recipient", "s1.record")):
            with self.subTest(producer=producer, consumer=consumer), self.assertRaises(ValueError):
                details.reply({**fields, consumer: {field: {"from": producer}}})

    def test_grounding_uses_full_quoted_operands_and_explicit_answers(self):
        self.payload["input"]["userAnswers"] = [{"question": "Where?", "answer": "Use „team bravo“."}]
        self.payload["input"]["compilerFeedback"] = {"diagnostic": "guessed-channel"}
        self.payload["input"]["previousResponse"] = {"candidate": "guessed-item"}
        dialogue = StagedDialogue(self.payload)
        details = dialogue.details({"manual": False, "body": [operation("NOTICE", "team bravo")]})
        intent = details.reply({"s1": {"recipient": {"quote": "team bravo"}}})["normalizedIntent"]
        self.assertNotIn("triggers", intent)
        self.assertEqual({"recipient": "team bravo"}, intent["workflows"][0]["body"][0]["params"])
        for invented in ("east", "duty", "guessed-item", "guessed-channel"):
            with self.subTest(invented=invented), self.assertRaises(ValueError):
                details.reply({"s1": {"recipient": {"quote": invented}}})

    def test_followup_answers_preserve_the_current_operand_question(self):
        self.payload["input"]["userAnswers"] = [{"question": "Which team?", "answer": "Use team bravo."}]
        dialogue = StagedDialogue(self.payload)
        question = "Which source field receives the returned record?"
        messages = dialogue.conversation("Extract the requested argument.", goal=question)
        self.assertEqual(question, messages[-1]["content"])
        self.assertIn(self.payload["input"]["request"]["userText"], messages[1]["content"])
        self.assertEqual({"role": "user", "content": "Use team bravo."}, messages[-2])
        self.assertEqual("Use team bravo.", dialogue.conversation("Review the whole request.")[-1]["content"])

    def test_retry_bounds_and_local_outputs(self):
        outline = {"manual": False, "body": [
            {"retry": [self.body[0]], "maxAttempts": 3, "delaySeconds": 7}, self.body[-1]]}
        details = self.dialogue.details(outline)
        fields = {"s1": {"item": "catalog-east"}, "s2": {"source": {"from": "s1.record"}}}
        with self.assertRaises(ValueError):
            details.reply(fields)
        fields["s2"] = {"source": "catalog-east"}
        retry = details.reply(fields)["normalizedIntent"]["workflows"][0]["body"][0]
        self.assertEqual((3, 7), (retry["maxAttempts"], retry["delaySeconds"]))
        for invalid in (0, True, 101):
            outline["body"][0]["maxAttempts"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.dialogue.details(outline)

    def test_unavailable_fields_cannot_supply_a_required_operand_or_predicate(self):
        source = self.payload["input"]["moduleBindings"][0]
        outline = {"manual": False, "body": [self.body[0], self.body[-1]]}
        args = {"s1": {"item": "catalog-east"}, "s2": {"source": {"from": "s1.record"}}}
        for mutation in ({"requiredOutputs": []}, {"requiredOutputs": None}, {"sensitiveOutputs": ["record"]},
                         *({"outputs": {"record": kind}} for kind in ("secret", "unknown", "any"))):
            with self.subTest(mutation=mutation), patch.dict(source, mutation):
                plan = StagedDialogue(self.payload).details(outline)
                self.assertNotIn("s1.record", json.dumps(plan.schema("s2")))
                with self.assertRaisesRegex(ValueError, "compatible"):
                    plan.reply(args)
        with patch.dict(source, requiredOutputs=["ok"], sensitiveOutputs=["ok"]):
            dialogue = StagedDialogue(self.payload)
            self.assertFalse(any(dialogue.predicates.values()))
            with self.assertRaisesRegex(ValueError, "visible"):
                dialogue.details({"manual": False, "body": [
                    self.body[0], {"if": "s1.ok", "then": [self.body[-1]], "otherwise": []}]})

    def test_multisentence_coverage_preserves_handler_membership_and_rejects_incomplete_layout(self):
        clauses = ClauseSelection(self.dialogue)
        self.assertEqual(3, len(clauses.clauses))
        selected = {"c1": clause("catalog.read@catalog"),
                    "c2": clause({"at": "2:approval,", "do": "APPROVE"}, {"at": "3:inspect", "do": "INSPECT"}),
                    "c3": clause(on_failure=[{"at": "3:notify", "do": "NOTICE"}])}
        with self.assertRaisesRegex(ValueError, "sentence"):
            clauses.next({"c1": selected["c1"]})
        layout = clauses.next(selected)
        fields = layout.next({"c3": {"first": "s1", "last": "s3", "disposition": "propagate"}})
        protected = fields.body[0]
        self.assertEqual(["READ", "APPROVE", "INSPECT"], [step["capability"] for step in protected["body"]])
        self.assertEqual(["NOTICE"], [step["capability"] for step in protected["onFailure"]])
        with self.assertRaises(ValueError):
            layout.next({"c3": {"first": "s3", "last": "s1", "disposition": "propagate"}})
        reorder = clauses.next({**selected, "c2": {**selected["c2"], "controls": ["@order"]}})
        with self.assertRaises(ValueError):
            reorder.next({"body": ["s1", "s1", "s2", "s3"]})

    def test_control_fields_cannot_displace_or_invent_handler_actions(self):
        clauses = ClauseSelection(self.dialogue)
        for bad in (clause(controls=["@handler"]), clause(on_failure=["@context"]),
                    clause(controls=["@retry", "@retry"]), clause(controls=["@branch"]),
                    {"controls": [], "actions": []}):
            with self.subTest(row=bad), self.assertRaises(ValueError):
                clauses.next({"c1": clause("READ"), "c2": clause("INSPECT"), "c3": bad})

    def test_background_adds_no_work_and_the_same_action_can_serve_two_targets(self):
        self.payload["input"]["request"]["userText"] = "Read atlas and boreal. Both belong to the night shift."
        clauses = ClauseSelection(StagedDialogue(self.payload))
        schema = clauses.schema()
        row = schema["oneOf"][0]["properties"]["c1"]
        self.assertEqual({"actions", "onFailure", "controls"}, set(row["required"]))
        self.assertNotIn("@handler", row["properties"]["controls"]["items"]["enum"])
        self.assertIn("READ", schema["$defs"]["action"]["enum"])
        read = {"at": "2:atlas", "do": "READ"}
        review = clauses.next({"c1": clause(read, {"at": "4:boreal.", "do": "READ"}), "c2": clause()})
        fields = review.next({"occurrences": 2})
        intent = fields.reply({"s1": {"item": "atlas"}, "s2": {"item": "boreal"}})["normalizedIntent"]
        self.assertEqual(["atlas", "boreal"], [step["params"]["item"] for step in intent["workflows"][0]["body"]])

    def test_compound_handler_owns_only_the_failure_actions(self):
        self.payload["input"]["request"]["userText"] = "Read catalog-east and if it fails notify duty-team."
        clauses = ClauseSelection(StagedDialogue(self.payload))
        read, notice = {"at": "1:Read", "do": "READ"}, {"at": "7:notify", "do": "NOTICE"}
        selection = clauses.next({"c1": clause(read, on_failure=[notice])})
        self.assertEqual(["s1"], selection.ordinary)
        self.assertEqual({"c1": ["s2"]}, selection.handlers)
        fields = selection.next({"c1": {"first": "s1", "last": "s1", "disposition": "propagate"}})
        args = {"s1": {"item": "catalog-east"}, "s2": {"recipient": "duty-team"}}
        region, = fields.reply(args)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([("READ", {"item": "catalog-east"})],
                         [(op["capability"], op["params"]) for op in region["body"]])
        self.assertEqual([("NOTICE", {"recipient": "duty-team"})],
                         [(op["capability"], op["params"]) for op in region["onFailure"]])
        with self.assertRaisesRegex(ValueError, "own word occurrence"):
            clauses.next({"c1": clause(read, on_failure=[{**notice, "at": read["at"]}])})

    def test_reordering_repeated_verbs_preserves_source_positions_and_operands(self):
        sentence = "read catalog-east then read mirror-west."
        self.payload["input"]["request"]["userText"] = sentence
        clauses = ClauseSelection(StagedDialogue(self.payload))
        two_reads = clause({"at": "1:read", "do": "READ"}, {"at": "4:read", "do": "READ"}, controls=["@order"])
        layout = clauses.next({"c1": two_reads}).next({"occurrences": 2})
        fields = layout.next({"body": ["s2", "s1"]})
        for key, anchor in (("s1", "4:read"), ("s2", "1:read")):
            prompt = fields.messages(key)[0]["content"]
            self.assertIn(sentence, prompt)
            self.assertIn(f"at source word {anchor!r}", prompt)
            atoms = fields.schema(key)["$defs"]["argument"]["oneOf"][0]["enum"]
            self.assertTrue({"catalog-east", "mirror-west"} <= set(atoms))
        args = {"s1": {"item": "mirror-west"}, "s2": {"item": "catalog-east"}}
        body = fields.reply(args)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["mirror-west", "catalog-east"], [op["params"]["item"] for op in body])

    def test_selected_retry_and_failure_handler_compose_without_model_placing_occurrences(self):
        clauses = ClauseSelection(self.dialogue)
        layout = clauses.next({"c1": clause("READ"), "c2": clause(controls=["@retry"]),
                               "c3": clause(on_failure=["NOTICE"])})
        bounds = {"maxAttempts": 4, "delaySeconds": 6, "handlerTiming": "after exhaustion", "afterHandler": "failed"}
        fields = layout.next(bounds)
        self.assertEqual(set(bounds), set(layout.schema()["oneOf"][0]["required"]))
        protected = fields.body[0]
        retry = protected["body"][0]
        self.assertEqual(("retry", 4, 6), (retry["kind"], retry["maxAttempts"], retry["delaySeconds"]))
        self.assertEqual(["READ"], [step["capability"] for step in retry["body"]])
        self.assertEqual(["NOTICE"], [step["capability"] for step in protected["onFailure"]])
        self.assertEqual("propagate", protected["disposition"])
        self.assertEqual("recover", layout.next({**bounds, "afterHandler": "continue"}).body[0]["disposition"])
        for bad in ({"first": "s2"}, {"maxAttempts": True}, {"afterHandler": "unknown"},
                    {"handlerTiming": "after each failed attempt"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                layout.next({**bounds, **bad})

    def test_reviewed_retry_paths_offer_only_the_remaining_control_decisions(self):
        selection = ClauseSelection(self.dialogue)
        layout = selection.plan({"c1": clause("READ"), "c2": clause(controls=["@retry"]),
                                 "c3": clause(on_failure=["NOTICE"])}, reviewed_paths=True)
        self.assertEqual({"maxAttempts", "delaySeconds"}, set(layout.schema()["properties"]))
        self.assertNotIn("$defs", layout.schema())
        policy = {"maxAttempts": 2, "delaySeconds": 1}
        for field, value, wording in (("maxAttempts", None, "total attempts"), ("delaySeconds", None, "seconds")):
            reply = layout.next({**policy, field: value})
            self.assertEqual("clarify", reply["kind"])
            self.assertIn(wording, reply["questions"][0]["question"])
        timing = layout.next(policy)
        self.assertEqual("clarify", timing.next({"timing": "unspecified"}).next({"timing": "unspecified"})["kind"])
        outcome = timing.next({"timing": "after exhaustion"})
        self.assertEqual("recover", outcome.next({"afterHandler": "continue"}).body[0]["disposition"])
        self.assertEqual("propagate", outcome.next({"afterHandler": "failed"}).body[0]["disposition"])
        with self.assertRaisesRegex(ValueError, "exhaustion handler"):
            timing.next({"timing": "retry the handler"})
        with self.assertRaisesRegex(ValueError, "retry bounds"):
            layout.next({"body": ["s1", "s2"]})

    def test_retry_and_handler_can_protect_different_operations(self):
        self.payload["input"]["request"]["userText"] = (
            "Read catalog-east up to three times. Inspect mirror-west once. If inspection fails, notify duty-team.")
        selection = ClauseSelection(StagedDialogue(self.payload)).next({
            "c1": clause("READ", controls=["@retry"]), "c2": clause("INSPECT"), "c3": clause(on_failure=["NOTICE"])})
        self.assertIn("body", selection.schema()["oneOf"][0]["properties"])
        fields = selection.next({"body": [
            {"retry": ["s1"], "maxAttempts": 3, "delaySeconds": 0},
            {"attempt": ["s2"], "onFailure": ["s3"], "disposition": "propagate"}]})
        retry, attempt = fields.body
        self.assertEqual(("retry", "READ"), (retry["kind"], retry["body"][0]["capability"]))
        self.assertEqual(("attempt", "INSPECT", "NOTICE"),
                         (attempt["kind"], attempt["body"][0]["capability"], attempt["onFailure"][0]["capability"]))

    def test_explicit_retry_layout_preserves_native_handler_scope(self):
        layout = ClauseSelection(self.dialogue).next({"c1": clause({"at": "1:Read", "do": "READ"}, controls=["@retry"]), "c2": clause(),
                                                      "c3": clause(on_failure=[{"at": "3:notify", "do": "NOTICE"}])})
        self.assertTrue(any("body" in v.get("properties", {}) for v in layout.schema()["oneOf"]))
        retry = {"retry": ["s1"], "maxAttempts": 3, "delaySeconds": 0}
        after = {"attempt": [retry], "onFailure": ["s2"], "disposition": "propagate"}
        result = layout.next({"body": [after]}).body[0]
        self.assertEqual(("attempt", "retry", "NOTICE"),
                         (result["kind"], result["body"][0]["kind"], result["onFailure"][0]["capability"]))
        each = {"attempt": ["s1"], "onFailure": ["s2"], "disposition": "propagate"}
        with self.assertRaisesRegex(ValueError, "unsupported inside retry"):
            layout.next({"body": [{**retry, "retry": [each]}]})
        with self.assertRaisesRegex(ValueError, "omitted selected controls"):
            layout.next({"body": [{"attempt": ["s1"], "onFailure": ["s2"], "disposition": "propagate"}]})

    def test_general_layout_rejects_lost_or_unrequested_controls(self):
        clauses = ClauseSelection(self.dialogue)
        layout = clauses.next({"c1": clause("READ"), "c2": clause(controls=["@retry"]), "c3": clause()})
        with self.assertRaisesRegex(ValueError, "omitted selected controls"):
            layout.next({"body": ["s1"]})
        self.assertEqual("retry", layout.next({"body": [
            {"retry": ["s1"], "maxAttempts": 2, "delaySeconds": 1}]}).body[0]["kind"])
        reorder = clauses.next({"c1": clause("READ"), "c2": clause(controls=["@order"]), "c3": clause()})
        with self.assertRaisesRegex(ValueError, "added or omitted"):
            reorder.next({"body": [{"retry": ["s1"], "maxAttempts": 2, "delaySeconds": 1}]})

    def test_repeated_actions_require_distinct_occurrences_in_the_same_clause(self):
        self.payload["input"]["request"]["userText"] = "Read north and read south. Leave west alone."
        reader = ClauseSelection(StagedDialogue(self.payload))
        first = {"at": "1:Read", "do": "READ"}
        second = {"at": "4:read", "do": "READ"}
        fields = reader.next({"c1": clause(first, second), "c2": clause()}).next({"occurrences": 2})
        reply = fields.reply({"s1": {"item": {"quote": "north"}}, "s2": {"item": {"quote": "south"}}})
        steps = reply["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["north", "south"], [s["params"]["item"] for s in steps])
        for invalid in ([first, first], [first, {**first, "do": "catalog.read@catalog"}],
                        [first, {"at": "2:west", "do": "READ"}], [first, "READ"]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                reader.next({"c1": clause(*invalid), "c2": clause()})

    def test_occurrence_review_preserves_other_sentences_and_stops_on_ambiguous_subsets(self):
        self.payload["input"]["request"]["userText"] = "Read the north catalog. Inspect south."
        reader = ClauseSelection(StagedDialogue(self.payload))
        reads = [{"at": anchor, "do": "READ"} for anchor in reader.anchors(reader.clauses["c1"])]
        selected = {"c1": clause(*reads, controls=["@manual"]), "c2": clause("INSPECT")}
        for count, expected in [(0, ["INSPECT"]), (1, ["READ", "INSPECT"]), (4, ["READ"] * 4 + ["INSPECT"])]:
            with self.subTest(count=count):
                review = reader.next(selected)
                self.assertEqual({"sentence": reader.clauses["c1"], "operation": "READ"},
                                 json.loads(review.messages()[1]["content"]))
                plan = review.next({"occurrences": count})
                self.assertTrue(plan.manual)
                self.assertEqual(expected, [slot.choice.selector["capability"] for slot in plan.slots.values()])
        for invalid in ({"occurrences": 2}, {"occurrences": 5}, {"occurrences": -1}, {"occurrences": True},
                        {"occurrences": "1"}, {"occurrences": 1, "add": "NOTICE"}):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                reader.next(selected).next(invalid)
        retry = {**selected, "c1": {**selected["c1"], "controls": ["@retry"]}}
        with self.assertRaisesRegex(ValueError, "owning this control"):
            reader.next(retry).next({"occurrences": 0})
        self.assertEqual(4, len(selected["c1"]["actions"]))

    def test_mixed_repetition_preserves_the_retained_position_and_unrelated_operands(self):
        self.payload["input"]["request"]["userText"] = "Read north then approve then read south. Inspect south."
        reader = ClauseSelection(StagedDialogue(self.payload))
        north = {"at": "2:north", "do": "READ"}
        approve = {"at": "4:approve", "do": "APPROVE"}
        south = {"at": "7:south.", "do": "READ"}
        selected = {"c1": clause(north, approve, south), "c2": clause("INSPECT")}

        kept = reader.next(selected).next({"occurrences": 1})
        self.assertEqual([north["at"], south["at"]], kept.schema()["properties"]["at"]["enum"])
        for invalid in ({"at": approve["at"]}, {"at": "1:Read"}, {"at": south["at"], "do": "NOTICE"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                kept.next(invalid)
        fields = kept.next({"at": south["at"]})
        self.assertEqual(["APPROVE", "READ", "INSPECT"], [op["capability"] for op in fields.body])
        self.assertEqual(south["at"], fields.slots["s2"].anchor)
        self.assertEqual("s1", fields.slots["s2"].previous)
        both = reader.next(selected).next({"occurrences": 2})
        self.assertEqual(["READ", "APPROVE", "READ", "INSPECT"], [op["capability"] for op in both.body])
        self.assertEqual([north, approve, south], selected["c1"]["actions"])

    def test_counts_on_two_paths_are_independent_even_for_the_same_selector(self):
        self.payload["input"]["request"]["userText"] = "Read north then read south, on failure read east and read west."
        reader = ClauseSelection(StagedDialogue(self.payload))
        words = list(reader.anchors(reader.clauses["c1"]))
        north, south, east, west = [{"at": words[i], "do": "READ"} for i in (1, 4, 8, 11)]
        selected = {"c1": clause(north, south, on_failure=[east, west])}
        ordinary = reader.next(selected)
        self.assertEqual("actions", json.loads(ordinary.messages()[1]["content"])["path"])
        handler = ordinary.next({"occurrences": 2})
        self.assertEqual("onFailure", json.loads(handler.messages()[1]["content"])["path"])
        choose = handler.next({"occurrences": 1})
        self.assertEqual([east["at"], west["at"]], choose.schema()["properties"]["at"]["enum"])
        layout = choose.next({"at": west["at"]})
        self.assertEqual(["s1", "s2"], layout.ordinary)
        self.assertEqual({"c1": ["s3"]}, layout.handlers)
        self.assertEqual(west["at"], layout.operations["s3"]["at"])

    def test_repeated_failure_notifications_keep_their_handler_and_user_context(self):
        self.payload["input"]["request"]["userText"] = "Read north. On failure alert duty."
        self.payload["input"]["userAnswers"] = [{"question": "Which team?", "answer": "duty"}]
        reader = ClauseSelection(StagedDialogue(self.payload))
        selected = {"c1": clause("READ"), "c2": clause(on_failure=[
            {"at": "3:alert", "do": "NOTICE"}, {"at": "4:duty.", "do": "NOTICE"}])}
        review = reader.next(selected)
        self.assertEqual("duty", review.messages()[-2]["content"])
        self.assertEqual("On failure alert duty.", json.loads(review.messages()[-1]["content"])["sentence"])
        with self.assertRaisesRegex(ValueError, "owning this control"):
            reader.next(selected).next({"occurrences": 0})
        layout = review.next({"occurrences": 1})
        self.assertEqual(["s1"], layout.ordinary)
        self.assertEqual({"c2": ["s2"]}, layout.handlers)

    def test_two_retries_cannot_collapse_into_one_shared_retry(self):
        self.payload["input"]["request"]["userText"] = "Read north twice. Inspect south three times."
        selections = ClauseSelection(StagedDialogue(self.payload))
        layout = selections.next({"c1": clause({"at": "1:Read", "do": "READ"}, controls=["@retry"]),
                                  "c2": clause({"at": "1:Inspect", "do": "INSPECT"}, controls=["@retry"])})
        def retry(ids, maximum):
            return {"retry": ids, "maxAttempts": maximum, "delaySeconds": 0}
        for candidate in ([retry(["s1", "s2"], 2)], [retry(["s1"], 2), "s2"]):
            with self.subTest(layout=candidate), self.assertRaisesRegex(ValueError, "omitted selected controls"):
                layout.next({"body": candidate})
        fields = layout.next({"body": [retry(["s1"], 2), retry(["s2"], 3)]})
        self.assertEqual([2, 3], [region["maxAttempts"] for region in fields.body])

    def test_retry_uses_the_source_operation_and_its_attempt_count(self):
        self.payload["input"]["request"]["userText"] = (
            "Read north twice. Inspect south three times. Read east.")
        layout = ClauseSelection(StagedDialogue(self.payload)).next({
            "c1": clause("READ", controls=["@retry"]), "c2": clause("INSPECT", controls=["@retry"]),
            "c3": clause("READ"),
        })

        def retry(slot, maximum):
            return {"retry": [slot], "maxAttempts": maximum, "delaySeconds": 0}

        for wrong in ([retry("s1", 3), retry("s2", 2), "s3"],
                      [retry("s1", 2), "s2", retry("s3", 3)]):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "Retry.*source"):
                layout.next({"body": wrong})
        result = layout.next({"body": [retry("s1", 2), retry("s2", 3), "s3"]})
        self.assertEqual(["retry", "retry", "operation"], [node["kind"] for node in result.body])

    def test_local_retry_requires_an_explicit_total_not_an_inferred_or_cross_clause_bound(self):
        for text, expected in (
            ("Read north twice.", (2, None)), ("Inspect south at most 12 times.", (12, None)),
            ("Validate staging, up to 2 attempts with zero seconds between attempts.", (2, 0)),
            ("Verify west at most four attempts with one second between attempts.", (4, 1)),
            ("Retry north twice.", None), ("Read north at least 3 times.", None),
            ("Read north and south twice.", None), ("Zkontroluj server dvakrát.", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, local_retry_policy(text))

    def test_named_forward_reference_and_multiple_protected_actions_remain_valid(self):
        self.payload["input"]["request"]["userText"] = (
            "Read west. On failure  of the checks below, notify duty. Read north. Inspect south.")
        layout = ClauseSelection(StagedDialogue(self.payload)).next({
            "c1": clause("READ"), "c2": clause(on_failure=["NOTICE"]),
            "c3": clause("READ"), "c4": clause("INSPECT"),
        })
        result = layout.next({"c2": {"first": "s3", "last": "s4", "disposition": "propagate"}})
        self.assertEqual(["READ", "INSPECT"], [node["capability"] for node in result.body[1]["body"]])

    def test_portfolio_readiness_cannot_exchange_retry_policies_or_alerts(self):
        # Only supply the selected operations, never the independent scenario checks.
        portfolio = json.loads((EXAMPLES.parents[1] / "conformance/goal-scenarios/portfolio.json").read_text())
        self.payload["input"]["request"]["userText"] = next(
            case["goals"][0] for case in portfolio["scenarios"] if case["id"] == "independent-readiness")
        self.payload["input"]["capabilityCatalog"].append(capability("VERIFY", ["resource", "criteria"]))
        layout = ClauseSelection(StagedDialogue(self.payload)).next({
            "c1": clause("VERIFY", controls=["@retry"]), "c2": clause(on_failure=["NOTICE"]),
            "c3": clause("VERIFY", controls=["@retry"]), "c4": clause(on_failure=["NOTICE"]),
            "c5": clause(),
        })

        def policy(operation, maximum, delay):
            return {"retry": [operation], "maxAttempts": maximum, "delaySeconds": delay}

        def review(east, west, east_alert="s2", west_alert="s4"):
            def region(retry, alert):
                return {"attempt": [retry], "onFailure": [alert], "disposition": "recover"}
            return layout.next({"body": [region(east, east_alert), region(west, west_alert)]})

        east, west = policy("s1", 2, 2), policy("s3", 3, 7)
        plan = review(east, west)
        for label, e, w, e_alert, w_alert, diagnostic in (
            ("bound", policy("s1", 3, 2), policy("s3", 2, 7), "s2", "s4", "Retry.*source"),
            ("delay", policy("s1", 2, 7), policy("s3", 3, 2), "s2", "s4", "Retry.*source"),
            ("alert", east, west, "s4", "s2", "Failure handler.*source"),
        ):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, diagnostic):
                review(e, w, e_alert, w_alert)
        args = {
            "s1": {"resource": "relay-east", "criteria": "ready"}, "s2": {"recipient": "east-duty"},
            "s3": {"resource": "relay-west", "criteria": "ready"}, "s4": {"recipient": "west-duty"},
        }
        regions = plan.reply(args)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([(2, 2, "relay-east", "east-duty"), (3, 7, "relay-west", "west-duty")], [
            (r["body"][0]["maxAttempts"], r["body"][0]["delaySeconds"],
             r["body"][0]["body"][0]["params"]["resource"], r["onFailure"][0]["params"]["recipient"])
            for r in regions
        ])

    def test_short_retry_exhaustion_layout_preserves_explicit_delay(self):
        self.payload["input"]["request"]["userText"] = (
            "Read north, up to 2 attempts with zero seconds between attempts. Only on exhaustion notify duty.")
        layout = ClauseSelection(StagedDialogue(self.payload)).next({
            "c1": clause("READ", controls=["@retry"]), "c2": clause(on_failure=["NOTICE"]),
        })
        bounds = {"maxAttempts": 2, "delaySeconds": 0, "handlerTiming": "after exhaustion", "afterHandler": "failed"}
        self.assertEqual(0, layout.next(bounds).body[0]["body"][0]["delaySeconds"])
        with self.assertRaisesRegex(ValueError, "Retry.*0s.*source"):
            layout.next({**bounds, "delaySeconds": 1})

    def test_handler_membership_survives_general_layout(self):
        self.payload["input"]["request"]["userText"] = (
            "Read north. On failure inspect north and notify duty. Read south. On failure notify south.")
        clauses = ClauseSelection(StagedDialogue(self.payload))
        layout = clauses.next({
            "c1": clause("READ"),
            "c2": clause(on_failure=[{"at": "3:inspect", "do": "INSPECT"}, {"at": "6:notify", "do": "NOTICE"}]),
            "c3": clause("READ"),
            "c4": clause(on_failure=["NOTICE"], controls=["@order"]),
        })
        def region(task, handler):
            return {"attempt": [task], "onFailure": handler, "disposition": "recover"}
        with self.assertRaisesRegex(ValueError, "distinct failure handlers"):
            layout.next({"body": [region("s1", ["s2", "s5"]), region("s4", ["s3"])]})
        with self.assertRaisesRegex(ValueError, "Failure handler.*source"):
            layout.next({"body": [region("s1", ["s5"]), region("s4", ["s2", "s3"])]})
        plan = layout.next({"body": [region("s1", ["s2", "s3"]), region("s4", ["s5"])]})
        self.assertEqual([2, 1], [len(region["onFailure"]) for region in plan.body])

    def test_boolean_value_from_another_clause_remains_decodable(self):
        self.payload["input"]["request"]["userText"] = "Read north. Set flagged to false."
        action = self.payload["input"]["moduleBindings"][0]
        action["inputs"]["flagged"] = "boolean"
        action["requiredInputs"].append("flagged")
        action["literalKinds"]["boolean"] = ["boolean"]
        plan = ClauseSelection(StagedDialogue(self.payload)).next({"c1": clause("catalog.read@catalog"), "c2": clause()})
        alternatives = plan.schema("s1")["$defs"]["booleanArgument"]["oneOf"]
        self.assertIn({"enum": ["false"]}, alternatives)
        step = plan.reply({"s1": {"item": "north", "flagged": "false"}})["normalizedIntent"]["workflows"][0]["body"][0]
        self.assertIs(False, step["params"]["flagged"])

    def test_argument_schema_does_not_force_optional_values(self):
        self.payload["input"]["capabilityCatalog"][0]["optionalParams"] = ["label"]
        details = StagedDialogue(self.payload).details({"manual": False, "body": [operation("READ", "catalog-east")]})
        step = details.schema("s1")["properties"]["s1"]
        self.assertIn("label", step["properties"])
        self.assertEqual(["item"], step["required"])
        result = details.reply({"s1": {"item": "catalog-east"}})
        self.assertEqual({"item": "catalog-east"},
                         result["normalizedIntent"]["workflows"][0]["body"][0]["params"])

    def test_sparse_optional_roles_accept_absence_and_an_explicit_environment(self):
        self.payload["input"]["capabilityCatalog"].append({
            **capability("SURVEY", []), "optionalParams": ["destination", "environment"]})
        sentence = "Observe west-bay inside Potom."
        self.payload["input"]["request"]["userText"] = sentence
        author = StagedDialogue(self.payload)
        fields = author.details({"manual": False, "body": [operation("SURVEY", sentence)]})
        for bindings, expected in (
            ([], {}),
            ([{"value": "west-bay", "field": "destination"}], {"destination": "west-bay"}),
            ([{"value": "west-bay", "field": "destination"}, {"value": "Potom", "field": "environment"}],
             {"destination": "west-bay", "environment": "Potom"}),
        ):
            intent = SlotArguments(fields).accept({"s1": {"bindings": bindings}})["normalizedIntent"]
            self.assertEqual(expected, intent["workflows"][0]["body"][0]["params"])

    def test_sparse_rows_cannot_duplicate_fields_or_introduce_values(self):
        self.payload["input"]["capabilityCatalog"].append({
            **capability("SURVEY", []), "optionalParams": ["label"]})
        fields = StagedDialogue(self.payload).details({"manual": False, "body": [operation("SURVEY", "catalog-east")]})
        label = {"field": "label", "value": "catalog-east"}
        for bindings in ([label, label], [dict(label, value="invented")], [dict(label, value=None)],
                         [dict(label, field="unknown")], {}, [dict(label, extra=True)]):
            with self.subTest(bindings=bindings), self.assertRaises(ValueError):
                SlotArguments(fields).accept({"s1": {"bindings": bindings}})

    def test_sparse_value_and_field_must_share_a_compatible_visible_output(self):
        action = self.payload["input"]["moduleBindings"][0]
        action["inputs"].update(note="text", signal="boolean")
        action["literalKinds"]["boolean"] = ["boolean"]
        action["requiredInputs"] = []
        self.payload["input"]["capabilityCatalog"][0]["requiredParams"] = []
        fields = StagedDialogue(self.payload).details({"manual": False, "body": [
            operation("catalog.read@catalog", "catalog-east"), operation("catalog.read@catalog", "duty-team")]})
        def bind_last(output):
            binder = SlotArguments(fields)
            binder.accept({"s1": {"bindings": [{"field": "item", "value": "catalog-east"}]}})
            return binder.accept({"s2": {"bindings": [{"value": {"from": output}, "field": "signal"}]}})
        result = bind_last("s1.ok")["normalizedIntent"]["workflows"][0]["body"][1]
        self.assertEqual("ref:s1.ok", result["params"]["signal"])
        for output in ("s1.record", "s2.ok", "unknown.ok"):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, "compatible"):
                bind_last(output)
        types = fields.schema("s2")["properties"]["s2"]["properties"]["bindings"]["items"]["oneOf"]
        options = {tuple(t["properties"]["field"]["enum"]): json.dumps(t["properties"]["value"]) for t in types}
        self.assertIn("s1.ok", options[("signal",)])
        self.assertNotIn("s1.record", options[("signal",)])

    def run_model(self, decisions, budget=80, source="Notify duty-team."):
        self.payload["input"]["request"]["userText"] = source
        llm = Mock()
        llm.create_chat_completion.side_effect = [
            {"usage": {"prompt_tokens": 19, "completion_tokens": used}, "id": str(index),
             "choices": [{"finish_reason": finish, "message": {"content": json.dumps(value)}}]}
            for index, (value, used, finish) in enumerate(decisions)]
        grammar = SimpleNamespace(from_json_schema=lambda source, verbose: json.loads(source))
        with patch.dict(sys.modules, llama_cpp=SimpleNamespace(LlamaGrammar=grammar)):
            result, usage, _ = staged_completion(llm, self.payload, output_tokens=budget)
        return result, usage, llm.create_chat_completion.call_args_list

    def test_standalone_gate_message_needs_distinct_source_text(self):
        self.payload["input"]["capabilityCatalog"][-1]["optionalParams"] = ["message"]
        def run(goal, decisions):
            outline = {"manual": False, "body": [operation("APPROVE", goal)]}
            return self.run_model([(outline, 5, "stop"), *((value, 3, "stop") for value in decisions)], source=goal)
        bare = "Require operator approval."
        for first in ({"message": None}, {"message": bare}):
            result, _, calls = run(bare, [first, {"requiresCustomMessage": False}])
            self.assertEqual({}, result["normalizedIntent"]["workflows"][0]["body"][0]["params"])
            self.assertEqual(3, len(calls))
        unknown = "Ask for approval with a custom message to be supplied later."
        result, _, _ = run(unknown, [{"message": unknown}, {"requiresCustomMessage": True}])
        self.assertEqual("clarify", result["kind"])
        explicit = 'Require approval with the message "After".'
        result, _, _ = run(explicit, [{"message": "After"}])
        self.assertEqual({"message": "After"}, result["normalizedIntent"]["workflows"][0]["body"][0]["params"])
        result, _, _ = run(explicit, [{"message": "Invented message"}])
        self.assertEqual("cannot-plan", result["kind"])

    def test_gate_with_available_data_keeps_context_and_output_bindings(self):
        self.payload["input"]["capabilityCatalog"][-1]["optionalParams"] = ["message"]
        for context, steps, key in (({"note": "review"}, [operation("APPROVE", "approval")], "s1"),
                                    ({}, self.body[:2], "s2")):
            self.payload["input"]["request"]["context"] = context
            plan = StagedDialogue(self.payload).details({"manual": False, "body": steps})
            args = SlotArguments(plan)
            self.assertIsNone(args.display_gate)
            self.assertIn("bindings", plan.schema(key)["properties"][key]["properties"])

    def test_two_inferences_share_the_output_budget_and_charge_actual_inputs(self):
        outline = {"manual": False, "body": [operation("NOTICE", "duty-team")]}
        result, usage, calls = self.run_model([(outline, 13, "stop"), ({"s1": {"recipient": "duty-team"}}, 11, "stop")])
        self.assertEqual({"prompt_tokens": 38, "completion_tokens": 24}, usage)
        self.assertEqual([80, 67], [call.kwargs["max_tokens"] for call in calls])
        self.assertEqual("duty-team", result["normalizedIntent"]["workflows"][0]["body"][0]["params"]["recipient"])
        self.assertEqual(0, result["report"]["confidence"]["overall"])
        result, usage, calls = self.run_model([(outline, 80, "stop")])
        self.assertEqual(("cannot-plan", 80, 1), (result["kind"], usage["completion_tokens"], len(calls)))

    def test_terminal_at_either_pass_withholds_partial_work(self):
        outline = {"manual": False, "body": [operation("NOTICE", "duty-team")]}
        cases = [([({"question": "Which channel?"}, 8, "stop")], "clarify"),
                 ([(outline, 8, "stop"), ({"s1": {"recipient": {"missing": True}}}, 6, "stop")], "clarify"),
                 ([(outline, 8, "stop"), ({"limitation": "No matching service"}, 9, "stop")], "cannot-plan"),
                 ([(outline, 8, "stop"), ("partial reply", 72, "length")], "cannot-plan")]
        for turns, kind in cases:
            with self.subTest(turns=turns):
                result, _, calls = self.run_model(turns)
                self.assertEqual(kind, result["kind"])
                self.assertNotIn("normalizedIntent", result)
                self.assertEqual(len(turns), len(calls))

    def test_each_operation_gets_its_own_fields_producers_and_token_accounting(self):
        turns = [({"c1": clause("catalog.read@catalog"), "c2": clause("INSPECT")}, 13, "stop"),
                 ({"s1": {"item": "stock-east"}}, 10, "stop"),
                 ({"s2": {"source": {"from": "s1.record"}}}, 9, "stop")]
        result, usage, calls = self.run_model(turns, source="Read stock-east. Inspect its result.")
        self.assertEqual({"prompt_tokens": 57, "completion_tokens": 32}, usage)
        self.assertEqual([80, 67, 57], [call.kwargs["max_tokens"] for call in calls])
        first, second = [call.kwargs["grammar"] for call in calls[1:]]
        self.assertEqual(["s1"], first["required"])
        self.assertEqual(["s2"], second["required"])
        self.assertNotIn("s1.record", json.dumps(first))
        self.assertIn("s1.record", json.dumps(second))
        self.assertNotIn('"ask"', json.dumps(second))
        self.assertEqual("ref:s1.record", result["normalizedIntent"]["workflows"][0]["body"][1]["params"]["source"])

    def test_word_by_word_inflation_uses_one_count_and_one_binding_within_the_shared_budget(self):
        sentence = "Read the north catalog."
        selected = {"c1": clause(*[{"at": k, "do": "READ"} for k in ClauseSelection.anchors(sentence)]),
                    "c2": clause()}
        turns = [(selected, 12, "stop"), ({"occurrences": 1}, 4, "stop"), ({"s1": {"item": "north"}}, 6, "stop")]
        result, usage, calls = self.run_model(turns, source=sentence + " That is the entire job.")
        steps = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([("READ", "north")], [(step["capability"], step["params"]["item"]) for step in steps])
        self.assertEqual(22, usage["completion_tokens"])
        self.assertEqual([80, 68, 64], [call.kwargs["max_tokens"] for call in calls])
        result, _, calls = self.run_model([(selected, 12, "stop"), ({"occurrences": 1}, 68, "stop")],
                                          source=sentence + " That is the entire job.")
        self.assertEqual(("cannot-plan", 2), (result["kind"], len(calls)))

    def test_two_inflated_operations_in_one_sentence_keep_separate_counts_and_bindings(self):
        source = "After operator approval read north from the catalog. Inspect north."
        first = [{"at": a, "do": "APPROVE"} for a in ("1:After", "2:operator", "3:approval")]
        second = [{"at": a, "do": "READ"} for a in ("4:read", "5:north", "8:catalog.")]
        selection = {"c1": clause(*first, *second), "c2": clause("INSPECT")}
        turns = [(selection, 10, "stop"), ({"occurrences": 1}, 3, "stop"), ({"at": "3:approval"}, 3, "stop"),
                 ({"occurrences": 1}, 3, "stop"), ({"at": "5:north"}, 3, "stop"),
                 ({"s1": {}}, 3, "stop"), ({"s2": {"item": "north"}}, 4, "stop"),
                 ({"s3": {"source": {"from": "s2"}}}, 5, "stop")]
        result, _, calls = self.run_model(turns, source=source)
        body = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["APPROVE", "READ", "INSPECT"], [step["capability"] for step in body])
        self.assertEqual("north", body[1]["params"]["item"])
        self.assertEqual("ref:s2", body[2]["params"]["source"])
        self.assertEqual(["s1"], body[1]["requires"])
        for call, operation, expected in ((calls[2], "APPROVE", first), (calls[4], "READ", second)):
            focus = json.loads(call.args[0][-1]["content"])
            self.assertEqual((operation, [item["at"] for item in expected]), (focus["operation"], focus["candidateWords"]))

    def test_retry_path_repair_preserves_budget_order_and_failure_disposition(self):
        source = "Read north. Try no more than four times seven seconds apart. Only on exhaustion alert duty and fail."
        draft = {"c1": clause("READ", on_failure=["NOTICE"], controls=["@retry", "@manual"]),
                 "c2": clause(controls=["@retry"]), "c3": clause("NOTICE", controls=["@manual"])}
        bounds = {"maxAttempts": 4, "delaySeconds": 7}
        turns = [(draft, 12, "stop"), ({"path": "normal", "retry": False, "manualLaunch": False}, 6, "stop"),
                 ({"path": "failure only", "manualLaunch": False}, 5, "stop"), (bounds, 4, "stop"), ({"timing": "after exhaustion"}, 2, "stop"),
                 ({"afterHandler": "failed"}, 2, "stop"),
                 ({"s1": {"item": "north"}}, 4, "stop"), ({"s2": {"recipient": "duty"}}, 4, "stop")]
        result, usage, calls = self.run_model(turns, source=source)
        intent = result["normalizedIntent"]
        self.assertNotIn("triggers", intent)
        protected, = intent["workflows"][0]["body"]
        retry, = protected["body"]
        work, = retry["body"]
        handler, = protected["onFailure"]
        self.assertEqual(("READ", {"item": "north"}, 4, 7),
                         (work["capability"], work["params"], retry["maxAttempts"], retry["delaySeconds"]))
        self.assertEqual(("NOTICE", {"recipient": "duty"}, "propagate"),
                         (handler["capability"], handler["params"], protected["disposition"]))
        ambiguous = turns[:5] + [({"afterHandler": "unspecified"}, 3, "stop")] * 2
        clarification, spent, asked = self.run_model(ambiguous, source=source)
        self.assertEqual(("clarify", 7, 35), (clarification["kind"], len(asked), spent["completion_tokens"]))
        self.assertEqual("Only on exhaustion alert duty and fail.", asked[5].args[0][-1]["content"])
        self.assertEqual(source, asked[6].args[0][-1]["content"])
        later = turns[:5] + [({"afterHandler": "unspecified"}, 3, "stop")] + turns[5:]
        later_result, _, _ = self.run_model(later, source=source)
        self.assertEqual("propagate", later_result["normalizedIntent"]["workflows"][0]["body"][0]["disposition"])
        question, = clarification["questions"]
        self.assertIn("remain failed or continue", question["question"])
        self.assertEqual(39, usage["completion_tokens"])
        self.assertEqual([80, 68, 62, 57, 53, 51, 49, 45], [c.kwargs["max_tokens"] for c in calls])
        self.assertEqual({"sentence": "Read north.", "proposedOperations": ["READ", "NOTICE"]},
                         json.loads(calls[1].args[0][-1]["content"]))

    def test_retry_path_repair_cannot_add_an_action_or_drop_an_unrepresented_candidate(self):
        source = "Read north. Retry three times. On failure inspect south."
        draft = {"c1": clause("READ", on_failure=["NOTICE"]), "c2": clause(controls=["@retry"]), "c3": clause("INSPECT")}
        for first in ({"path": "normal", "operation": "INSPECT"}, {"path": "no action"}):
            result, _, _ = self.run_model([(draft, 5, "stop"), (first, 3, "stop")], source=source)
            self.assertEqual("cannot-plan", result["kind"])
        result, _, _ = self.run_model([(draft, 5, "stop"), ({"path": "normal"}, 3, "stop"),
                                      ({"path": "failure only"}, 3, "stop")], source=source)
        self.assertEqual("cannot-plan", result["kind"])
        self.assertIn("lost a selected operation", result["reason"])

    def test_one_sentence_can_be_corrected_without_replacing_accepted_steps(self):
        source = "Read north. On failure notify duty."
        selection = {"c1": clause("READ"), "c2": clause("NOTICE", on_failure=["NOTICE"])}
        corrected = {"occurrences": {"3:notify": {"do": "NOTICE", "path": "failure"}}, "controls": []}
        bounds = {"c2": {"first": "s1", "last": "s1", "disposition": "propagate"}}
        turns = [(selection, 12, "stop"), (corrected, 7, "stop"), (bounds, 8, "stop"),
                 ({"s1": {"item": "north"}}, 5, "stop"), ({"s2": {"recipient": "duty"}}, 6, "stop")]
        result, usage, calls = self.run_model(turns, source=source)
        protected = result["normalizedIntent"]["workflows"][0]["body"][0]
        self.assertEqual(["READ"], [step["capability"] for step in protected["body"]])
        self.assertEqual(["NOTICE"], [step["capability"] for step in protected["onFailure"]])
        self.assertEqual(38, usage["completion_tokens"])
        self.assertEqual([80, 68, 61, 53, 48], [call.kwargs["max_tokens"] for call in calls])
        self.assertEqual({"occurrences", "controls"},
                         set(calls[1].kwargs["grammar"]["oneOf"][0]["required"]))
        for invalid in ({"c1": clause("NOTICE"), "c2": corrected}, selection["c2"]):
            result, _, attempts = self.run_model([(selection, 10, "stop"), (invalid, 7, "stop")], source=source)
            self.assertEqual(("cannot-plan", 2), (result["kind"], len(attempts)))
        result, _, attempts = self.run_model([(selection, 80, "stop")], source=source)
        self.assertEqual(("cannot-plan", 1), (result["kind"], len(attempts)))

    def test_only_explicit_missing_fields_can_prompt_during_binding_and_source_echoes_are_declined(self):
        result, _, _ = self.run_model([({"question": "Notify duty-team?"}, 5, "stop")])
        self.assertEqual("cannot-plan", result["kind"])
        outline = {"manual": False, "body": [operation("NOTICE", "duty-team")]}
        for bad in ({"question": "Guess what I need?"}, {"s1": {"recipient": {"ask": "Notify duty-team."}}}):
            result, _, _ = self.run_model([(outline, 6, "stop"), (bad, 8, "stop")])
            self.assertEqual("cannot-plan", result["kind"])
        result, _, _ = self.run_model([(outline, 6, "stop"), ({"s1": {"recipient": {"missing": True}}}, 8, "stop")])
        self.assertIn("recipient", result["questions"][0]["question"])
        self.assertIn("NOTICE", result["questions"][0]["question"])
