"""Model and compiler boundaries for catalog-based authoring across unrelated source requests."""
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_completion, catalog_draft, instructions
from staged_profile import StagedDialogue


def inputs():
    catalog = []
    for name, required, optional in (("SAMPLE", ["resource"], []), ("DELIVER", ["destination"], ["content"])):
        catalog.append({"capability": name, "requiredParams": required, "optionalParams": optional,
                        "description": name.title(), "loweringStrategy": "standard", "bindingOnlyParams": [], "requiredDesignQuestions": []})
    return {"input": {"request": {"userText": "Sample node-blue. Deliver the returned value to observer.",
                                  "context": {}, "mode": "DRAFT"}, "userAnswers": [],
                      "previousResponse": None, "compilerFeedback": None, "moduleBindings": [], "capabilityCatalog": catalog},
            "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]}}


class Model:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []

    def create_chat_completion(self, **args):
        self.calls.append(args)
        response = next(self.replies)
        return {"id": str(len(self.calls)), "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                "choices": [{"finish_reason": "stop", "message": {"content": response}}]}


class CatalogAuthorTests(unittest.TestCase):
    def complete(self, model, limit=200):
        grammar = types.SimpleNamespace(from_json_schema=lambda *args, **kwargs: object())
        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar)}):
            return catalog_completion(model, inputs(), limit)

    def test_repairs_missing_work_and_checks_the_actual_materialized_value(self):
        complete = 'v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v)'
        model = Model(['SAMPLE(resource="node-blue")', json.dumps({"corrections": [
            {"source": "Deliver the returned value to observer.", "change": "Deliver the current result."}]}),
                       complete, '{"corrections":[]}'])
        response, usage, request_id = self.complete(model)
        body = response["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("ref:" + body[0]["id"], body[1]["params"]["content"])
        self.assertEqual({"completion_tokens": 20, "prompt_tokens": 40}, usage)
        self.assertEqual("4", request_id)
        self.assertIn('"content":"ref:s1"', model.calls[-1]["messages"][-1]["content"])

    def test_bad_field_never_reaches_source_review_and_uses_one_shared_budget(self):
        model = Model(['v = SAMPLE(resource="node-blue")\nDELIVER(destination="observer", content=v.id)'])
        response, usage, _ = self.complete(model, 27)
        self.assertEqual("cannot-plan", response["kind"])
        self.assertEqual(5, usage["completion_tokens"])
        self.assertEqual(1, len(model.calls))

    def test_review_cannot_supply_external_operands(self):
        model = Model(['SAMPLE(resource="node-blue")', '{"corrections":[{"source":"fabricated site","change":"add a call"}]}'] * 3)
        response, _, _ = self.complete(model)
        self.assertEqual("cannot-plan", response["kind"])
        self.assertNotIn("normalizedIntent", response)
        self.assertNotIn("fabricated site", model.calls[2]["messages"][-1]["content"])

    def test_installed_signatures_are_selected_from_custom_catalog(self):
        draft = catalog_draft(StagedDialogue(inputs()))
        self.assertEqual({"SAMPLE", "DELIVER"}, set(draft.choices))
        self.assertIn("DELIVER(destination, content?)", instructions(draft))
