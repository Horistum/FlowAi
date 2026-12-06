#!/usr/bin/env python3
"""Configure or run a data-only local model for the installed Horistum authoring host."""
import argparse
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
from typing import NamedTuple
from urllib.request import urlopen


class ExampleModel(NamedTuple):
    filename: str
    url: str
    size: int
    sha256: str


EXAMPLES = {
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
        with urlopen(example.url, timeout=60) as response, temporary.open("wb") as output:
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
        argv.extend(["--profile", profile])
        version_label += "/" + {"operations": "operations-v2", "bindings": "bindings-v2",
                                "bindings-v3": "bindings-v3"}[profile]
    config = {"formatVersion": 1,
              "provider": {"id": "local-gguf", "model": model_id, "version": version_label,
                           "evidenceKind": "live", "credentialEnv": [],
                           "argv": argv},
              "compiler": {"argv": [str(compiler)], "commit": commit, "contracts": str(root)},
              "budget": {"maxInputTokensPerCall": 150000, "maxOutputTokensPerCall": 2048,
                         "maxCalls": 3, "maxRepairs": 1, "maxTotalTokens": 456144,
                         "inputMicrousdPerMillionTokens": 0, "outputMicrousdPerMillionTokens": 0,
                         "maxCostMicrousd": 0, "timeoutSeconds": 900}}
    if profile in ("full", "bindings", "bindings-v3"):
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
                   row.get("optionalParams", [])] for row in catalog]
    registry = {"operations [name, meaning, required params, optional params]": operations}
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
        "A human approval is a future workflow operation. An on-demand workflow does not need a date. "
        "Ask only about a necessary authoring decision missing from the ticket and all prior answers. "
        "Use a cannot-plan reply if you cannot preserve the requested behavior. "
        "Keep the report concise: mode, classification {type,confidence}, confidence "
        "{overall,intentType,entities,dependencies,safety}. Unmeasured confidence is zero. "
        "Use optional report fields only for relevant findings.\nInstalled Intent shapes:\n" + compact(guide))
    # Original request context, scope, compiler feedback and every answer remain caller data.
    context = {"registry": registry, **inputs, "request": {k: v for k, v in request.items() if k != "userText"}}
    return [{"role": "system", "content": instructions},
            {"role": "user", "content": compact(context) + "\n\n" + request["userText"]}]


def dialogue_grammar(schema, catalog):
    """Use the installed public contract as a decoding guide for ordinary authoring sessions."""
    if not any(option.get("properties", {}).get("kind") == {"const": "clarify"} for option in schema.get("oneOf", [])):
        return None  # Other protocols keep their existing JSON object decoding.
    capabilities = sorted({entry["capability"] for entry in catalog if entry["capability"] != "SCHEDULE"})

    def supported(node):
        if not isinstance(node, dict):
            return node
        # Negations and unanchored patterns are unsupported. Large bounds expand into costly
        # repetition rules. The host and compiler still enforce the unmodified contract.
        result = dict(node)
        result.pop("not", None)
        if "pattern" in node and not (node["pattern"].startswith("^") and node["pattern"].endswith("$")):
            del result["pattern"]
        for key in ("maxItems", "maxLength"):
            if node.get(key, 0) > 64:
                del result[key]
        for key in ("properties", "$defs"):
            if key in node:
                result[key] = {name: supported(value) for name, value in node[key].items()}
        # Only Intent operation records require both an ID and a semantic capability.
        if capabilities and {"id", "capability"} <= set(node.get("required", ())):
            result["properties"]["capability"] = {"enum": capabilities}
        for key in ("oneOf", "anyOf", "allOf"):
            if key in node:
                result[key] = [supported(value) for value in node[key]]
        for key in ("items", "additionalProperties"):
            if key in node:
                result[key] = supported(node[key])
        return result
    return supported(schema)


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


def generate(model, profile):
    from llama_cpp import Llama, LlamaGrammar
    payload = json.load(sys.stdin)
    model_id = model_identity(model)
    if payload["schema"] != "command-reasoning/v2" or payload["model"] != model_id:
        raise ValueError("Provider protocol or GGUF digest changed.")
    dialogue = None
    if profile != "full":
        if profile in ("bindings", "bindings-v3") and any(k in payload["input"] for k in ("sourceOperation", "sourceSequence", "infrastructureScope")):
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
        schema = dialogue_grammar(payload["output_schema"], payload["input"]["capabilityCatalog"])
        decoding = ({"grammar": LlamaGrammar.from_json_schema(json.dumps(schema), verbose=False)}
                    if schema else {"response_format": {"type": "json_object"}})
        messages = model_messages(payload)
    llm = Llama(model_path=str(model), n_ctx=16384, n_threads=min(4, os.cpu_count() or 1),
                n_threads_batch=min(4, os.cpu_count() or 1), verbose=False)
    answer = llm.create_chat_completion(messages, **decoding,
                                        temperature=0, seed=42, max_tokens=2048)
    result = completion_result(answer["choices"][0], dialogue, payload["output_schema"])
    usage = answer["usage"]
    print(json.dumps({"schema": "command-reasoning/v2", "result": result,
                      "usage": {"input_tokens": usage["prompt_tokens"], "output_tokens": usage["completion_tokens"]},
                      "provider": {"id": "local-gguf", "model": model_id, "request_id": answer["id"]}}))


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
    setup.add_argument("--profile", choices=("full", "operations", "bindings", "bindings-v3"),
                       help="Defaults to operations for a downloaded example and full for an existing model file")
    inference.add_argument("--profile", choices=("full", "operations", "bindings", "bindings-v3"), default="full")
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
