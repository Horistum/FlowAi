# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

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
from urllib.error import HTTPError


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

    def test_transient_weight_throttling_waits_once_then_verifies_the_same_model(self):
        raw = b"small verified model"
        model = PROVIDER.ExampleModel("part.gguf", "https://example.invalid/part", len(raw),
                                     hashlib.sha256(raw).hexdigest())
        for status, header, wait in ((429, "21", 21), (503, "Thu, 01 Jan 1970 00:01:07 GMT", 17), (429, None, 15)):
            headers = {"Retry-After": header} if header else {}
            error = HTTPError(model.url, status, "busy", headers, io.BytesIO())
            with self.subTest(header=header), tempfile.TemporaryDirectory() as cache, \
                    patch.dict(os.environ, XDG_CACHE_HOME=cache), patch.object(PROVIDER.time, "time", return_value=50), \
                    patch.object(PROVIDER.time, "sleep") as pause, \
                    patch.object(PROVIDER, "urlopen", side_effect=[error, io.BytesIO(raw)]) as download:
                self.assertEqual(raw, PROVIDER.download_example(model).read_bytes())
                pause.assert_called_once_with(wait)
                self.assertEqual(2, download.call_count)
                self.assertEqual(download.call_args_list[0], download.call_args_list[1])

    def test_weight_download_cannot_loop_ignore_retry_after_or_skip_integrity(self):
        model = PROVIDER.ExampleModel("part.gguf", "https://example.invalid/part", 3, "0" * 64)
        for status, delay, retry, failure in ((403, "1", False, HTTPError), (429, "61", False, HTTPError),
                                              (429, "unreadable", False, HTTPError), (429, "2", True, HTTPError),
                                              (503, "2", True, ValueError)):
            error = HTTPError(model.url, status, "busy", {"Retry-After": delay}, io.BytesIO())
            second = error if failure is HTTPError else io.BytesIO(b"bad")
            with self.subTest(status=status, delay=delay), tempfile.TemporaryDirectory() as cache, \
                    patch.dict(os.environ, XDG_CACHE_HOME=cache), patch.object(PROVIDER.time, "sleep") as pause, \
                    patch.object(PROVIDER, "urlopen", side_effect=[error, second]) as download:
                with self.assertRaises(failure):
                    PROVIDER.download_example(model)
                self.assertEqual(1 + int(retry), download.call_count)
                self.assertEqual(int(retry), pause.call_count)
                self.assertFalse(list((Path(cache) / "horistum/models").iterdir()))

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
                    (None, "bindings-v3", False), (None, "staged", False), (None, "composed", False),
                )):
                    args = SimpleNamespace(model=model, download_example=preset, profile=profile, out=root / f"config-{index}.json")
                    PROVIDER.configure(args)
                    original = args.out.read_bytes()
                    provider = json.loads(original)["provider"]
                    self.assertEqual(1500 if profile == "composed" else 900,
                                     json.loads(original)["budget"]["timeoutSeconds"])
                    self.assertEqual(operations, provider["argv"][-2:] == ["--profile", "operations"])
                    binding = profile in ("bindings", "bindings-v3")
                    self.assertEqual(binding or profile in ("full", "staged", "composed") or (profile is None and not preset),
                                     provider.get("includeModuleBindings", False))
                    if profile == "composed":
                        self.assertEqual(["--profile", "composed-v2"], provider["argv"][-2:])
                        self.assertTrue(provider["version"].endswith("/composed-v2"))
                    if profile == "staged":
                        self.assertEqual(["--profile", "staged"], provider["argv"][-2:])
                        self.assertIn("/staged-", provider["version"])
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
        schema = {"oneOf": [{"properties": {"kind": {"const": "clarify"}, "pattern": {"type": "string"},
                                             "a": {"$ref": "#/$defs/question"}, "b": {"$ref": "#/$defs/operation"}},
                             "not": {"maxItems": 2001}}],
                  "$defs": {"question": {"type": "string", "pattern": r"\S", "maxLength": 1000},
                            "operation": {"required": ["id", "capability"],
                                          "properties": {"id": {"type": "string"}, "capability": {"type": "string"}}}}}
        original = json.dumps(schema)
        guide = PROVIDER.dialogue_grammar(schema, [{"capability": "NEW_CAPABILITY"}])
        self.assertIn("pattern", guide["oneOf"][0]["properties"])
        self.assertNotIn("not", guide["oneOf"][0])
        fields = guide["oneOf"][0]["properties"]
        question = guide["$defs"][fields["a"]["$ref"].split("/")[-1]]
        operation = guide["$defs"][fields["b"]["$ref"].split("/")[-1]]
        self.assertEqual({"type": "string", "minLength": 1, "maxLength": 1000}, question)
        self.assertEqual({"enum": ["NEW_CAPABILITY"]}, operation["properties"]["capability"])
        self.assertEqual(original, json.dumps(schema))

    def test_version_specific_workflows_and_recursive_definitions_have_distinct_grammar_rules(self):
        from authoring_host.contracts import public_contracts
        from authoring_host.dialogue import output_schema, VERSION
        original = output_schema(public_contracts(SCRIPT.parents[2])["outputSchema"], VERSION)
        grammar = PROVIDER.dialogue_grammar(original, [])
        definitions = grammar["$defs"]

        def resolve(link):
            return definitions[link["$ref"].removeprefix("#/$defs/")]

        documents = grammar["oneOf"][0]["properties"]["normalizedIntent"]["oneOf"]
        workflows = {}
        for link in documents:
            doc = resolve(link)
            workflow = doc["properties"]["workflows"]["items"]
            workflows[doc["properties"]["intentVersion"]["const"]] = workflow
        self.assertEqual(len(workflows), len({w["$ref"] for w in workflows.values()}))
        self.assertIn("steps", resolve(workflows["2.0"])["required"])
        self.assertIn("body", resolve(workflows["3.1"])["required"])
        proposal = json.loads((SCRIPT.parents[2] / "schemas/ai-proposal.schema.json").read_text())
        kinds = proposal["properties"]["response"]["properties"]["normalizedIntent"]["x-flow-canonical-workflow-kinds"]
        self.assertIn("CUSTOM", kinds)
        self.assertNotIn("value", kinds)
        self.assertNotIn("SCHEDULE", kinds)
        for version in ("2.0", "3.0", "3.1"):
            self.assertEqual(kinds, resolve(workflows[version])["properties"]["kind"]["enum"])

    def test_full_operations_follow_the_installed_catalog_and_older_inventories_keep_generic_decoding(self):
        from authoring_host.contracts import public_contracts
        from authoring_host.dialogue import output_schema, VERSION
        schema = output_schema(public_contracts(SCRIPT.parents[2])["outputSchema"], VERSION)
        catalog = [{"capability": c, "requiredParams": ["object"], "optionalParams": ["system"],
                    "bindingOnlyParams": ["system"]} for c in ("INSPECT", "READ")]
        binding = {"uses": "widget.inspect", "capabilities": ["INSPECT"], "inputs": {"quiet": "boolean"},
                   "requiredInputs": ["quiet"], "additionalParams": False}

        def get_step(bindings):
            grammar = PROVIDER.dialogue_grammar(schema, catalog, bindings)
            defs = grammar["$defs"]
            version_two = next(d for d in defs.values() if
                               d.get("properties", {}).get("intentVersion") == {"const": "2.0"})
            flow = defs[version_two["properties"]["workflows"]["items"]["$ref"].split("/")[-1]]
            return defs[flow["properties"]["steps"]["items"]["$ref"].split("/")[-1]]

        unbound, bound = get_step([binding])["oneOf"]
        self.assertEqual(["INSPECT", "READ"], unbound["properties"]["capability"]["enum"])
        self.assertNotIn("uses", unbound["properties"])
        self.assertEqual(["object"], unbound["properties"]["params"]["required"])
        self.assertEqual(["INSPECT"], bound["properties"]["capability"]["enum"])
        self.assertEqual({"const": "widget.inspect"}, bound["properties"]["uses"])
        self.assertEqual(["object", "quiet", "system"], bound["properties"]["params"]["required"])
        for legacy in (None, [{"uses": "widget.inspect", "capabilities": ["INSPECT"]}]):
            self.assertIn("uses", get_step(legacy)["properties"])

    @unittest.skipUnless(os.environ.get("FLOW_TEST_GGUF"), "native grammar check requires a local GGUF vocabulary")
    def test_native_sampler_accepts_only_versioned_workflows_and_bounded_unicode_dialogue(self):
        import ctypes
        import math
        from llama_cpp import Llama, llama_cpp as native
        from authoring_host.contracts import public_contracts, canonical, loads
        from authoring_host.dialogue import output_schema, VERSION

        schema = loads(canonical(output_schema(public_contracts(SCRIPT.parents[2])["outputSchema"], VERSION)))
        catalog = [{"capability": cap, "requiredParams": req, "optionalParams": opt, "bindingOnlyParams": ["system"]}
                   for cap, req, opt in (("PACKAGE", [], ["artifact"]), ("APPROVE", [], ["message"]),
                                         ("BACKUP", ["subject"], ["destination"]), ("ROLLBACK", [], ["reason"]))]
        bindings = [{"uses": "standard.rollback", "capabilities": ["ROLLBACK"], "inputs": {"flow": "text"},
                     "requiredInputs": ["flow"], "additionalParams": False}]
        grammar = PROVIDER.native_dialogue_grammar(PROVIDER.dialogue_grammar(schema, catalog, bindings))
        model = Llama(model_path=os.environ["FLOW_TEST_GGUF"], vocab_only=True, n_ctx=128, verbose=False)
        self.addCleanup(model.close)

        def accepts(doc):
            sampler = native.llama_sampler_init_grammar(model._model.vocab, grammar._grammar.encode(), b"root")
            self.assertTrue(sampler)
            try:
                tokens = model.tokenize(PROVIDER.compact(doc).encode(), add_bos=False)
                for token in [*tokens, model.token_eos()]:
                    row = (native.llama_token_data * 1)(native.llama_token_data(token, 0, 0))
                    candidates = native.llama_token_data_array(row, 1, -1, False)
                    native.llama_sampler_apply(sampler, ctypes.byref(candidates))
                    if not math.isfinite(row[0].logit):
                        return False
                    native.llama_sampler_accept(sampler, token)
                return True
            finally:
                native.llama_sampler_free(sampler)

        for version, field, allowed in (("2.0", "steps", True), ("2.0", "body", False),
                                        ("3.1", "body", True), ("3.1", "steps", False)):
            doc = {"intentVersion": version, "kind": "FlowIntentDocument", "name": "job",
                   "workflows": [{"kind": "CUSTOM", "name": "main", field: []}]}
            self.assertEqual(allowed, accepts({"normalizedIntent": doc}), (version, field))
        for definition in schema["$defs"].values():
            version = definition["properties"]["intentVersion"]["const"]
            field = "steps" if version == "2.0" else "body"
            kinds = definition["$defs"]["workflow"]["properties"]["kind"]["enum"]
            first = {"kind": "CUSTOM", "name": "main", field: []}
            doc = {"intentVersion": version, "kind": "FlowIntentDocument", "name": "job", "workflows": [first]}
            for kind in [*kinds, "value", "SCHEDULE"]:
                second = {"kind": kind, "name": "next", field: []}
                self.assertEqual(kind in kinds, accepts({"normalizedIntent": {**doc, "workflows": [first, second]}}), (version, kind))
            doc["triggers"] = [{"id": "daily", "workflows": ["main"], "type": "SCHEDULE",
                                "schedule": {"kind": "CRON", "expression": "0 4 * * *"}}]
            self.assertTrue(accepts({"normalizedIntent": doc}), version)
        action = {"kind": "operation", "id": "pack", "capability": "PACKAGE", "params": {"artifact": "bundle"}}
        binding = {"kind": "value", "id": "label", "value": "archive"}
        attempt = {"kind": "attempt", "id": "try_build", "body": [action], "onFailure": [binding],
                   "disposition": "propagate"}
        backup = {"kind": "operation", "id": "save", "capability": "BACKUP"}
        rollback = {"kind": "operation", "id": "undo", "capability": "ROLLBACK", "uses": "standard.rollback"}
        approval = {"kind": "operation", "id": "gate", "capability": "APPROVE"}
        for statement, allowed in ((action, True), (binding, True), (attempt, True), (approval, True),
                                   ({**backup, "params": {"subject": "ref:source"}}, True),
                                   ({**backup, "params": {"subject": {"selected": ["a", "b"]}}}, True),
                                   (backup, False), ({**backup, "params": {"destination": "archive"}}, False),
                                   ({**backup, "uses": "standard.rollback", "params": {"subject": "data"}}, False),
                                   ({**rollback, "params": {"flow": "job", "system": "agent"}}, True),
                                   ({**rollback, "params": {"flow": "job"}}, False),
                                   ({**rollback, "params": {"system": "agent"}}, False)):
            doc = {"intentVersion": "3.1", "kind": "FlowIntentDocument", "name": "job",
                   "workflows": [{"kind": "CUSTOM", "name": "main", "body": [statement]}]}
            self.assertEqual(allowed, accepts({"normalizedIntent": doc}), statement)
        for size, allowed in ((1000, True), (1001, False)):
            text = "Ž" * size
            self.assertEqual(allowed, accepts({"kind": "cannot-plan", "reason": text}))
            self.assertEqual(allowed, accepts({"kind": "clarify", "questions": [{"question": text}]}))

    def test_scoped_default_uses_reviewed_bindings_and_full_control_when_present(self):
        linear = {"infrastructureScope": {"operations": [{"selectedBinding": "reader.read"}]}}
        controlled = {"infrastructureScope": {"operations": [
            {"selectedBinding": "reader.read", "regionPath": ["body"]}]}}
        self.assertEqual("source", PROVIDER.authored_profile("operations", linear))
        self.assertEqual("full", PROVIDER.authored_profile("operations", controlled))
        self.assertEqual("source", PROVIDER.authored_profile("bindings-v3", controlled))
        self.assertEqual("full", PROVIDER.authored_profile("full", linear))
        self.assertEqual("operations", PROVIDER.authored_profile("operations", {"sourceSequence": []}))
        self.assertEqual("source", PROVIDER.authored_profile("bindings", {"sourceSequence": []}))
        self.assertEqual("bindings-v3", PROVIDER.authored_profile("bindings-v3", {}))

    def test_full_proposal_envelope_preserves_intent_mode_and_unmeasured_confidence(self):
        result = {"normalizedIntent": {"name": "candidate", "workflows": []}}
        filled = PROVIDER.complete_full_proposal(result, {"mode": "EXPLAIN"})
        self.assertEqual(result["normalizedIntent"], filled["normalizedIntent"])
        self.assertEqual("EXPLAIN", filled["report"]["mode"])
        self.assertEqual({0}, set(filled["report"]["confidence"].values()))
        self.assertIs(filled, PROVIDER.complete_full_proposal(filled, {}))
        question = {"kind": "clarify", "questions": [{"question": "Which region?"}]}
        self.assertIs(question, PROVIDER.complete_full_proposal(question, {}))
        self.assertEqual({"normalizedIntent"}, set(result))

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
