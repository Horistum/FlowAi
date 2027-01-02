# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Durable, bounded proposal/repair sessions. No workflow execution or automatic retry."""
from __future__ import annotations

import fcntl
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import uuid

from .contracts import (HostError, INSTRUCTIONS, PROMPT_VERSION, SELECTED_OPERATION_VERSIONS, canonical, checkpoint, contains_credential, digest,
                        integer, keys, loads, nonblank, preserve_requirements, priced_usage, public_contracts, read,
                        require, requirements, reservation, save, validate_config, validate_goal_context, verify_inventory)
from .transport import (capability_catalog, compiler_environment, compiler_fingerprint, contract_options,
                        credentials, invoke, module_bindings, source_goal_coverage, target_ids, verify_source_target)
from . import dialogue, infrastructure, investigation, observations, placement, scope_regions


def _now():
    return datetime.now(timezone.utc).isoformat()


def start(config, request_data, requirements_data, directory, *, target=None, render=False, expected_settings=None, interactive=False, from_scope=None, scope_steps=None):
    request = loads(request_data)
    keys(request, ("userText",), ("context", "mode"))
    require(isinstance(request["userText"], str) and bool(request["userText"].strip()), "Empty original request")
    if scope_steps is not None:
        require(interactive and from_scope is None and requirements_data is None and not render,
                "A scope file can only start a scoped planning session")
    if from_scope is not None:
        require(config and interactive and not (config.get("investigation") or requirements_data or render),
                "Scope continuation requires an infrastructure draft and a planning provider")
    if config is None:
        require(interactive and requirements_data is None, "This goal requires a provider configuration")
        return _start_scope_only(request, request_data, directory, target, render, scope_steps)
    config = validate_config(loads(canonical(config)))
    original_requirements = requirements(requirements_data, request) if requirements_data is not None else None
    context = request.get("context", {})
    require(isinstance(context, dict), "Request context must be an object")
    requested_target = context.get("target")
    if requested_target is not None:
        nonblank(requested_target)
    if interactive:
        validate_goal_context(request, config["compiler"]["contracts"])
        require(not target or not requested_target or target == requested_target, "Conflicting target selections")
    if target is not None:
        nonblank(target)
    environment = credentials(config)
    investigation_config = config.get("investigation")
    require(investigation_config is None or original_requirements is not None, "Investigation sessions require independent requirements")
    if investigation_config is not None and investigation_config["formatVersion"] == 3:
        require(original_requirements["formatVersion"] in SELECTED_OPERATION_VERSIONS and
                original_requirements["confirmation"] == "CONFIRMED",
                "Reviewed discovery requires confirmed independent constraints version 5 or 8")
    if investigation_config is not None and investigation_config["formatVersion"] in (2, 3):
        from .inventory_provenance import validate_context
        validate_context(investigation_config, request)
    if investigation_config is not None:
        investigation.verify_sources(investigation_config, environment)
    require(scope_steps is None or investigation_config is None, "Use a scope file only with a planning provider")
    contracts = public_contracts(config["compiler"]["contracts"])
    compiler_digest = compiler_fingerprint(config)
    contracts["capabilityCatalog"] = capability_catalog(config)
    source_target = None
    scope = None
    if investigation_config is None and (interactive or requirements_data is None):
        source, unconsumed, infrastructure_goal = source_goal_coverage(
            config["compiler"]["argv"], request, config["budget"]["timeoutSeconds"], contracts=config["compiler"]["contracts"])
        if (context.get("operationScope") is not None or scope_steps is not None) and interactive and requirements_data is None:
            require(infrastructure_goal, "The supplied scope conflicts with the original goal or requires independent review")
        if infrastructure_goal and interactive and requirements_data is None:
            require(not render, "Infrastructure scope requires independent review before target export")
            contracts["scopeTargets"] = target_ids(config)
            scope = infrastructure.capture(infrastructure_goal, target, requested_target, contracts["scopeTargets"], scope_steps,
                                           request["userText"] if context.get("operationScope") else None)
            contracts["infrastructureGoal"] = scope
        if unconsumed and not scope:
            contracts["unconsumedSourceClauses"] = unconsumed
        if source is not None:
            source_target = source.get("target")
            if source_target is not None:
                nonblank(source_target)
                contracts["sourceTarget"] = source_target
            selected = target or requested_target
            require(not source_target or not selected or source_target == selected,
                    "The selected target conflicts with the deliverable in the original goal")
            if requirements_data is None:
                requirements_data = canonical(source["requirements"])
                original_requirements = requirements(requirements_data, request)
            if "operations" in source:
                contracts["sourceSequence"] = source["operations"]
            elif "operation" in source:
                contracts["sourceOperation"] = source["operation"]
            else:
                require(infrastructure_goal and source["requirements"]["formatVersion"] == 9,
                        "Missing source operation inventory")
    require(not render or target or requested_target or source_target, "Rendering requires an explicitly selected target")
    if original_requirements is None and not scope:
        require(target is None and not render and not requested_target,
                "Target selection requires independently reviewed requirements")
    named = [op for op in contracts.get("sourceSequence", ()) if "uses" in op]
    if scope or named or config["provider"].get("includeModuleBindings"):
        contracts["moduleBindings"] = module_bindings(config)
        if named:
            require(len(named) == len(contracts["sourceSequence"]), "Mixed action inventories are not supported")
            infrastructure.validate_named_sequence(named, contracts)
        if scope:
            infrastructure.validate_declarations(scope, contracts)
            infrastructure.retain_named_fields(scope, contracts["moduleBindings"], request["userText"])
    if investigation_config is not None and investigation_config["formatVersion"] == 2:
        from . import discovery_bindings
        discovery_bindings.validate_context(investigation_config["bindingRequirements"], loads(requirements_data), contracts["capabilityCatalog"])
    history = []
    restored = []
    if from_scope is not None:
        require(scope and not render, "A reviewed infrastructure scope is required for continuation")
        history, restored = _restore_scope(from_scope, request_data, scope, contracts)
    require(compiler_fingerprint(config) == compiler_digest, "Compiler distribution changed")
    root = Path(directory).absolute()
    # All retained inputs are checked before creating the evidence directory or spending quota.
    snapshots = {"config.json": canonical(config), "request.json": request_data,
                 "contracts.json": canonical(contracts),
                 "instructions.txt": INSTRUCTIONS.encode()}
    use_dialogue = interactive and investigation_config is None
    if use_dialogue:
        snapshots["instructions.txt"] = dialogue.INSTRUCTIONS.encode() + b"\n\n" + snapshots["instructions.txt"]
    if requirements_data is not None:
        snapshots["requirements-0.json"] = requirements_data
    if investigation_config is not None:
        snapshots["instructions.txt"] += ("\n\n" + investigation.instructions(investigation_config)).encode()
        if investigation_config["formatVersion"] in (2, 3):
            from .discovery import check_output
            check_output(investigation_config, root)
    settings = {"configSha256": digest(snapshots["config.json"]), "contractsSha256": digest(snapshots["contracts.json"]),
                "instructionsSha256": digest(snapshots["instructions.txt"]), "compilerDigest": compiler_digest,
                "promptVersion": PROMPT_VERSION}
    require(expected_settings is None or settings == expected_settings, "Evaluation inputs changed before dispatch")
    for number, packet in enumerate(history, 1):
        snapshots[f"scope-answer-{number}.json"] = canonical(packet)
    for data in snapshots.values():
        require(not contains_credential(data, environment),
                "A credential appears in retained inputs")
    root.mkdir(mode=0o700, parents=False, exist_ok=False)
    descriptor = os.open(root.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    state = {"formatVersion": 1, "runId": uuid.uuid4().hex, "status": "ready", "files": {},
             "settings": settings,
             "startedAt": _now(), "hostVersion": "bounded-authoring-host/1",
             "promptVersion": PROMPT_VERSION, "compilerCommit": config["compiler"]["commit"],
             "compilerAttribution": "caller-declared-commit-with-local-binary-digest",
             "compilerDigest": compiler_digest, "evidenceKind": config["provider"]["evidenceKind"],
             "provider": {k: config["provider"][k] for k in ("id", "model", "version")},
             "providerAttribution": "operator-configured-and-adapter-reported-not-attested",
             "target": target, "render": render, "requirementsFile": "requirements-0.json" if requirements_data is not None else None,
             "attempts": [], "repairCount": 0, "clarificationCount": 0, "answers": [],
             "reservedTokens": 0, "reservedCostMicrousd": 0, "reportedUsage": [], "pending": []}
    if render and source_target and not (target or requested_target):
        state.update(target=source_target, targetFromSource=True)
    if scope:
        state["hostVersion"] = "bounded-authoring-host/6"
        state["answers"] = restored
        state["target"] = None  # The selected orchestrator belongs to the design, not an export authorization.
    if use_dialogue:
        state["dialogueProtocol"] = dialogue.VERSION
    for name, data in snapshots.items():
        save(root, name, data, state["files"])
    if investigation_config is not None:
        host_version = "bounded-authoring-host/3" if investigation_config["formatVersion"] == 2 else "bounded-authoring-host/2"
        if any("inventory" in r for r in investigation_config.get("roots", [])):
            host_version = "bounded-authoring-host/4"
        if investigation_config["formatVersion"] == 3:
            host_version = "bounded-authoring-host/5"
        state.update(hostVersion=host_version,
                     investigationSteps=0, investigationProtocol=investigation.protocol(investigation_config))
        investigation.persist(root, state, investigation.initial(investigation_config, environment), "investigation-initial.json")
    checkpoint(root, state)
    return _locked_advance(root, state, config, environment, "initial")


def _installed_compiler():
    return {"compiler": {"argv": [str(Path(__file__).resolve().parents[1] / "flow-core")]},
            "budget": {"timeoutSeconds": 120}}


def _start_scope_only(request, request_data, directory, target, render, scope_steps=None):
    compiler = _installed_compiler()
    missing = "This goal requires a provider configuration. Use --config or configure flow-author chat."
    require(Path(compiler["compiler"]["argv"][0]).is_file(), missing)
    context = request.get("context", {})
    require(isinstance(context, dict), "Request context must be an object")
    require(request.get("mode", "DRAFT") == "DRAFT" and set(context) <= {"target", "operationScope"}, missing)
    if context.get("target") is not None:
        nonblank(context["target"])
    before = compiler_fingerprint(compiler)
    _, _, source = source_goal_coverage(compiler["compiler"]["argv"], request, 120)
    require(source is not None, "The supplied scope conflicts with the goal or requires independent review" if "operationScope" in context else missing)
    require(not render, "Infrastructure scope requires independent review before target export")
    targets = target_ids(compiler)
    contracts = {"infrastructureGoal": infrastructure.capture(source, target, context.get("target"), targets, scope_steps,
                                                                request["userText"] if context.get("operationScope") else None),
                 "moduleBindings": module_bindings(compiler), "scopeTargets": targets, "capabilityCatalog": capability_catalog(compiler)}
    infrastructure.validate_declarations(contracts["infrastructureGoal"], contracts)
    infrastructure.retain_named_fields(contracts["infrastructureGoal"], contracts["moduleBindings"], request["userText"])
    require(compiler_fingerprint(compiler) == before, "Compiler distribution changed")
    root = Path(directory).absolute()
    root.mkdir(mode=0o700, exist_ok=False)
    state = {"formatVersion": 1, "hostVersion": "bounded-authoring-host/6", "runId": uuid.uuid4().hex,
             "provider": None, "evidenceKind": "installed-binding-inventory", "compilerDigest": before,
             "status": "ready", "requirementsFile": None, "attempts": [], "answers": [], "files": {}, "pending": []}
    save(root, "request.json", request_data, state["files"])
    save(root, "contracts.json", canonical(contracts), state["files"])
    checkpoint(root, state)
    return _locked_advance(root, state, None, {}, "initial")


def _scope_packets(state):
    names = [name for name in state["files"] if name.startswith("scope-answer-")]
    return sorted(names, key=lambda name: int(name.removeprefix("scope-answer-").removesuffix(".json")))


def _scope_review(root, state, extra=(), *, refresh_operands=False):
    contracts = loads(read(root / "contracts.json"))
    source = contracts["infrastructureGoal"]
    if "scopeTargets" not in contracts:
        # Early host/6 captures stored the reviewed choice but no target list.
        # Replay only the recorded identity. Never offer an inferred inventory.
        reviewed = state.get("infrastructureReview", {}).get("scope", {})
        target = reviewed.get("orchestrationTarget") or source.get("orchestrationTarget")
        if target is not None:
            nonblank(target)
        contracts["scopeTargets"] = [target] if target else []
        if "capabilityCatalog" not in contracts:
            capabilities = {cap for row in contracts["moduleBindings"] for cap in row["capabilities"]}
            contracts["capabilityCatalog"] = [{"capability": cap} for cap in sorted(capabilities)]
        if any(item["id"].endswith("scope-target") for item in extra):
            raise HostError("This capture has no target inventory. Start a new scope with the original request.")
    if (refresh_operands or state.get("scopeOperandReview")) and "operandEvidence" not in source:
        request = loads(read(root / "request.json"))
        if request.get("context", {}).get("operationScope"):
            source["operandEvidence"] = infrastructure.source_operands(request["userText"])
    if "operandEvidence" in source and "operandRows" not in source:
        # Reconstruct the order from the original text, including for previously captured sessions.
        request = loads(read(root / "request.json"))
        infrastructure.retain_named_fields(source, contracts["moduleBindings"], request["userText"])
    decisions = []
    for name in _scope_packets(state):
        decisions.extend(loads(read(root / name))["answers"])
    recorded = infrastructure.replay_answers(decisions, contracts)
    return infrastructure.assess(contracts["infrastructureGoal"], contracts, [*recorded, *extra])


def _selected_bindings_match(scope, previous, current):
    operations = scope.get("operations", [scope])
    selected = {operation["selectedBinding"] for operation in operations}

    def index(rows):
        result = {}
        for row in rows:
            name = row["uses"]
            if name in selected:
                if name in result:
                    return None
                result[name] = row
        return result if result.keys() == selected else None

    captured, installed = index(previous), index(current)
    if captured is None or installed is None:
        return False
    for name, row in captured.items():
        fresh = installed[name]
        # Only portable, historical captures may omit newer inventory fields.
        # Compare JSON types too, since Python would equate false with 0.
        if not (row.get("operations") or fresh.get("operations") or
                "resourceEffects" in row or "resourceEffects" in fresh):
            fresh = {key: fresh[key] for key in row if key in fresh}
        if canonical(row) != canonical(fresh):
            return False
    return True


def _restore_scope(root, request_data, source, contracts):
    state = loads(read(root / "state.json"))
    verify_inventory(root, state)
    require(state.get("hostVersion") == "bounded-authoring-host/6" and state.get("status") == infrastructure.READY
            and state.get("provider") is None, "Select a completed infrastructure scope without a provider")
    require(read(root / "request.json") == request_data, "The original request changed during continuation")
    previous = _scope_review(root, state)
    require(previous == state["infrastructureReview"], "The stored scope needs new operand decisions. Start flow-author plan with its original --request and a new --out directory.")
    # Carry the explicitly selected target from the old CLI invocation across a new installation.
    captured = loads(read(root / "contracts.json"))
    old = captured["infrastructureGoal"]
    if source["orchestrationTarget"] is None:
        source["orchestrationTarget"] = old["orchestrationTarget"]
    if "declarations" in old:
        source["declarations"] = old["declarations"]
    legacy_operands = "operandEvidence" in source and "operandEvidence" not in old
    unchanged_source = {k: v for k, v in source.items()
                        if not (legacy_operands and k in ("operandEvidence", "fieldEvidence"))
                        and not (k == "operandRows" and k not in old)}
    require(unchanged_source == old, "The original source interpretation or selected target has changed")
    require(_selected_bindings_match(previous["scope"], captured["moduleBindings"], contracts["moduleBindings"]),
            "The selected action changed since clarification")
    history = [loads(read(root / n)) for n in _scope_packets(state)]
    restored = []
    for packet in history:
        require(packet["runId"] == state["runId"], "Scope decisions belong to a different run")
        pending = infrastructure.assess(source, contracts, infrastructure.replay_answers(restored, contracts))["questions"]
        require(pending and pending[0]["id"] == packet["answers"][0]["id"], "The binding inventory changed the outstanding decision")
        restored.extend(dialogue.answered_questions(pending, packet["answers"]))
    current = infrastructure.assess(source, contracts, infrastructure.replay_answers(restored, contracts))
    if legacy_operands and not state.get("scopeOperandReview"):
        # Let an older complete capture collect newly required operand evidence in the new session.
        checked = dict(current["scope"])
        checked.pop("operandEvidence", None)
        checked.pop("fieldEvidence", None)
        require(checked == previous["scope"] and (current["status"] == infrastructure.READY or
                [q["id"] for q in current["questions"]] == ["scope-named-inputs"]),
                "The installed scope or binding inventory has changed")
    else:
        require(current == previous, "The installed scope or binding inventory has changed")
    return history, restored


def _apply_scope(root, state, config, environment, review):
    state.update(infrastructureReview=review, pending=review["questions"])
    if review["status"] == infrastructure.READY and config is not None:
        state["status"] = "ready"
        checkpoint(root, state)
        return _advance(root, state, config, environment, "initial")
    return _finish(root, state, review["status"])


def _answer_scope(root, state, answers_data, requirements_data):
    require(requirements_data is None, "A scope clarification cannot replace reviewed requirements")
    prior = _scope_review(root, state)
    recorded = state["infrastructureReview"]
    require(prior["scope"] == recorded["scope"] and prior["status"] == recorded["status"] == "awaiting-user"
            and state["pending"] == recorded["questions"] and
            [q["id"] for q in prior["questions"]] == [q["id"] for q in recorded["questions"]], "Infrastructure decision changed")
    packet = loads(answers_data)
    keys(packet, ("runId", "reviewerId", "answers"))
    nonblank(packet["reviewerId"])
    require(packet["runId"] == state["runId"] and isinstance(packet["answers"], list)
            and len(packet["answers"]) == 1, "Answer the pending decision for this run")
    answer = packet["answers"][0]
    keys(answer, ("id", "answer"))
    require(answer["id"] == prior["questions"][0]["id"], "Answer the pending infrastructure decision")
    nonblank(answer["answer"])
    # Existing run directories retain immutable contracts. Replay old decisions against the
    # original prose before a clarified session can spend a provider call.
    review = _scope_review(root, state, [answer], refresh_operands=True)
    config = validate_config(loads(read(root / "config.json"))) if "config.json" in state["files"] else None
    compiler = config or _installed_compiler()
    require(compiler_fingerprint(compiler) == state["compilerDigest"],
            "Compiler distribution changed. Start flow-author plan with the original --request and a new --out directory.")
    captured = loads(read(root / "contracts.json"))
    if review["status"] == infrastructure.READY:
        matches = _selected_bindings_match(review["scope"], captured["moduleBindings"], module_bindings(compiler))
        target = review["scope"]["orchestrationTarget"]
        if not matches or (target is not None and target not in target_ids(compiler)):
            review = {**review, "status": "scope-inventory-changed",
                      "reason": "The selected action or target changed during clarification. Start a new session with the current inventory."}
    environment = credentials(config) if config is not None else {}
    require(not contains_credential(answers_data, environment), "A credential appears in the scope answer")
    name = f"scope-answer-{len(state['answers']) + 1}.json"
    save(root, name, answers_data, state["files"])
    if "operandEvidence" not in captured["infrastructureGoal"] and "operandEvidence" in review["scope"]:
        state["scopeOperandReview"] = True
    state["answers"].extend(dialogue.answered_questions(prior["questions"], [answer]))
    return _apply_scope(root, state, config, environment, review)


def _captured_questions(root, state, reviewed_requirements):
    last = state["attempts"][-1]
    if last["status"] == "investigation-awaiting-user":
        return investigation.pending(investigation.load(root, state))
    if last["status"] == "clarification-requested":
        require(state.get("dialogueProtocol") in (dialogue.LEGACY_VERSION, dialogue.VERSION), "Invalid captured dialogue protocol")
        raw = loads(read(root / last["directory"] / "provider-response.json"))
        questions = dialogue.read_questions(raw["result"], state["dialogueProtocol"], state["answers"])
        if last.get("filteredRequestEcho"):
            questions = dialogue.without_request_echo(questions, loads(read(root / "request.json"))["userText"])
    else:
        require(_needs_answers(last["review"], reviewed_requirements), "Captured compiler review does not request a user decision")
        previous = loads(read(root / last["directory"] / "proposal.json"))
        questions = _pending(previous, reviewed_requirements)
    return dialogue.scope_questions(questions, len(state["attempts"])) if state.get("dialogueProtocol") else questions


def _retain_before_dispatch(root, name, data, files):
    """An interrupted preparation may leave these bytes before the ledger checkpoint."""
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        require(path.is_file() and not path.is_symlink() and path.read_bytes() == data,
                "Conflicting retained input for this dispatch")
    else:
        # Publish only complete inputs. The session lock covers preparation and dispatch.
        with tempfile.TemporaryDirectory(dir=path.parent) as work:
            staged = Path(work)
            save(staged, "input", data, {})
            os.link(staged / "input", path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    files[name] = digest(data)


def revise(directory, reviewer, feedback, requirements_data=None, *, graph_digest=None):
    """Request another candidate for the original goal using only the reviewer's public note."""
    root = Path(directory).absolute()
    with (root / "lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = loads(read(root / "state.json"))
        verify_inventory(root, state)
        require(state.get("formatVersion") == 1 and state.get("hostVersion") in ("bounded-authoring-host/1", "bounded-authoring-host/6")
                and state.get("dialogueProtocol") in (dialogue.LEGACY_VERSION, dialogue.VERSION)
                and state["status"] in ("accepted", "plan-ready-for-review", "fidelity-violation",
                                        "scope-mismatch", "target-blocked", "revision-unchanged", "ready-to-revise"),
                "Revision requires a completed goal draft. Use answer for an outstanding decision.")
        last = state["attempts"][-1]
        review = last["review"]
        name = last["directory"] + "/proposal.json"
        require(last["status"] == "reviewed" and review["semanticAcceptance"] == "accepted"
                and review.get("graphDigest") and name in state["files"]
                and state["files"][name] == review["inputSource"]["sha256"],
                "Revision requires a retained compiler-admitted proposal")
        require(graph_digest is None or graph_digest == review["graphDigest"],
                "The saved graph differs from the graph selected for revision")
        nonblank(reviewer)
        require(isinstance(feedback, str) and feedback.strip() and len(feedback) <= 4000,
                "Provide a correction of 1 to 4000 characters for the planning provider")
        config = validate_config(loads(read(root / "config.json")))
        environment = credentials(config)
        require(compiler_fingerprint(config) == state["compilerDigest"], "Compiler distribution changed")
        _check_module_snapshot(config, loads(read(root / "contracts.json")))
        limit = _dispatch_limit(state, config, "repair")
        require(limit is None, f"No revision call is available ({limit})")
        packet = canonical(dict(runId=state["runId"], reviewerId=reviewer, feedback=feedback,
                                graphDigest=review["graphDigest"], proposalSha256=state["files"][name]))
        for data in (packet, requirements_data):
            require(data is None or not contains_credential(data, environment), "A credential appears in retained inputs")
        if state["status"] == "ready-to-revise":
            require(packet == read(root / state["reviewerRevisions"][-1]),
                    "Continue the pending revision with the same feedback and reviewer")
            require(requirements_data is None or (state["requirementsFile"] and
                    requirements_data == read(root / state["requirementsFile"])), "Use the retained revision requirements")
            return _advance(root, state, config, environment, "repair")
        number = len(state.get("reviewerRevisions", [])) + 1
        if requirements_data is not None:
            if state["requirementsFile"]:
                require(requirements_data == read(root / state["requirementsFile"]),
                        "Use the requirements retained by this session")
            else:
                require(not state.get("infrastructureReview"),
                        "The saved infrastructure decisions require independent role evidence")
                request = loads(read(root / "request.json"))
                criteria = requirements(requirements_data, request)
                require(canonical(criteria["request"]) == canonical(request) and criteria["origin"] == "REVIEWER_AUTHORED"
                        and criteria["confirmation"] == "CONFIRMED", "Supply confirmed independent requirements for this exact request")
                nonblank(criteria.get("reviewerId"))
                name = f"revision-requirements-{digest(requirements_data)}.json"
                _retain_before_dispatch(root, name, requirements_data, state["files"])
                state["requirementsFile"] = name
        record = f"revision-{number}-{digest(packet)}.json"
        _retain_before_dispatch(root, record, packet, state["files"])
        state.setdefault("reviewerRevisions", []).append(record)
        state["answers"].append({"id": f"revision-{number}", "question": "What should change in this draft to satisfy the original goal?",
                                 "answer": feedback})
        state["status"] = "ready-to-revise"
        checkpoint(root, state)
        return _advance(root, state, config, environment, "repair")


def resume(directory, answers_data, requirements_data=None):
    root = Path(directory).absolute()
    with (root / "lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = loads(read(root / "state.json"))
        require(state.get("formatVersion") == 1 and state.get("hostVersion") in
                ("bounded-authoring-host/1", "bounded-authoring-host/2", "bounded-authoring-host/3", "bounded-authoring-host/4", "bounded-authoring-host/5", "bounded-authoring-host/6"),
                "Unsupported captured host version")
        verify_inventory(root, state)
        require(state["status"] == "awaiting-user", "Only an explicit clarification can resume; interrupted calls never replay")
        if state["hostVersion"] == "bounded-authoring-host/6" and not state["attempts"]:
            return _answer_scope(root, state, answers_data, requirements_data)
        last = state["attempts"][-1]
        prior_requirements = loads(read(root / state["requirementsFile"])) if state["requirementsFile"] else None
        investigation_pending = last.get("status") == "investigation-awaiting-user"
        direct_question = last["status"] == "clarification-requested"
        pending = _captured_questions(root, state, prior_requirements)
        require(state["pending"] == pending, "Pending decisions changed")
        answers = loads(answers_data)
        keys(answers, ("runId", "reviewerId", "answers"))
        require(answers["runId"] == state["runId"], "Answers belong to another run")
        nonblank(answers["reviewerId"])
        require(isinstance(answers["answers"], list), "Invalid clarification answers")
        answered = set()
        for answer in answers["answers"]:
            keys(answer, ("id", "answer"))
            nonblank(answer["id"])
            require(isinstance(answer["answer"], str) and bool(answer["answer"].strip()), "Empty clarification answer")
            require(answer["id"] not in answered, "Duplicate clarification answer")
            answered.add(answer["id"])
        require(answered == {p["id"] for p in state["pending"]}, "Answer every pending decision exactly once")
        require((direct_question and requirements_data is None) or
                (prior_requirements is None) == (requirements_data is None),
                "Resume with the same requirements mode as the original session")
        if requirements_data is not None:
            reviewed = requirements(requirements_data, loads(read(root / "request.json")))
            require(reviewed["confirmation"] == "CONFIRMED" and reviewed.get("reviewerId") == answers["reviewerId"],
                    "Resumption requires caller-confirmed requirements and matching reviewer attribution")
            require(not any(i["check"].get("kind") == "clarification" for i in reviewed["requirements"]),
                    "Requirements still contain unanswered decisions")
            preserve_requirements(prior_requirements, reviewed)
        config = validate_config(loads(read(root / "config.json")))
        _check_module_snapshot(config, loads(read(root / "contracts.json")))
        if config.get("investigation", {}).get("formatVersion") == 3:
            require(reviewed["formatVersion"] in SELECTED_OPERATION_VERSIONS, "Reviewed discovery requires explicit requirements version 5 or 8")
        environment = credentials(config)
        if config.get("investigation", {}).get("formatVersion") in (2, 3):
            from . import discovery_bindings
            from .inventory_provenance import validate_context
            validate_context(config["investigation"], loads(read(root / "request.json")))
            if config["investigation"]["formatVersion"] == 2:
                discovery_bindings.validate_context(config["investigation"]["bindingRequirements"], reviewed,
                    loads(read(root / "contracts.json"))["capabilityCatalog"])
        if "investigation" in config:
            require(state["investigationSteps"] == sum(a["status"] == "investigated" for a in state["attempts"]),
                    "Investigation step ledger is inconsistent")
            try:
                investigation.verify_sources(config["investigation"], environment, investigation.load(root, state))
            except investigation.SourceChanged as error:
                return _source_changed(root, state, error)
        for data in (answers_data, requirements_data):
            require(data is None or not contains_credential(data, environment), "A credential appears in retained inputs")
        number = state["clarificationCount"] + 1
        answered_ledger = (investigation.answer(investigation.load(root, state), answers["answers"],
                           f"answers-{number}.json", config["investigation"]["maxRecords"])
                           if investigation_pending else None)
        save(root, f"answers-{number}.json", answers_data, state["files"])
        if requirements_data is not None:
            name = f"requirements-{number}.json"
            save(root, name, requirements_data, state["files"])
            state["requirementsFile"] = name
        if answered_ledger is not None:
            investigation.persist(root, state, answered_ledger, f"investigation-answers-{number}.json")
        state.update(clarificationCount=number, pending=[], status="ready-to-continue")
        # Reviewer identity is evidence for the operator, never candidate prompt content.
        # Mixed compiler and independent review can contain private criteria.
        if state.get("dialogueProtocol") and (direct_question or prior_requirements is None):
            state["answers"].extend(dialogue.answered_questions(pending, answers["answers"]))
        else:
            state["answers"].extend(answers["answers"])
        checkpoint(root, state)
        return _advance(root, state, config, environment, "clarification")


def review_discovery(directory, review_data):
    """Compile one separately reviewed candidate, without another provider call.

    This caller channel is trusted like resume(); reviewer IDs are attribution, not
    authentication. The provider cannot submit this decision through its protocol.
    """
    from . import discovery_review
    root = Path(directory).absolute()
    with (root / "lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = loads(read(root / "state.json"))
        require(state.get("formatVersion") == 1 and state.get("hostVersion") == "bounded-authoring-host/5" and
                state.get("status") == "awaiting-discovery-review", "No discovery candidate awaits review")
        verify_inventory(root, state)
        attempt = state["attempts"][-1]
        name = attempt["discoveryReviewPacket"]
        packet = loads(read(root / name))
        decision = loads(review_data)
        require(state["files"][name] == attempt["discoveryReviewPacketSha256"], "Review packet digest changed")
        discovery_review.validate_decision(decision, packet, state["files"][name])
        config = validate_config(loads(read(root / "config.json")))
        require(config["investigation"]["formatVersion"] == 3 and packet["runId"] == state["runId"] and
                packet["settings"] == state["settings"] and packet["target"] == state["target"] and
                packet["render"] == state["render"], "Discovery review context changed")
        environment = credentials(config)
        require(not contains_credential(review_data, environment), "A credential appears in discovery review")
        ledger = investigation.load(root, state)
        original = loads(read(root / state["requirementsFile"]))
        require(original["request"] == loads(read(root / "request.json")), "Discovery request changed")
        action = dict(interpretation=packet["interpretation"], response=packet["response"])
        derived, assessment, expected = discovery_review.prepare(action, ledger, original,
            loads(read(root / "contracts.json"))["capabilityCatalog"], state["runId"])
        expected.update(target=state["target"], render=state["render"], settings=state["settings"])
        require(canonical(expected) == canonical(packet) and derived is not None, "Discovery review evidence changed")
        if decision["decision"] == "accept":
            require(original["confirmation"] == "CONFIRMED", "Confirm independent constraints before starting discovery")
        try:
            investigation.verify_sources(config["investigation"], environment, ledger)
        except investigation.SourceChanged as error:
            return _source_changed(root, state, error)
        require(compiler_fingerprint(config) == state["compilerDigest"], "Compiler distribution changed")
        name = attempt["directory"] + "/discovery-review-decision.json"
        save(root, name, review_data, state["files"])
        attempt["discoveryReviewDecision"] = name
        if decision["decision"] == "reject":
            attempt["status"] = "discovery-review-rejected"
            return _finish(root, state, "discovery-review-rejected")
        assessment.update(policyAttribution="model-proposed-caller-reviewed-not-authenticated",
                          reviewDecisionSha256=state["files"][name], reviewPacketSha256=attempt["discoveryReviewPacketSha256"],
                          originalRequirementsFileSha256=state["files"][state["requirementsFile"]])
        for field, suffix, document in (("discoveryBindingAssessment", "discovery-binding-assessment.json", assessment),
                                        ("compilerRequirementsFile", "discovery-requirements.json", derived)):
            name = attempt["directory"] + "/" + suffix
            save(root, name, canonical(document), state["files"])
            attempt[field] = name
        attempt["originalRequirementsFile"] = state["requirementsFile"]
        proposal = dict(formatVersion=1, providerId=config["provider"]["id"], request=original["request"], response=packet["response"])
        attempt["proposalResponseSha256"] = digest(canonical(packet["response"]))
        attempt["status"] = state["status"] = "compiling-reviewed-discovery"
        checkpoint(root, state)  # Interrupted compilation cannot replay the approval.
        try:
            investigation.verify_sources(config["investigation"], environment, ledger)
            review = _compile_observed(root, state, config, environment, attempt, proposal, assessment)
            attempt["status"] = "reviewed"
            outcome = _reviewed_status(review, state)
            # A replacement plan needs a new review. Never carry this decision into repair.
            return _finish(root, state, outcome or "discovery-candidate-rejected")
        except investigation.SourceChanged as error:
            attempt["status"] = "source-changed"
            return _source_changed(root, state, error)
        except (HostError, OSError, ValueError, KeyError, TypeError) as error:
            attempt.update(status="unusable-result", failurePhase="compiler",
                           diagnostic=str(error) if isinstance(error, HostError) else "Unusable compiler evidence")
            return _finish(root, state, "provider-or-compiler-error")


def _locked_advance(root, state, config, environment, kind):
    with (root / "lock").open("a+b") as lock:
        os.chmod(root / "lock", 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if state["hostVersion"] == "bounded-authoring-host/6":
            return _apply_scope(root, state, config, environment, _scope_review(root, state))
        return _advance(root, state, config, environment, kind)


def _finish(root, state, status):
    state["status"] = status
    state["updatedAt"] = _now()
    checkpoint(root, state)
    return state


def _source_changed(root, state, error):
    if hasattr(error, "ledger"):
        investigation.persist(root, state, error.ledger, f"investigation-invalidated-{len(state['files'])}.json")
    return _finish(root, state, "source-changed")


def _provider_result(raw, config):
    value = loads(raw)
    keys(value, ("schema", "result", "usage", "provider"))
    require(value["schema"] == "command-reasoning/v2", "Unsupported provider protocol")
    keys(value["provider"], ("id", "model", "request_id"))
    require(value["provider"]["id"] == config["provider"]["id"] and
            value["provider"]["model"] == config["provider"]["model"], "Provider identity mismatch")
    require(isinstance(value["provider"]["request_id"], str) and len(value["provider"]["request_id"]) <= 500,
            "Invalid provider request identity")
    keys(value["usage"], (), ("input_tokens", "output_tokens", "cached_input_tokens"))
    for counter in value["usage"].values():
        integer(counter, maximum=1_000_000_000)
    cached = value["usage"].get("cached_input_tokens")
    require(cached is None or cached <= value["usage"].get("input_tokens", -1), "Invalid cached token accounting")
    require(isinstance(value["result"], dict), "Provider must return a complete response object")
    return value


def _feedback(review):
    # Do not expose independent expectations, their values, IDs or pass/fail feedback.
    return {key: review[key] for key in ("stage", "semanticAcceptance", "diagnostics", "reviewItems")}


def _check_module_snapshot(config, contracts):
    """The executable fingerprint does not cover external module descriptors."""
    # Providers always receive the raw declarations, even when binding hints are disabled.
    if "modules" in contracts:
        require(public_contracts(config["compiler"]["contracts"])["modules"] == contracts["modules"],
                "Module declarations changed during authoring. Start a new session.")


def _compile(root, state, config, attempt, proposal):
    verify_inventory(root, state)
    contracts = loads(read(root / "contracts.json"))
    _check_module_snapshot(config, contracts)
    prefix = attempt["directory"]
    save(root, prefix + "/proposal.json", canonical(proposal), state["files"])
    out = root / prefix / "review"
    requirements_file = attempt.get("compilerRequirementsFile", state["requirementsFile"])
    command = config["compiler"]["argv"] + ["proposal", str(root / prefix / "proposal.json"),
              "--out", str(out), *contract_options(config["compiler"].get("contracts"))]
    if requirements_file is not None:
        command += ["--requirements", str(root / requirements_file)]
    target = state["target"]
    if state.get("targetFromSource"):
        require(state["render"] and target == contracts.get("sourceTarget"),
                "The saved source target changed")
        verify_source_target(config["compiler"]["argv"], proposal["request"], config["budget"]["timeoutSeconds"],
                             target, contracts=config["compiler"]["contracts"])
        # Preserve request.userText as the native selection authority.
        target = None
    if "infrastructureReview" in state:
        scope = _scope_review(root, state)
        require(scope == state["infrastructureReview"] and scope["status"] == infrastructure.READY and not state["render"],
                "The saved infrastructure decisions do not authorize this preview")
        target = scope["scope"]["orchestrationTarget"]
    if target:
        command += ["--target", target]
    if state["render"]:
        command += ["--render"]
    result = invoke(command, b"", config["budget"]["timeoutSeconds"], compiler_environment())
    require(not result["failure"], "Compiler process did not complete")
    verify_inventory(root, state)
    require(compiler_fingerprint(config) == state["compilerDigest"], "Compiler distribution changed")
    _check_module_snapshot(config, contracts)
    require((out / "proposal-review.json").is_file(),
            f"The compiler exited with code {result['returncode']} without a proposal review")
    review = loads(read(out / "proposal-review.json"))
    expected_version = 2 if requirements_file is not None else 1
    require(review.get("formatVersion") == expected_version and review.get("exitCode") == result["returncode"] and
            result["returncode"] in (0, 2, 3, 4, 70), "Compiler review and process status disagree")
    require(review.get("inputSource", {}).get("sha256") == digest(canonical(proposal)), "Compiler input receipt mismatch")
    if state.get("targetFromSource") and review.get("renderAuthorized"):
        require(review.get("target") == state["target"], "The compiler selected a different source target")
    for path in out.iterdir():
        require(path.is_file() and not path.is_symlink(), "Unexpected compiler evidence entry")
        os.chmod(path, 0o600)
        state["files"][str(path.relative_to(root))] = digest(path.read_bytes())
    attempt["review"] = review
    attempt["compilerLatencyMs"] = result["latencyMs"]
    attempt["requirementsFile"] = requirements_file
    return review


def _pending(proposal, reviewed_requirements):
    result = []
    report = proposal["response"].get("report", {})
    for index, question in enumerate(report.get("openQuestions", [])):
        if question.get("severity") == "REQUIRED":
            result.append({"id": f"question-{index}", "question": question["question"]})
    for index, decision in enumerate(report.get("missingDecisions", [])):
        result.append({"id": f"decision-{index}", "question": decision})
    if reviewed_requirements is None:
        for index, risk in enumerate(report.get("risks", [])):
            if risk.get("severity") == "HIGH" and not risk.get("mitigated", False):
                result.append({"id": f"risk-{index}", "question": risk["message"]})
        return result
    for item in reviewed_requirements["requirements"]:
        if item["check"].get("kind") == "clarification":
            result.append({"id": "requirement-" + item["id"], "question": item["check"]["question"]})
    if reviewed_requirements["confirmation"] != "CONFIRMED":
        result.append({"id": "requirements-confirmation", "question": "Review and confirm the independent requirements."})
    if not result:
        result.append({"id": "review-decision", "question": "Resolve the compiler's required review and supply confirmed requirements."})
    return result


def _needs_answers(review, reviewed_requirements):
    if review["exitCode"] == 3:
        return True
    # Missing decisions can prevent canonicalization of a partial proposal.
    # A decoded report can still ask the caller before any automatic repair.
    return (reviewed_requirements is None and review["semanticAcceptance"] == "rejected" and
            any(item["severity"] in ("REQUIRED", "HIGH") for item in review["reviewItems"]))


def _dispatch_limit(state, config, kind):
    budget = config["budget"]
    tokens, cost = reservation(config)
    if (len(state["attempts"]) >= budget["maxCalls"] or state["reservedTokens"] + tokens > budget["maxTotalTokens"]
            or state["reservedCostMicrousd"] + cost > budget["maxCostMicrousd"]):
        return "budget-exhausted"
    if kind == "repair" and state["repairCount"] >= budget["maxRepairs"]:
        return "repair-limit"
    return None


def _advance(root, state, config, environment, kind):
    contracts = loads(read(root / "contracts.json"))
    instructions = (root / "instructions.txt").read_text(encoding="utf-8")
    request = loads(read(root / "request.json"))
    previous, feedback = None, None
    investigation_config = config.get("investigation")
    output_schema = (investigation.output_schema(contracts["outputSchema"], investigation_config)
                     if investigation_config is not None else contracts["outputSchema"])
    protocol = state.get("dialogueProtocol")
    require(protocol in (None, dialogue.LEGACY_VERSION, dialogue.VERSION), "Unsupported goal dialogue protocol")
    if protocol:
        output_schema = dialogue.output_schema(output_schema, protocol)
    for attempt in reversed(state["attempts"]):
        name = attempt["directory"] + "/proposal.json"
        if name in state["files"]:
            previous = loads(read(root / name))["response"]
            # The compiler's fidelity verdict belongs to the reviewer. An explicit
            # revision forwards the user's note, never a pass/fail hint or private review.
            review = attempt.get("review")
            if review and not (state.get("reviewerRevisions") and review["semanticAcceptance"] == "accepted"):
                feedback = _feedback(review)
            break
    while True:
        verify_inventory(root, state)
        if investigation_config is not None:
            require(state["investigationSteps"] == sum(a["status"] == "investigated" for a in state["attempts"]),
                    "Investigation step ledger is inconsistent")
            try:
                investigation.verify_sources(investigation_config, environment, investigation.load(root, state))
            except investigation.SourceChanged as error:
                return _source_changed(root, state, error)
        tokens, cost = reservation(config)
        require(state["reservedTokens"] == tokens * len(state["attempts"]) and
                state["reservedCostMicrousd"] == cost * len(state["attempts"]) and
                state["repairCount"] == sum(a["kind"] == "repair" for a in state["attempts"]),
                "Dispatch reservation ledger is inconsistent")
        captured = {name for name in state["files"] if name.endswith("/provider-request.json")}
        require(captured == {a["directory"] + "/provider-request.json" for a in state["attempts"]},
                "Captured dispatch inventory is inconsistent")
        budget = config["budget"]
        limit = _dispatch_limit(state, config, kind)
        if limit:
            return _finish(root, state, limit)
        require(compiler_fingerprint(config) == state["compilerDigest"], "Compiler distribution changed")
        _check_module_snapshot(config, contracts)
        number = len(state["attempts"])
        attempt_id = digest(f"{state['runId']}:{number}".encode())
        payload = {"schema": "command-reasoning/v2", "model": config["provider"]["model"],
                   "effect_id": attempt_id, "instructions": instructions,
                   "input": {"request": request, "capabilityContracts": contracts["modules"],
                             "capabilityCatalog": contracts["capabilityCatalog"],
                             "previousResponse": previous, "compilerFeedback": feedback, "userAnswers": state["answers"]},
                   "output_schema": output_schema,
                   "response_schema": {"type": "object", "additionalProperties": False,
                       "$defs": output_schema["$defs"],
                       "required": ["schema", "result", "usage", "provider"], "properties": {
                           "schema": {"const": "command-reasoning/v2"}, "result": output_schema,
                           "usage": {"type": "object", "additionalProperties": False, "properties": {
                               k: {"type": "integer", "minimum": 0} for k in ("input_tokens", "output_tokens", "cached_input_tokens")}},
                           "provider": {"type": "object", "additionalProperties": False,
                               "required": ["id", "model", "request_id"], "properties": {
                                   k: {"type": "string"} for k in ("id", "model", "request_id")}}}}}
        if investigation_config is not None:
            payload["input"]["investigation"] = investigation.public(investigation.load(root, state))
        # Only public operation facts travel to the provider. The reviewer keeps the checks.
        for key in ("sourceOperation", "sourceSequence"):
            if key in contracts:
                payload["input"][key] = contracts[key]
        selected = {op["uses"] for op in contracts.get("sourceSequence", ()) if "uses" in op}
        if selected:
            payload["input"]["moduleBindings"] = [row for row in contracts["moduleBindings"] if row["uses"] in selected]
        elif "moduleBindings" in contracts and config["provider"].get("includeModuleBindings"):
            payload["input"]["moduleBindings"] = contracts["moduleBindings"]
        if "infrastructureGoal" in contracts:
            reconstructed = _scope_review(root, state)
            require(reconstructed == state["infrastructureReview"] and reconstructed["status"] == infrastructure.READY,
                    "The saved placement decisions changed before dispatch")
            scope = reconstructed["scope"]
            layout = scope_regions.control_layout(scope.get("operations", [scope]))
            payload["input"]["infrastructureScope"] = dict(scope, controlLayout=layout) if layout else scope
            if "moduleBindings" not in payload["input"]:
                selected = {step["selectedBinding"] for step in scope.get("operations", [scope])}
                payload["input"]["moduleBindings"] = [row for row in contracts["moduleBindings"] if row["uses"] in selected]
        if "moduleBindings" in payload["input"]:
            # Keep the retained portable catalog immutable. Only meanings attached to
            # the visible installed bindings are exposed to this provider invocation.
            offered = infrastructure.provider_bindings(payload["input"]["moduleBindings"],
                                                       payload["input"].get("infrastructureScope"))
            payload["input"]["moduleBindings"] = offered
            payload["input"]["capabilityCatalog"] = infrastructure.installed_catalog(contracts["capabilityCatalog"], offered)
        data = canonical(payload)
        # Conservative byte bound; token caps must additionally be enforced by the configured adapter.
        if len(data) > budget["maxInputTokensPerCall"]:
            return _finish(root, state, "input-reservation-exceeded")
        # A saved dispatch must fit the same wire limits when reloaded for review or repair.
        loads(data)
        require(not contains_credential(data, environment), "A credential appears in provider input")
        attempt = {"id": attempt_id, "directory": f"attempt-{number:03d}", "kind": kind,
                   "dispatchedAt": _now(),
                   "status": "dispatched", "reservedTokens": tokens, "reservedCostMicrousd": cost,
                   "requestSha256": digest(data), "redacted": False}
        _retain_before_dispatch(root, attempt["directory"] + "/provider-request.json", data, state["files"])
        state["attempts"].append(attempt)
        state["reservedTokens"] += tokens
        state["reservedCostMicrousd"] += cost
        state["repairCount"] += int(kind == "repair")
        state["status"] = "dispatched"
        # Durable reservation BEFORE a process can make a billable call. No uncertain replay.
        checkpoint(root, state)
        phase = "provider"
        try:
            monitoring = {}
            if (config["provider"]["id"] == "local-gguf" and not environment
                    and os.environ.get("FLOW_AUTHORING_COUNT_TURNS") == "1"
                    and config["provider"]["evidenceKind"] == "live" and not investigation_config):
                monitoring["observe"] = True
            result = invoke(config["provider"]["argv"], data, budget["timeoutSeconds"], environment, **monitoring)
            raw = result["stdout"]
            if contains_credential(raw, environment):
                raw = canonical({"redacted": True, "reason": "configured-credential-in-provider-output"})
                attempt["redacted"] = True
            save(root, attempt["directory"] + "/provider-response.json", raw, state["files"])
            attempt.update(responseSha256=digest(raw), latencyMs=result["latencyMs"])
            if attempt["redacted"]:
                attempt["status"] = "credential-in-response"
                return _finish(root, state, "provider-error")
            if result["failure"] or result["returncode"] != 0:
                attempt["status"] = result["failure"] or "provider-process-error"
                if not result["failure"]:
                    attempt["providerReturnCode"] = result["returncode"]
                return _finish(root, state, "provider-error")
            value = _provider_result(raw, config)
            attempt.update(provider=value["provider"], usage=value["usage"], status="received")
            if monitoring and "observation" in result:
                frame = canonical(observations.validated(result["observation"], attempt, budget))
                save(root, attempt["directory"] + "/turn-observations.json", frame, state["files"])
                attempt["turnObservationSha256"] = digest(frame)
            usage = value["usage"]
            if "input_tokens" in usage and "output_tokens" in usage:
                attempt["estimatedCostMicrousd"] = priced_usage(config, usage["input_tokens"], usage["output_tokens"])
            state["reportedUsage"].append(usage)
            if (usage.get("input_tokens", 0) > budget["maxInputTokensPerCall"] or
                    usage.get("output_tokens", 0) > budget["maxOutputTokensPerCall"]):
                return _finish(root, state, "provider-budget-overrun")
            reply = value["result"]
            if protocol and "kind" in reply:
                if reply["kind"] == "clarify":
                    questions = dialogue.read_questions(reply, protocol, state["answers"])
                    pending = dialogue.without_request_echo(questions, request["userText"])
                    echoed = len(pending) < len(questions)
                    if echoed:
                        attempt["filteredRequestEcho"] = True
                    if not pending:
                        attempt["status"] = "goal-repeated-as-question" if echoed else "answered-questions-repeated"
                        attempt["reason"] = ("The question repeats the original request. Use the supplied facts to propose a plan "
                                             "or ask for a specific missing decision." if echoed
                                             else "The requested decisions already have answers.")
                        feedback = {**(feedback or {}), "dialogue": attempt["reason"]}
                        kind = "repair"
                        checkpoint(root, state)
                        continue
                    state["pending"] = dialogue.scope_questions(pending, number + 1)
                    attempt["status"] = "clarification-requested"
                    return _finish(root, state, "awaiting-user")
                attempt["reason"] = dialogue.read_limitation(reply)
                attempt["status"] = "provider-cannot-plan"
                return _finish(root, state, "provider-cannot-plan")
            if investigation_config is not None:
                phase = "investigation"
                verify_inventory(root, state)
                investigation.verify_sources(investigation_config, environment, investigation.load(root, state))
                action = value["result"]
                if action.get("kind") == "investigate" and state["investigationSteps"] >= investigation_config["maxSteps"]:
                    attempt["status"] = "investigation-limit"
                    return _finish(root, state, "investigation-limit")
                ledger = investigation.load(root, state)
                updated = investigation.apply(ledger, action, investigation_config, environment, attempt_id)
                investigation.persist(root, state, updated, attempt["directory"] + "/investigation.json")
                if action["kind"] == "investigate":
                    attempt["status"] = "investigated"
                    state["investigationSteps"] += 1
                    if updated == ledger:
                        return _finish(root, state, "investigation-no-progress")
                    kind = "investigation"
                    checkpoint(root, state)
                    continue
                value["result"] = action["response"]
                decisions = investigation.pending(updated)
                if decisions:
                    proposal = {"formatVersion": 1, "providerId": config["provider"]["id"], "request": request,
                                "response": value["result"]}
                    save(root, attempt["directory"] + "/proposal.json", canonical(proposal), state["files"])
                    attempt["status"] = "investigation-awaiting-user"
                    state["pending"] = decisions
                    return _finish(root, state, "awaiting-user")
                if investigation.blocked(updated):
                    attempt["status"] = "investigation-blocked"
                    return _finish(root, state, "investigation-blocked")
                if investigation_config["formatVersion"] == 3:
                    from . import discovery_review
                    original = loads(read(root / state["requirementsFile"]))
                    derived, assessment, packet = discovery_review.prepare(action, updated, original,
                        contracts["capabilityCatalog"], state["runId"])
                    packet.update(target=state["target"], render=state["render"], settings=state["settings"])
                    name = attempt["directory"] + "/discovery-review-packet.json"
                    save(root, name, canonical(packet), state["files"])
                    attempt["discoveryReviewPacket"] = name
                    attempt["discoveryReviewPacketSha256"] = state["files"][name]
                    if derived is None:
                        attempt["status"] = "discovery-binding-blocked"
                        return _finish(root, state, "discovery-binding-blocked")
                    attempt["status"] = "awaiting-discovery-review"
                    return _finish(root, state, "awaiting-discovery-review")
                if investigation_config["formatVersion"] == 2:
                    from . import discovery_bindings
                    original = loads(read(root / state["requirementsFile"]))
                    discovery_bindings.validate_context(investigation_config["bindingRequirements"], original, contracts["capabilityCatalog"])
                    derived, binding_assessment = discovery_bindings.resolve(investigation_config["bindingRequirements"],
                        updated, action["bindings"], original, action["response"])
                    binding_assessment["originalRequirementsFileSha256"] = state["files"][state["requirementsFile"]]
                    name = attempt["directory"] + "/discovery-binding-assessment.json"
                    save(root, name, canonical(binding_assessment), state["files"])
                    attempt["discoveryBindingAssessment"] = name
                    if derived is None:
                        attempt["status"] = "discovery-binding-blocked"
                        return _finish(root, state, "discovery-binding-blocked")
                    name = attempt["directory"] + "/discovery-requirements.json"
                    save(root, name, canonical(derived), state["files"])
                    attempt["compilerRequirementsFile"] = name
                    attempt["originalRequirementsFile"] = state["requirementsFile"]
            proposal = {"formatVersion": 1, "providerId": config["provider"]["id"], "request": request,
                        "response": value["result"]}
            response_digest = digest(canonical(value["result"]))
            attempt["proposalResponseSha256"] = response_digest
            repeated = any(a.get("proposalResponseSha256") == response_digest for a in state["attempts"][:-1])
            # Every complete response is retained, including an unchanged replacement.
            phase = "compiler"
            if investigation_config is not None:
                investigation.verify_sources(investigation_config, environment, investigation.load(root, state))
            review = _compile_observed(root, state, config, environment, attempt, proposal,
                                       binding_assessment if "discoveryBindingAssessment" in attempt else None)
            attempt["status"] = "reviewed"
            outcome = _reviewed_status(review, state)
            if "infrastructureGoal" in contracts and review["semanticAcceptance"] == "accepted" and review.get("graphDigest"):
                receipt, mismatch = placement.inspect(root / attempt["directory"] / "review", scope, review)
                if receipt:
                    name = attempt["directory"] + "/placement-review.json"
                    save(root, name, canonical(receipt), state["files"])
                    attempt["placementReview"] = name
                if mismatch:
                    attempt["reason"] = mismatch
                    return _finish(root, state, "scope-mismatch")
            if outcome in ("accepted", "plan-ready-for-review") and state.get("reviewerRevisions"):
                revision = loads(read(root / state["reviewerRevisions"][-1]))
                if review.get("graphDigest") == revision["graphDigest"]:
                    attempt["reason"] = "The replacement compiled to the same graph as the draft selected for revision."
                    return _finish(root, state, "revision-unchanged")
            if outcome is not None:
                return _finish(root, state, outcome)
            reviewed_requirements = loads(read(root / state["requirementsFile"])) if state["requirementsFile"] else None
            if reviewed_requirements is not None and any(i["check"].get("kind") == "unsupported" for i in reviewed_requirements["requirements"]):
                return _finish(root, state, "representability-blocker")
            if _needs_answers(review, reviewed_requirements):
                questions = _pending(proposal, reviewed_requirements)
                state["pending"] = dialogue.scope_questions(questions, number + 1) if protocol else questions
                return _finish(root, state, "awaiting-user")
            if repeated:
                return _finish(root, state, "unchanged-proposal")
            # Only compiler input/semantic diagnostics are eligible for automatic correction.
            previous, feedback, kind = value["result"], _feedback(review), "repair"
            checkpoint(root, state)
        except investigation.SourceChanged as error:
            attempt["status"] = "source-changed"
            return _source_changed(root, state, error)
        except (HostError, OSError, ValueError, KeyError, TypeError) as error:
            # Partial/unknown outcomes remain reserved. Never echo external exception strings.
            attempt["status"] = "unusable-result"
            attempt["failurePhase"] = phase
            attempt["diagnostic"] = str(error) if isinstance(error, HostError) else "Unusable process or evidence result"
            return _finish(root, state, "provider-or-compiler-error")


def _compile_observed(root, state, config, environment, attempt, proposal, binding_assessment):
    investigation_config = config.get("investigation")
    review = _compile(root, state, config, attempt, proposal)
    inventory_validation = None
    if investigation_config is not None:
        inventory_validation = investigation.verify_sources(investigation_config, environment, investigation.load(root, state))
    if "discoveryBindingAssessment" in attempt:
        from . import discovery_bindings
        name = attempt["directory"] + "/review/request-fidelity-review.json"
        require(name in state["files"] or review["exitCode"] != 0, "Accepted proposal has no discovery fidelity receipt")
        if name in state["files"]:
            bound = discovery_bindings.verify_compiler_receipt(binding_assessment, loads(read(root / name)), review)
            if inventory_validation is not None:
                bound["inventoryValidation"] = inventory_validation
            name = attempt["directory"] + "/discovery-binding-result.json"
            save(root, name, canonical(bound), state["files"])
            attempt["discoveryBindingResult"] = name
    return review


def _reviewed_status(review, state):
    if review["exitCode"] == 70 or any(d.get("field") == "$.requirements" for d in review["diagnostics"]):
        return "compiler-error"
    if review["stage"] == "INPUT" and any(
            d.get("field") == "$.request" or d.get("field", "").startswith("$.request.")
            for d in review["diagnostics"]):
        # The host freezes the original request and target; candidate replacement cannot fix them.
        return "caller-input-error"
    fidelity = review["requestFidelity"]
    if fidelity in ("unsupported", "violated"):
        return "unsupported" if fidelity == "unsupported" else "fidelity-violation"
    faithful = (review["semanticAcceptance"] == "accepted" and fidelity == "requirements-satisfied" and
                not any(i["severity"] in ("REQUIRED", "HIGH") for i in review["reviewItems"]))
    if review["exitCode"] == 0:
        if state["requirementsFile"] is None:
            disposition = review.get("targetDisposition")
            scope = state.get("infrastructureReview", {}).get("scope", {})
            preview = (disposition in ("review_only", "executable") and bool(review.get("target"))
                       and scope.get("orchestrationTarget") == review["target"])
            ready = (review["semanticAcceptance"] == "accepted" and fidelity == "unassessed" and
                     review.get("graphDigest") and (disposition == "not-requested" or preview) and
                     not review.get("renderAuthorized") and not review.get("renderRequested") and
                     not any(i["severity"] in ("REQUIRED", "HIGH") for i in review["reviewItems"]))
            return "plan-ready-for-review" if ready else "compiler-error"
        authorized = faithful and (not state["render"] or review.get("renderAuthorized") is True)
        return "accepted" if authorized else "compiler-error"
    if review["stage"] == "MATERIALIZATION":
        return "target-blocked"
    return None
