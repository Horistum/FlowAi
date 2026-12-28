#!/usr/bin/env python3
# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Real installed-compiler process proof with explicitly deterministic provider peers."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import redirect_stdout
import copy
import json
from multiprocessing import get_context
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
import traceback

from authoring_host.contracts import HostError, canonical, loads, read, require, verify_inventory
from authoring_host.evaluation import evaluate
from authoring_host.session import resume, start
from verify_goal_authoring import verify as verify_goal_authoring
from verify_authoring_investigation import verify as verify_investigation
from verify_system_discovery import verify as verify_system_discovery
from verify_managed_inventory import verify as verify_managed_inventory
from verify_discovery_review import verify as verify_discovery_review
from verify_system_automation import verify as verify_system_automation
from verify_structured_authoring import verify as verify_structured_authoring
from verify_operation_outcomes import verify as verify_operation_outcomes
from verify_failure_regions import verify as verify_failure_regions
from verify_run_evidence import verify as verify_run_evidence
from verify_observation_host import verify as verify_observation_host
from verify_resource_lineage import verify as verify_resource_lineage
from verify_deployed_observer import verify as verify_deployed_observer
from verify_runtime_identities import verify as verify_runtime_identities
from verify_operation_preconditions import verify as verify_operation_preconditions


def _verify_corpus(root, cli, *, infrastructure_only=False):
    corpus = root / "conformance/authoring"
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    with tempfile.TemporaryDirectory(prefix="flow-authoring-proof-") as temp:
        work = Path(temp)
        source, counter = work / "responses.json", work / "counter"
        config = {"formatVersion": 1, "provider": {"id": "test-provider", "model": "fixture-only", "version": "peer/1",
            "evidenceKind": "deterministic-test", "credentialEnv": [],
            "argv": [sys.executable, str(root / "tools/tests/fixtures/authoring_peer.py"), "provider", str(source), str(counter)]},
            "compiler": {"argv": [str(cli)], "commit": commit, "contracts": str(root)},
            "budget": {"maxInputTokensPerCall": 150000, "maxOutputTokensPerCall": 8192, "maxTotalTokens": 474576,
                       "maxCostMicrousd": 1000000, "inputMicrousdPerMillionTokens": 1000000,
                       "outputMicrousdPerMillionTokens": 4000000, "timeoutSeconds": 120}}
        def fixture(name):
            return loads(read(corpus / (name + ".proposal.json")))
        def sequence(values):
            source.write_bytes(canonical([{"response": v["response"]} for v in values]))
            counter.unlink(missing_ok=True)
        goal_work = work / "goal-authoring"
        goal_work.mkdir()
        if infrastructure_only:
            from verify_infrastructure_goals import verify as verify_infrastructure
            verify_infrastructure(root, cli, goal_work, config, sequence, counter)
            print("Installed infrastructure scope and placement checks passed.")
            return
        verify_goal_authoring(root, cli, goal_work, config, sequence, counter)
        proposal = fixture("deployment-specified")
        req = read(corpus / "deployment-specified.requirements.json")
        invalid = copy.deepcopy(proposal)
        invalid["response"]["normalizedIntent"]["workflows"][0]["steps"][-1]["requires"] = ["absent-step"]
        sequence([invalid, proposal])
        state = start(config, canonical(proposal["request"]), req, work / "repair")
        require(state["status"] == "accepted" and state["repairCount"] == 1, "Installed compiler repair failed")
        verify_inventory(work / "repair", state)
        corrupted = copy.deepcopy(proposal)
        for step in corrupted["response"]["normalizedIntent"]["workflows"][0]["steps"]:
            if step["capability"] == "DEPLOY":
                step["params"]["image"] = "registry.example.invalid/other@sha256:" + "b" * 64
        sequence([corrupted])
        state = start(config, canonical(proposal["request"]), req, work / "fidelity")
        require(state["status"] == "fidelity-violation" and len(state["attempts"]) == 1, "Fidelity violation was not terminal")
        provisional = loads(req)
        provisional.update(confirmation="PROVISIONAL", reviewerId=None)
        sequence([proposal])
        state = start(config, canonical(proposal["request"]), canonical(provisional), work / "clarification")
        require(state["status"] == "awaiting-user", "Unconfirmed requirements did not stop")
        answers = {"runId": state["runId"], "reviewerId": loads(req)["reviewerId"], "answers": [
            {"id": p["id"], "answer": "I confirm these original requirements."} for p in state["pending"]]}

        # Exercise the continuation boundary with real compiler-accepted requirements.
        # Rejected changes must neither consume a provider call nor alter retained evidence.
        mutations = []
        removed = loads(req)
        removed["requirements"] = [item for item in removed["requirements"] if item["id"] != "approval-first"]
        mutations.append(removed)
        for identifier, field, value in (
                ("digest", "expected", "registry.example.invalid/other@sha256:" + "b" * 64),
                ("verified-resource", "expected", "different"),
                ("approval", "maximum", 2)):
            changed = loads(req)
            next(item for item in changed["requirements"] if item["id"] == identifier)["check"][field] = value
            mutations.append(changed)
        duplicate = loads(req)
        duplicate["requirements"].append(copy.deepcopy(duplicate["requirements"][0]))
        mutations.append(duplicate)
        snapshot = read(work / "clarification" / "state.json")
        files_before = {str(p.relative_to(work / "clarification")) for p in (work / "clarification").rglob("*")}
        for changed in mutations:
            try:
                resume(work / "clarification", canonical(answers), canonical(changed))
            except HostError:
                pass
            else:
                raise AssertionError("Clarification accepted a changed established requirement")
            require(read(work / "clarification" / "state.json") == snapshot,
                    "Rejected clarification changed session state")
            require({str(p.relative_to(work / "clarification")) for p in (work / "clarification").rglob("*")} == files_before,
                    "Rejected clarification wrote continuation evidence")
            require(counter.read_text() == "1", "Rejected clarification dispatched a provider call")
            verify_inventory(work / "clarification", state)
        state = resume(work / "clarification", canonical(answers), req)
        require(state["status"] == "accepted" and state["clarificationCount"] == 1, "Explicit clarification did not resume")
        certificate = fixture("certificate-specified")
        certificate_requirements = read(corpus / "certificate-specified.requirements.json")
        graph_digests = set()
        for target in ("local", "argo-workflows", "azure-devops", "jenkins", "github-actions", "tekton"):
            sequence([certificate])
            directory = work / target
            state = start(config, canonical(certificate["request"]), certificate_requirements, directory,
                          target=target, render=True)
            require(state["status"] == "target-blocked" and len(state["attempts"]) == 1,
                    "Blocked target was retried or lost its classification")
            review = state["attempts"][0]["review"]
            require(review["semanticAcceptance"] == "accepted" and review["requestFidelity"] == "requirements-satisfied"
                    and review["renderAuthorized"] is False, "Blocked target lost accepted canonical evidence")
            graph_digests.add(review["graphDigest"])
            if target in ("local", "argo-workflows", "azure-devops"):
                require(review["targetDisposition"] == "blocked" and any(
                        d["code"] == "PROPOSAL_TARGET_PROJECTION_UNAVAILABLE" for d in review["diagnostics"]),
                        "Unavailable target lost its stable diagnostic")
                require(set(review["artifacts"]) == {"proposal-review.json", "request-fidelity-review.json",
                        "workflow-execution-plan-set.json", "execution-plan.json", "canonical-execution-plan.json"},
                        "Unavailable target published a target artifact or lost its canonical plans")
            else:
                require(review["targetDisposition"] == "review_only" and any(
                        d["code"] == "CLI_RENDER_NOT_AUTHORIZED" for d in review["diagnostics"]),
                        "Certificate fixture unexpectedly acquired executable target support")
            verify_inventory(directory, state)
        require(len(graph_digests) == 1 and None not in graph_digests, "Target selection changed canonical meaning")
        sequence([certificate])
        state = start(config, canonical(certificate["request"]), certificate_requirements, work / "unknown-target",
                      target="unknown", render=True)
        require(state["status"] == "caller-input-error" and len(state["attempts"]) == 1,
                "Unknown caller-owned target triggered model repair")
        verify_inventory(work / "unknown-target", state)
        declared = copy.deepcopy(certificate["request"])
        declared.setdefault("context", {})["target"] = "jenkins"
        declared_requirements = loads(certificate_requirements)
        declared_requirements["request"] = declared
        sequence([certificate])
        state = start(config, canonical(declared), canonical(declared_requirements), work / "conflicting-target",
                      target="tekton", render=True)
        require(state["status"] == "caller-input-error" and len(state["attempts"]) == 1,
                "Conflicting caller-owned targets triggered model repair")
        verify_inventory(work / "conflicting-target", state)
        index = loads(read(corpus / "corpus.json"))
        sequence([fixture(case["id"]) for _ in range(3) for case in index["cases"]])
        result = evaluate(config, corpus / "corpus.json", work / "corpus", target="jenkins", max_cost_microusd=36_000_000)
        require(result["completedRuns"] == 36 and result["firstPassAccepted"] == 15 and result["finalAccepted"] == 15,
                "Frozen corpus outcomes changed through installed host")
        require(all(result["faithfulPlanPerDomain"].values()), "A corpus domain lost its faithful canonical plan")
        require(not result["heldOutSpecifiedRender"] and not result["milestoneComplete"], "Fixture evidence overstated completion")
        for row in result["runs"]:
            case = next(c for c in index["cases"] if c["id"] == row["case"])
            expected = {0: "accepted", 3: "awaiting-user", 4: "unsupported"}[case["expectedExit"]]
            if row["case"] == "certificate-specified":
                expected = "target-blocked"
            require(row["status"] == expected, "Installed corpus classification changed")
        attempts = sum(len(loads(read(path)).get("attempts", [])) for path in work.rglob("state.json"))
        print(json.dumps({"status": "PASS", "evidenceKind": "deterministic-test", "corpusRuns": 36,
                          "processAttempts": attempts, "rejectedClarificationMutations": len(mutations), "faithfulCorpusPlans": 15, "heldOutSpecifiedRender": False,
                          "milestoneComplete": False}))


def _verify_integrations(root, cli):
    for check in (
        verify_investigation, verify_system_discovery, verify_managed_inventory, verify_discovery_review,
        verify_system_automation, verify_structured_authoring, verify_operation_outcomes, verify_failure_regions,
        verify_run_evidence, verify_observation_host, verify_resource_lineage, verify_deployed_observer,
        verify_runtime_identities, verify_operation_preconditions,
    ):
        _timed(check.__module__, check, root, cli)


def _timed(name, check, root, cli):
    start_time = monotonic()
    try:
        check(root, cli)
    finally:
        print(f"Installed proof {name} elapsed {monotonic() - start_time:.2f}s", file=sys.stderr, flush=True)


def _record(name, check, root, cli, log):
    # Keep the JSON reports in serial order even when both checks finish together.
    with log.open("w", encoding="utf-8") as stream, redirect_stdout(stream):
        _timed(name, check, root, cli)


def verify(root, cli, *, infrastructure_only=False, workers=1):
    root, cli = Path(root).resolve(), Path(cli).resolve()
    if workers not in (1, 2):
        raise ValueError("Expected one or two verification workers")
    if infrastructure_only:
        return _verify_corpus(root, cli, infrastructure_only=True)
    groups = {"corpus": _verify_corpus, "integrations": _verify_integrations}
    if workers == 1:
        for name, check in groups.items():
            _timed(name, check, root, cli)
        return

    # Inventory tests temporarily patch host functions. Keep them out of the
    # corpus process, which owns its own provider counter and response stream.
    failures = set()
    with tempfile.TemporaryDirectory(prefix="flow-proof-logs-") as temp, \
            ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        pending = {pool.submit(_record, name, check, root, cli, Path(temp) / name): name
                   for name, check in groups.items()}
        for future in as_completed(pending):
            try:
                future.result()
            except (Exception, SystemExit):
                traceback.print_exc()
                failures.add(pending[future])
        for name in groups:
            log = Path(temp) / name
            if log.is_file():
                with log.open(encoding="utf-8") as stream:
                    shutil.copyfileobj(stream, sys.stdout)
    if failures:
        raise RuntimeError("Installed proofs failed: " + ", ".join(sorted(failures)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--cli", required=True)
    parser.add_argument("--infrastructure-only", action="store_true", help="Run the installed infrastructure scope checks in isolation")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1,
                        help="Run the corpus and independent integrations serially (1) or in separate processes (2)")
    args = parser.parse_args()
    verify(args.root, args.cli, infrastructure_only=args.infrastructure_only, workers=args.workers)
