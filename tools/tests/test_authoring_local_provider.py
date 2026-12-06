"""Exercise local GGUF setup and prompting without downloading model weights."""
import importlib.util
import io
import json
import hashlib
import os
import tempfile
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "examples/goal-authoring/local_gguf.py"
SPEC = importlib.util.spec_from_file_location("local_gguf", SCRIPT)
sys.path.insert(0, str(SCRIPT.parents[2] / "tools"))
PROVIDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROVIDER)


class LocalProviderSetupTests(unittest.TestCase):
    def test_only_verified_complete_weights_reach_the_cache(self):
        expected = b"example model"
        example = PROVIDER.ExampleModel("sample.gguf", "https://example.invalid/model", len(expected),
                                        hashlib.sha256(expected).hexdigest())
        with tempfile.TemporaryDirectory() as cache, patch.dict(os.environ, XDG_CACHE_HOME=cache), \
                patch.object(PROVIDER, "urlopen") as download:
            directory = Path(cache) / "horistum/models"
            for bad in (expected[:-1], b"x" * len(expected), expected + b"x"):
                download.return_value = io.BytesIO(bad)
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    PROVIDER.download_example(example)
                self.assertEqual([], list(directory.iterdir()))

            download.return_value = io.BytesIO(expected)
            path = PROVIDER.download_example(example)
            self.assertEqual(expected, path.read_bytes())
            download.reset_mock()
            self.assertEqual(path, PROVIDER.download_example(example))
            download.assert_not_called()

            path.write_bytes(b"x" * len(expected))
            download.side_effect = OSError("network unavailable")
            with self.assertRaises(OSError):
                PROVIDER.download_example(example)
            self.assertEqual(b"x" * len(expected), path.read_bytes())
            self.assertEqual([path], list(directory.iterdir()))

    def test_truncated_dialogue_is_reported_before_attempting_to_parse_partial_json(self):
        choice = {"finish_reason": "length", "message": {"content": '{"steps":['}}
        result = PROVIDER.completion_result(choice, object())
        self.assertEqual("cannot-plan", result["kind"])
        self.assertIn("token limit", result["reason"])
        full_dialogue_schema = {"oneOf": [{"properties": {"kind": {"const": "cannot-plan"}}}]}
        self.assertEqual(result, PROVIDER.completion_result(choice, None, full_dialogue_schema))
        with self.assertRaisesRegex(ValueError, "token limit"):
            PROVIDER.completion_result(choice, None, {"type": "object"})
        with self.assertRaises(json.JSONDecodeError):
            PROVIDER.completion_result(dict(choice, finish_reason="stop"), object())

    def test_example_and_user_file_get_distinct_defaults_and_existing_configs_survive(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            compiler = root / "flow-cli/build/install/flow-core/bin/flow-core"
            compiler.parent.mkdir(parents=True)
            compiler.touch()
            model = root / "user.gguf"
            model.write_bytes(b"small fixture")
            with patch.object(PROVIDER, "__file__", str(root / "examples/goal-authoring/local_gguf.py")), \
                    patch.object(PROVIDER, "download_example", return_value=model), \
                    patch.object(PROVIDER, "version", return_value="test"), \
                    patch.object(PROVIDER.subprocess, "check_output", return_value="head"):
                for index, (preset, profile, operations) in enumerate((
                    (PROVIDER.DEFAULT_EXAMPLE, None, True), (None, None, False),
                    (PROVIDER.DEFAULT_EXAMPLE, "full", False), (None, "operations", True), (None, "bindings", False),
                    (None, "bindings-v3", False),
                )):
                    args = SimpleNamespace(model=model, download_example=preset, profile=profile, out=root / f"config-{index}.json")
                    PROVIDER.configure(args)
                    original = args.out.read_bytes()
                    provider = json.loads(original)["provider"]
                    self.assertEqual(operations, provider["argv"][-2:] == ["--profile", "operations"])
                    binding = profile in ("bindings", "bindings-v3")
                    self.assertEqual(binding or profile == "full" or (profile is None and not preset),
                                     provider.get("includeModuleBindings", False))
                    if binding:
                        self.assertEqual(["--profile", profile], provider["argv"][-2:])
                        label = "bindings-v2" if profile == "bindings" else "bindings-v3"
                        self.assertEqual("llama-cpp-python/test/" + label, provider["version"])
                    with self.assertRaises(FileExistsError):
                        PROVIDER.configure(args)
                    self.assertEqual(original, args.out.read_bytes())


class LocalProviderPromptTests(unittest.TestCase):
    def test_every_catalog_entry_and_conversation_input_reaches_the_model(self):
        entries = [{"capability": name, "description": description, "requiredParams": ["scope"]}
                   for name, description in (("CATALOG_FIRST", "First operation"), ("CATALOG_NEXT", "Next operation"))]
        request = {"userText": "Use only the stated resources", "context": {"owner": "archive-team"}}
        observed = {"capabilityContracts": {"custom.yaml": "custom module contract"},
                    "infrastructureScope": {"operations": [
                        {"selectedBinding": "store.capture", "parameters": {"source": "Invoices"}},
                        {"selectedBinding": "reader.check", "regionPath": ["attempt", "body"],
                         "valueFrom": {"source": {"step": 1, "output": "snapshot"}}}]},
                    "compilerFeedback": {"diagnostic": "a missing dependency"},
                    "userAnswers": [{"id": "1:scope", "answer": "agreed scope"}],
                    "previousResponse": {"draft": "prior proposal"}}
        payload = {"instructions": "author a proposal", "output_schema": {"properties": {"marker": {"type": "string"}}},
                   "input": {"capabilityCatalog": entries, "request": request, **observed}}
        before = json.dumps(payload)
        system, user = PROVIDER.model_messages(payload)
        self.assertEqual(payload["output_schema"], json.loads(system["content"].split("Response schema:\n")[1]))
        self.assertEqual({"capabilityCatalog": entries, "request": request, **observed}, json.loads(user["content"]))
        self.assertEqual(before, json.dumps(payload))

        from authoring_host.contracts import public_contracts
        from authoring_host.dialogue import output_schema, VERSION
        payload["output_schema"] = output_schema(public_contracts(SCRIPT.parents[2])["outputSchema"], VERSION)
        binding = {"uses": "reader.check", "capabilities": ["CATALOG_NEXT"], "inputs": {"source": "text"},
                   "outputs": {"result": "boolean"}, "requiredSystemConfig": {"remote": ["address"]}}
        payload["input"]["moduleBindings"] = [binding]
        system, user = PROVIDER.model_messages(payload)
        self.assertNotIn("custom module contract", user["content"])
        self.assertNotIn("agreed scope", system["content"])
        context, ticket = user["content"].rsplit("\n\n", 1)
        context = json.loads(context)
        registry = context.pop("registry")
        self.assertEqual([binding], registry["actions"])
        self.assertEqual([e["capability"] for e in entries], [r[0] for r in next(iter(registry.values()))])
        self.assertEqual(request["userText"], ticket)
        self.assertEqual({"context": request["context"]}, context.pop("request"))
        self.assertEqual({k: v for k, v in observed.items() if k != "capabilityContracts"}, context)
        self.assertIn("onFailure", system["content"])
        self.assertNotIn('"$defs"', system["content"])
        del binding["outputs"]
        self.assertIn("custom module contract", PROVIDER.model_messages(payload)[1]["content"])

    def test_full_dialogue_grammar_preserves_literal_field_names_and_native_checks(self):
        self.assertIsNone(PROVIDER.dialogue_grammar({"type": "object"}, []))
        schema = {"oneOf": [{"properties": {"kind": {"const": "clarify"}, "pattern": {"type": "string"}},
                             "not": {"maxItems": 2001}}],
                  "$defs": {"question": {"type": "string", "pattern": r"\S", "maxLength": 1000},
                            "operation": {"required": ["id", "capability"],
                                          "properties": {"id": {"type": "string"}, "capability": {"type": "string"}}}}}
        original = json.dumps(schema)
        guide = PROVIDER.dialogue_grammar(schema, [{"capability": "NEW_CAPABILITY"}])
        self.assertIn("pattern", guide["oneOf"][0]["properties"])
        self.assertNotIn("not", guide["oneOf"][0])
        self.assertEqual({"type": "string"}, guide["$defs"]["question"])
        self.assertEqual({"enum": ["NEW_CAPABILITY"]}, guide["$defs"]["operation"]["properties"]["capability"])
        self.assertEqual(original, json.dumps(schema))

    def test_model_identity_covers_every_gguf_shard_in_order(self):
        with tempfile.TemporaryDirectory() as work:
            plain = Path(work) / "local.gguf"
            plain.write_bytes(b"weights")
            self.assertEqual("sha256:" + hashlib.sha256(b"weights").hexdigest(), PROVIDER.model_identity(plain))
            first = Path(work) / "local-00001-of-00002.gguf"
            second = Path(work) / "local-00002-of-00002.gguf"
            first.write_bytes(b"a")
            with self.assertRaises(FileNotFoundError):
                PROVIDER.model_identity(first)
            second.write_bytes(b"b")
            original = PROVIDER.model_identity(first)
            second.write_bytes(b"c")
            self.assertNotEqual(original, PROVIDER.model_identity(first))
            with self.assertRaises(ValueError):
                PROVIDER.model_identity(second)
