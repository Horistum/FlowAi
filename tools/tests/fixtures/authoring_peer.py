# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Deterministic process peers for host control-flow tests; never live model evidence."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time


def compiler():
    if sys.argv[2:3] == ["goal-contract"]:
        if "--explain" in sys.argv:
            print('===== FLOW SOURCE GOAL COVERAGE =====\n[{"unconsumedClauses": [], "partial": false}]')
        else:
            print('===== FLOW SOURCE GOAL CONTRACT =====\n[]')
        return 0
    if sys.argv[2:] == ["catalog"]:
        print('===== FLOW STANDARD INTENT CATALOG =====\n[{"capability":"VERIFY"}]')
        return 0
    args = sys.argv[2:]
    data = Path(args[1]).read_bytes()
    proposal = json.loads(data)
    requirements = (json.loads(Path(args[args.index("--requirements") + 1]).read_bytes())
                    if "--requirements" in args else None)
    out = Path(args[args.index("--out") + 1])
    out.mkdir()
    response = proposal["response"]
    marker = response.get("normalizedIntent", {}).get("marker", "reject")
    code, semantic, fidelity, stage = 0, "accepted", "requirements-satisfied", "CANONICALIZATION"
    if marker in ("reject", "reject-again"):
        code, semantic, fidelity, stage = 4, "rejected", "not-evaluated", "INTENT_VALIDATION"
    elif marker == "violate":
        code, fidelity, stage = 4, "violated", "REQUEST_FIDELITY"
    elif marker == "false-success":
        fidelity = "unassessed"
    elif marker == "input-error":
        code, semantic, fidelity, stage = 2, "not-evaluated", "unassessed", "INPUT"
    elif requirements is not None and requirements.get("formatVersion") == 999:
        code, fidelity, stage = 2, "unassessed", "INPUT"
    elif requirements is not None and any(i["check"]["kind"] == "unsupported" for i in requirements["requirements"]):
        code, fidelity, stage = 4, "unsupported", "REQUEST_FIDELITY"
    elif requirements is not None and requirements["confirmation"] != "CONFIRMED" and not (
            requirements.get("origin") == "SOURCE_DECLARED" and requirements["confirmation"] == "SOURCE_DEFINED"
            and requirements["formatVersion"] in (6, 7, 9) and requirements.get("reviewerId") is None
            and requirements["request"] == proposal["request"]):
        code, fidelity, stage = 3, "review-required", "REQUEST_FIDELITY"
    elif any(q.get("severity") == "REQUIRED" for q in response.get("report", {}).get("openQuestions", [])):
        code = 3
    elif "--render" in args:
        code, stage = 3, "MATERIALIZATION"
    report = {"formatVersion": 2, "exitCode": code, "stage": stage, "semanticAcceptance": semantic,
              "requestFidelity": fidelity, "inputSource": {"sha256": hashlib.sha256(data).hexdigest()},
              "reviewItems": [], "diagnostics": [] if code != 4 else [
                  {"code": "TEST_COMPILER_REJECTION", "field": "$.response.normalizedIntent", "message": "Invalid test intent"}],
              "renderRequested": "--render" in args, "renderAuthorized": False,
              "targetDisposition": "review_only" if "--render" in args else "not-requested"}
    if marker == "input-error":
        report["diagnostics"] = [{"code": "TEST_INPUT_ERROR", "field": response["normalizedIntent"]["field"],
                                  "message": "Invalid input"}]
    # Protocol-only receipt for host tests. Real binding semantics are exercised by
    # verify_system_discovery.py using the installed product, never this mock.
    if semantic != 'rejected':
        report['graphDigest'] = 'a' * 64
        if sys.argv[1] == "compiler-with-graph":
            report['graphDigest'] = hashlib.sha256(json.dumps(response.get("normalizedIntent"), sort_keys=True).encode()).hexdigest()
        report['compilationSource'] = {'sha256': 'c' * 64}
        (out / 'canonical-execution-plan.json').write_text(json.dumps({'testOnly': True}))
        (out / 'workflow-execution-plan-set.json').write_text(json.dumps({'testOnly': True, 'workflows': []}))
    if requirements is None:
        report.update(formatVersion=1, requestFidelity='unassessed', renderRequested=False)
        (out / 'proposal-review.json').write_text(json.dumps(report))
        return code
    (out / "proposal-review.json").write_text(json.dumps(report))
    (out / "request-fidelity-review.json").write_text(json.dumps({
        'formatVersion': 1,
        'state': {'requirements-satisfied': 'REQUIREMENTS_SATISFIED', 'violated': 'VIOLATED',
                  'unsupported': 'UNSUPPORTED', 'review-required': 'REVIEW_REQUIRED'}.get(fidelity, 'NOT_EVALUATED'),
        'requirementsSource': {'sha256': hashlib.sha256(Path(args[args.index('--requirements')+1]).read_bytes()).hexdigest()},
        **({'state': 'NOT_EVALUATED'} if semantic == 'rejected' else {'graphDigest': report['graphDigest']}), 'requirements': [
            {'id': item['id'], 'state': 'SATISFIED' if code == 0 else 'NOT_EVALUATED'} for item in requirements['requirements']]}))
    return code


def from_input(node, supplied):
    """Test peer substitution using only the public provider input."""
    if isinstance(node, list):
        return [from_input(item, supplied) for item in node]
    if isinstance(node, dict):
        if set(node) == {"fromInput"}:
            value = supplied
            for key in node["fromInput"]:
                value = value[key]
            return value
        return {key: from_input(item, supplied) for key, item in node.items()}
    return node


def provider():
    request = json.load(sys.stdin)
    source, counter = Path(sys.argv[2]), Path(sys.argv[3])
    index = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(index + 1))
    cases = json.loads(source.read_text())
    value = cases[min(index, len(cases) - 1)]
    if value == "hang":
        time.sleep(20)
    if value == "large":
        print("x" * 2_000_001)
        return 0
    if value == "fail":
        print("provider private diagnostic", file=sys.stderr)
        return 9
    if value == "invalid":
        print("not-json")
        return 0
    if value == "leak":
        secret = os.environ["TEST_API_KEY"]
        print('{"escaped":"' + ''.join('\\u%04x' % ord(c) for c in secret) + '"}')
        return 0
    if value == "environment":
        assert "UNRELATED_API_KEY" not in os.environ
        assert os.listdir() == []
        assert os.environ["HOME"] == os.getcwd()
        value = {"marker": "accept"}
    usage = value.pop("usage", {"input_tokens": 10, "output_tokens": 20})
    identity = value.pop("provider", {"id": "test-provider", "model": request["model"], "request_id": str(index)})
    result = value.get("response", {"normalizedIntent": value, "report": {"openQuestions": []}})
    if "response" in value:
        result = from_input(result, request["input"])
    if set(result) == {"sourceSelections"}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/goal-authoring"))
        from operations_profile import SourceOperationDialogue
        result = SourceOperationDialogue(request).reply(result["sourceSelections"])
    elif set(result) == {"catalogSelections"}:
        # Only the constrained model reply is synthetic. Parse the actual public request and installed catalog.
        import types
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/goal-authoring"))
        from catalog_author import catalog_completion
        assert not request["input"].get("infrastructureScope")
        sys.modules["llama_cpp"] = types.SimpleNamespace(LlamaGrammar=types.SimpleNamespace(
            from_json_schema=lambda schema, **options: json.loads(schema)))
        def complete(**options):
            selected = result["catalogSelections"]
            fields = options["grammar"]["properties"]
            assert selected.keys() == fields.keys() and all(v in fields[k]["enum"] for k, v in selected.items())
            return {"id": "test", "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]}
        result, _, _ = catalog_completion(types.SimpleNamespace(create_chat_completion=complete), request, 2048)
    elif set(result) == {"semanticBindingDraft"}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/goal-authoring"))
        from binding_profile import BindingDialogue
        result = BindingDialogue(request).reply(result["semanticBindingDraft"])
    elif set(result) == {"bindingDraft"}:
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "examples/goal-authoring"))
        from operations_profile import OperationDialogue
        result = OperationDialogue(request, bindings=True).reply(result["bindingDraft"])
    if "observationTemplate" in value:
        # Generic deterministic test agent: fill a response from delivered JSON facts.
        # No domain names, target adapters, requirements or filesystem reads are involved.
        ledger = request["input"]["investigation"]
        observations = ledger["observations"]
        if not observations:
            result = {"kind": "investigate", "readSources": [ledger["sources"][0]["id"]], "findings": [], "unknowns": []}
        else:
            observation = observations[0]
            facts = json.loads(observation["text"])
            def fill(node):
                if isinstance(node, dict):
                    if set(node) == {"fromObservation"}:
                        return facts[node["fromObservation"]]
                    return {k: fill(v) for k, v in node.items()}
                return [fill(v) for v in node] if isinstance(node, list) else node
            result = {"kind": "propose", "response": fill(value["observationTemplate"]), "unknowns": [],
                      "findings": [{"id": "configuration", "statement": "Selected source supplies the proposal parameters.",
                                    "evidenceRefs": [observation["id"]]}]}
    print(json.dumps({"schema": "command-reasoning/v2", "result": result, "usage": usage, "provider": identity}))
    return 0


if __name__ == "__main__":
    raise SystemExit(compiler() if sys.argv[1] in ("compiler", "compiler-with-graph") else provider())
