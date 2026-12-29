#!/usr/bin/env python3
# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Configure or run a data-only local model for the installed Horistum authoring host."""
import argparse
from email.utils import parsedate_to_datetime
import hashlib
from http.client import HTTPException
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.request import urlopen


class ExampleModel(NamedTuple):
    filename: str
    url: str
    size: int
    sha256: str


EXAMPLES = {
    "qwen3.5-9b": ExampleModel("Qwen3.5-9B-Q4_K_M.gguf",
        "https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/resolve/3885219b6810b007914f3a7950a8d1b469d598a5/Qwen3.5-9B-Q4_K_M.gguf",
        5_680_522_464, "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8"),
    "qwen3.5-2b": ExampleModel("Qwen3.5-2B-Q4_K_M.gguf",
        "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/f6d5376be1edb4d416d56da11e5397a961aca8ae/Qwen3.5-2B-Q4_K_M.gguf",
        1_280_835_840, "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"),
    "qwen3.5-4b": ExampleModel("Qwen3.5-4B-Q4_K_M.gguf",
        "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
        2_740_937_888, "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"),
}
DEFAULT_EXAMPLE = "qwen3.5-4b"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def model_identity(path):
    split = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", path.name)
    if split is None:
        return "sha256:" + sha256(path)
    stem, index, total = split.groups()
    if index != "00001" or int(total) < 1:
        raise ValueError("Select the first file of the split GGUF model.")
    digest = hashlib.sha256()
    for number in range(1, int(total) + 1):
        shard = path.with_name(f"{stem}-{number:05d}-of-{total}.gguf")
        digest.update(bytes.fromhex(sha256(shard)))
    return "sha256-shards:" + digest.hexdigest()


def _open_weights(url):
    """Retry a rate-limited handshake once, before reading any response body."""
    try:
        return urlopen(url, timeout=60)
    except HTTPError as error:
        error.close()
        if error.code not in (429, 503):
            raise
        delay = (error.headers or {}).get("Retry-After", "15").strip()
        if delay.isascii() and delay.isdecimal():
            if len(delay) > 3:
                raise
            seconds = int(delay)
        else:
            try:
                when = parsedate_to_datetime(delay)
                if when.tzinfo is None:
                    raise ValueError("Missing timezone")
                seconds = when.timestamp() - time.time()
            except (TypeError, ValueError, OverflowError, OSError):
                raise error from None
        if seconds > 60:
            raise
        time.sleep(max(1, seconds))
    return urlopen(url, timeout=60)


def download_example(example):
    cache = Path(os.environ.get("XDG_CACHE_HOME", ""))
    directory = (cache if cache.is_absolute() else Path.home() / ".cache") / "horistum/models"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    model = directory / example.filename
    if model.is_file() and model.stat().st_size == example.size and sha256(model) == example.sha256:
        return model

    print(f"Downloading {example.filename} ({example.size / 1e9:.2f} GB) to {directory} ...", file=sys.stderr, flush=True)
    # Publish verified bytes atomically so interrupted or concurrent first runs
    # never expose a partial model to a saved provider configuration.
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        temporary = Path(staging) / example.filename
        digest = hashlib.sha256()
        with _open_weights(example.url) as response, temporary.open("wb") as output:
            size = 0
            for block in iter(lambda: response.read(1024 * 1024), b""):
                size += len(block)
                if size > example.size:
                    raise ValueError("The example model download exceeds its published size.")
                digest.update(block)
                output.write(block)
        if size != example.size or digest.hexdigest() != example.sha256:
            raise ValueError("The example model download did not match its published size and SHA-256. Retry the download.")
        os.replace(temporary, model)
    return model


def configure(args):
    source = Path(__file__).resolve()
    root = source.parents[2]
    compiler = root / "flow-cli/build/install/flow-core/bin/flow-core"
    if not compiler.is_file():
        raise ValueError("Build the product with ./gradlew :flow-cli:installDist first.")
    backend = version("llama-cpp-python")
    commit = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    if args.download_example:
        example = EXAMPLES[args.download_example]
        model = download_example(example)
        model_id = "sha256:" + example.sha256
    else:
        model = args.model.expanduser().resolve()
        if not model.is_file():
            raise ValueError(f"GGUF model file not found at {str(model)!r}. Supply an existing .gguf file "
                             "or use configure --download-example to download the sample model.")
        model_id = model_identity(model)
    argv = [sys.executable, str(source), "generate", str(model)]
    version_label = "llama-cpp-python/" + backend
    profile = args.profile or ("operations" if args.download_example else "full")
    if profile != "full":
        argv.extend(["--profile", "composed-v2" if profile == "composed" else profile])
        version_label += "/" + {"operations": "operations-v2", "bindings": "bindings-v2",
                                "bindings-v3": "bindings-v3", "staged": "staged-v6.3", "composed": "composed-v2"}[profile]
    config = {"formatVersion": 1,
              "provider": {"id": "local-gguf", "model": model_id, "version": version_label,
                           "evidenceKind": "live", "credentialEnv": [],
                           "argv": argv},
              "compiler": {"argv": [str(compiler)], "commit": commit, "contracts": str(root)},
              "budget": {"maxInputTokensPerCall": 150000, "maxOutputTokensPerCall": 4096 if profile == "composed" else 2048,
                         "maxCalls": 3, "maxRepairs": 1, "maxTotalTokens": 462288 if profile == "composed" else 456144,
                         "inputMicrousdPerMillionTokens": 0, "outputMicrousdPerMillionTokens": 0,
                         "maxCostMicrousd": 0, "timeoutSeconds": 1500 if profile == "composed" else 900}}
    if profile in ("full", "bindings", "bindings-v3", "staged", "composed"):
        config["provider"]["includeModuleBindings"] = True
    payload = json.dumps(config, indent=2) + "\n"
    args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=args.out.parent, mode="w", encoding="utf-8") as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
        os.link(out.name, args.out)
    print("Configuration saved to", args.out)
    print("Model:", model.name, "| Profile:", profile)
    print("Start a chat with", shlex.join(["flow-author", "chat", "--config", str(args.out.absolute())]))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def intent_guide(schema):
    """Summarize the installed versions and admissible records. The decoder receives the full schema."""
    forms = next((branch.get("properties", {}).get("normalizedIntent") for branch in schema.get("oneOf", [])
                  if "normalizedIntent" in branch.get("properties", {})), None)
    if not forms:
        return None
    versions, records = {}, {}
    for choice in forms["oneOf"]:
        definition = schema["$defs"][choice["$ref"].removeprefix("#/$defs/")]
        version = definition["properties"]["intentVersion"]["const"]
        definitions = definition["$defs"]
        workflow = definitions["workflow"]
        body = definitions.get("statement", {}).get("oneOf") or [definitions["step"]]
        versions[version] = {"workflow": workflow["required"],
                             "statements": [item["properties"].get("kind", {}).get("const", "step") for item in body]}
        for item in body:
            name = item["properties"].get("kind", {}).get("const", "step")
            fields = {key: detail.get("enum") or detail.get("const") or detail.get("type") or "value"
                      for key, detail in item["properties"].items()}
            records[name] = {"required": item["required"], "fields": fields}
    return {"intentVersions": versions, "statementForms": records}


def model_messages(payload):
    inputs = dict(payload["input"])
    request = inputs.pop("request")
    guide = intent_guide(payload["output_schema"])
    if guide is None:
        # Older and non-dialogue protocols can supply an independent schema of any shape.
        return [{"role": "system", "content": payload["instructions"] +
                 "\nReturn a single JSON object. Response schema:\n" + compact(payload["output_schema"])},
                {"role": "user", "content": compact({**inputs, "request": request})}]
    catalog = inputs.pop("capabilityCatalog")
    bindings = inputs.pop("moduleBindings", None)
    operations = [[row["capability"], row.get("description", ""), row.get("requiredParams", []),
                   row.get("optionalParams", []), row.get("loweringStrategy", "")] for row in catalog]
    registry = {"operations [name, meaning, required params, optional params, lowering strategy]": operations}
    if bindings is not None:
        # This is the installed Action inventory, including actual input/output types and system configuration.
        # Older compilers with incomplete binding metadata retain the original module contracts as well.
        registry["actions"] = [{k: row[k] for k in ("uses", "capabilities", "requiredSystemConfig", "inputs", "outputs",
                                                    "requiredInputs", "sensitiveInputs", "additionalParams", "continuity") if k in row}
                               for row in bindings]
        if bindings and all("outputs" in row for row in bindings):
            inputs.pop("capabilityContracts", None)
    if "capabilityContracts" in inputs:
        registry["moduleContracts"] = inputs.pop("capabilityContracts")
    instructions = payload["instructions"] + (
        "\nProduce a compact proposal. normalizedIntent has intentVersion, kind=FlowIntentDocument, name, workflows. "
        "A workflow has a name, a kind (CUSTOM for mixed work), and steps or body according to its version. "
        "Use exact resource names in params; name the produced values and use ref:NAME for consumers. "
        "requires identifies prerequisite step IDs. Place failure-only work inside its own region. "
        'For example, {"kind":"operation","id":"pack","capability":"PACKAGE","params":{"artifact":"bundle"},'
        '"produces":["package_out"]} performs an action in a 3.1 body. '
        "A kind=value statement assigns local data. An object nested in its value is literal data, "
        "even if it contains action names. Describe requested work with operation statements. "
        "Use value/merge for actual data bindings and joined results. "
        "Plan unbound semantic operations directly from the catalog; supply uses only for an installed action. "
        "Planning is independent of target export and operational credentials. The catalog's approval-gate "
        "is a blocking human decision: make it a separate operation and give the protected operation its ID "
        "in requires. Refusal stops that path. Do not ask for the human's decision during authoring. "
        "For example, a packaging step can produce [\"package_out\"]. A gate after packaging requires "
        "[\"pack\"]. A later release requires both [\"pack\",\"gate\"] and can use artifact=ref:package_out. "
        "These are examples of two different relationships: prerequisites and actual produced values. "
        "Use only operations and values called for by the ticket. Use failure.stopOnError=true for stopping "
        "after failure, and attempt.onFailure with disposition=propagate for failure-only work. "
        "An on-demand workflow does not need a date. "
        "Ask only about a necessary authoring decision missing from the ticket and all prior answers. "
        "Use a cannot-plan reply if you cannot preserve the requested behavior. "
        "Return {\"normalizedIntent\":{...}} for a complete draft. The local provider adds the mandatory "
        "report envelope with unmeasured confidence. Ask one concise question per missing decision. Give a concise, specific reason for actual "
        "representability limits.\nInstalled Intent shapes:\n" + compact(guide))
    # Original request context, scope, compiler feedback and every answer remain caller data.
    context = {"registry": registry, **inputs, "request": {k: v for k, v in request.items() if k != "userText"}}
    return [{"role": "system", "content": instructions},
            {"role": "user", "content": compact(context) + "\n\n" + request["userText"]}]


def flat_grammar_references(schema):
    """Give each referenced definition one unique GBNF-safe name, including recursive versions."""
    names = {}
    definitions = {}

    def rewrite(node):
        if isinstance(node, list):
            return [rewrite(item) for item in node]
        if not isinstance(node, dict):
            return node
        rewritten = {k: rewrite(v) for k, v in node.items() if k not in ("$defs", "$ref")}
        if "$ref" in node:
            reference = node["$ref"]
            if not reference.startswith("#/"):
                raise ValueError("Expected a local JSON schema reference for constrained generation.")
            if reference not in names:
                name = names[reference] = f"flow-definition-{len(names)}"
                target = schema
                for segment in reference[2:].split("/"):
                    target = target[segment.replace("~1", "/").replace("~0", "~")]
                definitions[name] = rewrite(target)
            rewritten["$ref"] = "#/$defs/" + names[reference]
        return rewritten

    result = rewrite(schema)
    if definitions:
        result["$defs"] = definitions
    return result


def operation_forms(operation, catalog, bindings):
    """Constrain the full Intent operation with the same capability/action inventory as the compiler."""
    value = operation["properties"]["params"]["additionalProperties"]
    actions = {}
    for binding in bindings:
        for capability in binding["capabilities"]:
            actions.setdefault(capability, []).append(binding)
    # Combine capabilities only when all their parameter and binding requirements agree.
    groups = {}
    for row in catalog:
        cap = row["capability"]
        if cap == "SCHEDULE":
            continue
        required = set(row["requiredParams"])
        public = (required | set(row["optionalParams"])) - set(row.get("bindingOnlyParams", []))
        if ":" not in cap and required <= public:
            signature = (None, tuple(sorted(required)), tuple(sorted(public)), cap == "CUSTOM")
            groups.setdefault(signature, []).append(cap)
        for binding in actions.get(cap, []):
            if ":" in cap:
                from operations_profile import matches_binding
                if not matches_binding(row, binding):
                    continue
            required_bound = required | set(binding["requiredInputs"]) | {"system"}
            fields = required_bound | public | set(binding["inputs"])
            signature = (binding["uses"], tuple(sorted(required_bound)), tuple(sorted(fields)), binding["additionalParams"])
            groups.setdefault(signature, []).append(cap)
    choices = []
    for (uses, required, fields, additional), capabilities in groups.items():
        properties = dict(operation["properties"])
        properties["capability"] = {"enum": sorted(capabilities)}
        properties["params"] = {"type": "object", "properties": {field: value for field in fields},
                                "required": list(required), "additionalProperties": value if additional else False}
        required_fields = list(operation["required"])
        if uses:
            properties["uses"] = {"const": uses}
            properties["params"]["properties"]["system"] = {"type": "string", "minLength": 1}
            required_fields.append("uses")
        else:
            del properties["uses"]
        if required:
            required_fields.append("params")
        choices.append({**operation, "properties": properties, "required": required_fields})
    return {"oneOf": choices}


def dialogue_grammar(schema, catalog, bindings=None):
    """Use the installed public contract as a decoding guide for ordinary authoring sessions."""
    if not any(option.get("properties", {}).get("kind") == {"const": "clarify"} for option in schema.get("oneOf", [])):
        return None  # Other protocols keep their existing JSON object decoding.
    capabilities = sorted({entry["capability"] for entry in catalog if entry["capability"] != "SCHEDULE"})
    typed_inventory = (bindings is not None and all({"requiredParams", "optionalParams"} <= row.keys() for row in catalog)
                       and all({"uses", "capabilities", "inputs", "requiredInputs", "additionalParams"} <= row.keys()
                               for row in bindings))
    if not typed_inventory and any(":" in name for name in capabilities):
        raise ValueError("Module operations require the typed action inventory.")

    def supported(node):
        if not isinstance(node, dict):
            return node
        # Negations and unanchored patterns are unsupported. Large bounds expand into costly
        # repetition rules. The host and compiler still enforce the unmodified contract.
        result = dict(node)
        result.pop("not", None)
        if "pattern" in node and not (node["pattern"].startswith("^") and node["pattern"].endswith("$")):
            del result["pattern"]
            if node["pattern"] == r"\S":
                result["minLength"] = max(1, result.get("minLength", 0))
        if node.get("maxItems", 0) > 64:
            del result["maxItems"]
        for key in ("properties", "$defs"):
            if key in node:
                result[key] = {name: supported(value) for name, value in node[key].items()}
        # Only Intent operation records require both an ID and a semantic capability.
        if capabilities and {"id", "capability"} <= set(node.get("required", ())):
            result["properties"]["capability"] = {"enum": capabilities}
            if typed_inventory and {"uses", "params"} <= result["properties"].keys():
                return operation_forms(result, catalog, bindings)
        for key in ("oneOf", "anyOf", "allOf"):
            if key in node:
                result[key] = [supported(value) for value in node[key]]
        for key in ("items", "additionalProperties"):
            if key in node:
                result[key] = supported(node[key])
        return result
    guide = supported(schema)
    for form in guide["oneOf"]:
        if "normalizedIntent" in form.get("properties", {}) and "report" in form.get("required", ()):
            form["required"] = [name for name in form["required"] if name != "report"]
    return flat_grammar_references(guide)


def native_dialogue_grammar(schema):
    """Keep the exact dialogue length limits within llama.cpp's grammar parser depth."""
    from llama_cpp import LlamaGrammar
    from llama_cpp.llama_grammar import json_schema_to_gbnf

    # The Python converter represents a bounded string by nesting one optional per character.
    # Match its emitted primitive rule by content and use llama.cpp's native counted repetition.
    # Comparing the complete emitted rule leaves every other schema constraint unchanged.
    replacements = {}
    for form in schema["oneOf"]:
        fields = form.get("properties", {})
        text = fields.get("reason") or fields.get("questions", {}).get("items", {}).get("properties", {}).get("question")
        if not text or text.get("type") != "string" or text.get("maxLength", 0) <= 64:
            continue
        primitive = json_schema_to_gbnf(json.dumps(text))
        original = next(line.removeprefix("root ::= ") for line in primitive.splitlines() if line.startswith("root ::= "))
        bounds = f"{{{text.get('minLength', 0)},{text['maxLength']}}}"
        replacements[original] = r'"\"" char' + bounds + r' "\"" space'
    lines = []
    # The converter enforces a single object-key order. With the host's canonical
    # alphabetical order, choosing 'id' first silently eliminates operation and
    # attempt alternatives. Select the statement kind before committing to fields.
    field_order = ["intentVersion", "kind", "id", "capability", "name", "workflows", "when", "then", "otherwise",
                   "body", "onFailure", "disposition", "uses", "params", "produces", "requires"]
    for line in json_schema_to_gbnf(json.dumps(schema), prop_order=field_order).splitlines():
        name, separator, rule = line.partition(" ::= ")
        lines.append(name + separator + replacements.get(rule, rule))
    return LlamaGrammar.from_string("\n".join(lines), verbose=False)


def complete_full_proposal(result, request):
    """Attach the protocol report when the model supplied just the complete intent."""
    if not isinstance(result, dict) or set(result) != {"normalizedIntent"}:
        return result
    return {**result, "report": {"mode": request.get("mode", "DRAFT"),
                                 "classification": {"type": "workflow", "confidence": 0},
                                 "confidence": {field: 0 for field in
                                                ("overall", "intentType", "entities", "dependencies", "safety")},
                                 "explanation": ["The model authored the intent. The local provider supplied the report. "
                                                 "Confidence is unmeasured."]}}


def completion_result(choice, dialogue, output_schema=None):
    if choice["finish_reason"] == "length":
        reason = "The local model reached its output token limit before completing the plan."
        alternatives = (output_schema or {}).get("oneOf", [])
        if dialogue is not None or any(option.get("properties", {}).get("kind") == {"const": "cannot-plan"}
                                       for option in alternatives):
            return {"kind": "cannot-plan", "reason": reason}
        raise ValueError(reason)
    value = json.loads(choice["message"]["content"])
    return dialogue.reply(value) if dialogue is not None else value


def authored_profile(profile, inputs):
    if profile == "full":
        return profile
    if any("uses" in op for op in inputs.get("sourceSequence", ())):
        return "source"
    scope = inputs.get("infrastructureScope")
    if scope:
        if scope.get("controlLayout"):
            return "source"
        if profile in ("operations", "staged", "composed", "composed-v2") and any(step.get("regionPath") for step in scope.get("operations", [scope])):
            return "full"
        return "source"
    if profile in ("staged", "composed", "composed-v2") and ("sourceOperation" in inputs or "sourceSequence" in inputs):
        from operations_profile import bound_choices
        operations = inputs["sourceSequence"] if "sourceSequence" in inputs else [inputs["sourceOperation"]]
        catalog = {row["capability"]: row for row in inputs["capabilityCatalog"]}
        choices = list(bound_choices(catalog, inputs["moduleBindings"]))
        if operations and all(any(choice.selector["capability"] == operation["capability"] and
                                  set(choice.required) <= operation["parameters"].keys() <= choice.fields.keys()
                                  for choice in choices) for operation in operations):
            return "source"
    if profile in ("bindings", "bindings-v3") and ("sourceOperation" in inputs or "sourceSequence" in inputs):
        return "source"
    return profile


def staged_completion(llm, payload, output_tokens=2048, *, stop_only=()):
    from llama_cpp import LlamaGrammar
    from staged_profile import (ClauseSelection, InvalidClauseDecision, MAX_STATEMENTS,
                                OperationFields, SlotArguments, StagedDialogue, terminal)

    outline = StagedDialogue(payload)
    clauses = ClauseSelection(outline)
    dialogue = clauses if len(clauses.clauses) > 1 else outline
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    if len(clauses.clauses) > min(MAX_STATEMENTS, output_tokens):
        return {"kind": "cannot-plan", "reason": "The number of source sentences exceeds the local "
                "workflow or output budget."}, usage, "staged-input-limit"
    while True:
        remaining = output_tokens - usage["completion_tokens"]
        grammar = LlamaGrammar.from_json_schema(json.dumps(dialogue.schema()), verbose=False)
        answer = llm.create_chat_completion(dialogue.messages(), grammar=grammar,
                                            temperature=0, seed=42, max_tokens=remaining)
        for key in usage:
            usage[key] += answer["usage"][key]
        choice = answer["choices"][0]
        if choice["finish_reason"] == "length":
            return completion_result(choice, dialogue), usage, answer["id"]
        try:
            value = json.loads(choice["message"]["content"])
            if isinstance(dialogue, SlotArguments):
                result = dialogue.accept(value)
                if result is not None:
                    result = complete_full_proposal(result, payload["input"]["request"])
                    if "report" in result:
                        result["report"]["explanation"] = [
                            "The model selected the operation outline and grounded its parameters. The local provider "
                            "constructed the Intent from those decisions. Confidence is unmeasured."]
                    return result, usage, answer["id"]
            else:
                if result := terminal(value, (*outline.arguments.texts, *clauses.clauses.values())):
                    return result, usage, answer["id"]
                if dialogue is clauses:
                    # The source review identified these as intrinsic failure disposition only.
                    if stop_only and isinstance(value, dict) and value.keys() == clauses.clauses.keys():
                        value = {key: ({"actions": [], "onFailure": [], "controls": []} if key in stop_only else row)
                                 for key, row in value.items()}
                    try:
                        dialogue = clauses.next(value)
                    except InvalidClauseDecision as error:
                        dialogue = clauses.repair(value, error)
                else:
                    dialogue = outline.details(value) if dialogue is outline else dialogue.next(value)
                if isinstance(dialogue, dict) and dialogue.get("kind") == "clarify":
                    return dialogue, usage, answer["id"]
                if isinstance(dialogue, OperationFields):
                    dialogue = SlotArguments(dialogue)
        except ValueError as error:
            return {"kind": "cannot-plan", "reason": str(error)}, usage, answer["id"]
        if usage["completion_tokens"] >= output_tokens:
            return {"kind": "cannot-plan", "reason": "The local model exhausted its output token budget "
                    "before binding the operation arguments."}, usage, answer["id"]


def structured_workflow_completion(llm, payload, output_tokens=2048):
    """Choose the first decoder from the requested control flow and share one bounded allowance."""
    from staged_profile import ClauseSelection, MAX_STATEMENTS, StagedDialogue
    from llama_cpp import LlamaGrammar
    from workflow_draft import WorkflowDraft
    from workflow_source_review import confirm_optional_text, review_failure_scope

    outline = StagedDialogue(payload)
    clauses = ClauseSelection(outline)
    if not 1 < len(clauses.clauses) <= min(MAX_STATEMENTS, output_tokens):
        return staged_completion(llm, payload, output_tokens)
    draft = WorkflowDraft(outline)
    scope_grammar = LlamaGrammar.from_json_schema(json.dumps(draft.scope_schema()), verbose=False)
    allowance = output_tokens // 2
    if allowance < 64:
        return staged_completion(llm, payload, output_tokens)
    scope = llm.create_chat_completion(draft.scope_messages(), grammar=scope_grammar, temperature=0,
                                       seed=42, max_tokens=min(128, allowance))
    usage = {key: scope["usage"][key] for key in ("prompt_tokens", "completion_tokens")}
    scope_choice = scope["choices"][0]
    stop_only = set()
    try:
        if scope_choice["finish_reason"] != "stop":
            raise ValueError("Incomplete workflow scope.")
        flags = json.loads(scope_choice["message"]["content"])
        if isinstance(flags, dict) and flags.get("failureHandler") is True:
            flags["failureHandler"], stop_only = review_failure_scope(llm, clauses, usage, allowance)
        draft.select_scope(flags)
    except ValueError:
        allowance = 0
    tried_sequence = bool(allowance) and not draft.controls
    if tried_sequence:
        reserved = (output_tokens - usage["completion_tokens"]) // 2
        previous, earlier, previous_id = staged_completion(llm, payload, reserved, stop_only=stop_only)
        for key in usage:
            usage[key] += earlier[key]
        if previous.get("kind") == "clarify" or draft.accepts_sequence(previous):
            return confirm_optional_text(llm, draft, clauses, previous, usage, previous_id, output_tokens, clause_bound=True)
        allowance = output_tokens
    issue = "The model did not complete a valid workflow within the output budget."
    messages = draft.messages()
    grammar = LlamaGrammar.from_string(draft.grammar(), verbose=False)
    for attempt in range(2):
        remaining = allowance - usage["completion_tokens"]
        if remaining < 32:
            break
        answer = llm.create_chat_completion(messages, grammar=grammar, temperature=0, seed=42, max_tokens=min(remaining, 512))
        for key in usage:
            usage[key] += answer["usage"][key]
        choice = answer["choices"][0]
        if choice["finish_reason"] != "stop":
            break
        sketch = choice["message"]["content"]
        try:
            result = complete_full_proposal(draft.read(sketch), payload["input"]["request"])
            if "report" in result:
                result["report"]["explanation"] = ["The model authored the workflow structure and operands. "
                    "The provider validated catalog arguments and result visibility. Confidence is unmeasured."]
            if draft.repeats_on_both_paths(result):
                issue = "The same work appears on the normal and failure paths and needs distinct source occurrences."
                break
            return confirm_optional_text(llm, draft, clauses, result, usage, answer["id"], output_tokens)
        except ValueError as error:
            issue = str(error)
            if attempt == 0:
                messages = [*messages, {"role": "assistant", "content": sketch}, {"role": "user", "content":
                    "Correct the whole draft against the original request. The reader reported: " + str(error)}]
    if tried_sequence:
        return {"kind": "cannot-plan", "reason": issue}, usage, previous_id
    result, later, request_id = staged_completion(llm, payload, output_tokens - usage["completion_tokens"], stop_only=stop_only)
    for key in usage:
        usage[key] += later[key]
    return confirm_optional_text(llm, draft, clauses, result, usage, request_id, output_tokens, clause_bound=True)


def generate(model, profile):
    from llama_cpp import Llama, LlamaGrammar
    payload = json.load(sys.stdin)
    model_id = model_identity(model)
    if payload["schema"] != "command-reasoning/v2" or payload["model"] != model_id:
        raise ValueError("Provider protocol or GGUF digest changed.")
    profile = authored_profile(profile, payload["input"])
    counters = None
    llm = Llama(model_path=str(model), n_ctx=8192 if profile in ("composed", "composed-v2") else 16384, n_threads=min(4, os.cpu_count() or 1),
                n_threads_batch=min(4, os.cpu_count() or 1), verbose=False)
    if profile == "composed-v2":
        from catalog_author import catalog_completion
        channel = os.environ.get("FLOW_AUTHORING_COUNTER_FD")
        if channel is None:
            result, usage, request_id = catalog_completion(llm, payload, 4096)
        else:
            from catalog_diagnostics import observe_catalog
            with observe_catalog() as counters:
                result, usage, request_id = catalog_completion(llm, payload, 4096, observe=counters)
    elif profile == "composed":
        from composed_profile import composed_completion
        result, usage, request_id = composed_completion(llm, payload)
    elif profile == "staged":
        result, usage, request_id = structured_workflow_completion(llm, payload)
    else:
        dialogue = None
        schema = None
        if profile != "full":
            if profile == "source":
                from operations_profile import SourceOperationDialogue
                dialogue = SourceOperationDialogue(payload)
            elif profile == "bindings-v3":
                from binding_profile import BindingDialogue
                dialogue = BindingDialogue(payload)
            else:
                from operations_profile import OperationDialogue
                dialogue = OperationDialogue(payload, bindings=profile == "bindings")
            decoding = {"grammar": LlamaGrammar.from_json_schema(json.dumps(dialogue.schema()), verbose=False)}
            messages = dialogue.messages()
        else:
            schema = dialogue_grammar(payload["output_schema"], payload["input"]["capabilityCatalog"],
                                      payload["input"].get("moduleBindings"))
            decoding = ({"grammar": native_dialogue_grammar(schema)}
                        if schema else {"response_format": {"type": "json_object"}})
            messages = model_messages(payload)
        answer = llm.create_chat_completion(messages, **decoding,
                                            temperature=0, seed=42, max_tokens=2048)
        result = completion_result(answer["choices"][0], dialogue, payload["output_schema"])
        if schema:
            result = complete_full_proposal(result, payload["input"]["request"])
        usage, request_id = answer["usage"], answer["id"]
    response = json.dumps({"schema": "command-reasoning/v2", "result": result,
                           "usage": {"input_tokens": usage["prompt_tokens"], "output_tokens": usage["completion_tokens"]},
                           "provider": {"id": "local-gguf", "model": model_id, "request_id": request_id}})
    if counters is not None:
        counters.publish(int(channel), payload["effect_id"], (response + "\n").encode("ascii"))
    print(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("configure")
    model_choice = setup.add_mutually_exclusive_group(required=True)
    model_choice.add_argument("model", nargs="?", type=Path, help="Existing GGUF model file (first shard for split models)")
    model_choice.add_argument("--download-example", nargs="?", choices=tuple(EXAMPLES), const=DEFAULT_EXAMPLE,
                              help=f"Download and verify local GGUF weights (default: {DEFAULT_EXAMPLE}, {EXAMPLES[DEFAULT_EXAMPLE].size / 1e9:.2f} GB)")
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    default_config = (config_home if config_home.is_absolute() else Path.home() / ".config") / "horistum/authoring.json"
    setup.add_argument("--out", type=Path, default=default_config)
    inference = commands.add_parser("generate")
    inference.add_argument("model", type=Path)
    setup.add_argument("--profile", choices=("full", "operations", "bindings", "bindings-v3", "staged", "composed"),
                       help="Defaults to operations for a downloaded example and full for an existing model file")
    inference.add_argument("--profile", choices=("full", "operations", "bindings", "bindings-v3", "staged", "composed", "composed-v2"), default="full")
    args = parser.parse_args()
    try:
        if args.command == "configure":
            configure(args)
        else:
            generate(args.model, args.profile)
    except FileExistsError:
        parser.exit(2, "The configuration path already exists. Select a new path.\n")
    except (ImportError, OSError, HTTPException, ValueError, KeyError, subprocess.CalledProcessError) as error:
        if args.command == "configure":
            parser.exit(2, f"Configuration failed: {error}\n")
        parser.exit(2, "Local model inference failed. Check the model, context length and runtime.\n")


if __name__ == "__main__":
    main()
