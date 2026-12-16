# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Offer a reviewed operator distribution for fully covered release goals."""
from pathlib import Path
import re
import shlex
import tempfile

from .contracts import canonical, checkpoint, digest, loads, read, require, save, verify_inventory

KIT = Path(__file__).resolve().parents[1] / "release_kits" / "aks-canary"
FILES = ("Jenkinsfile", "release.py", "release.example.json", "README.md")
STATUS = "release-reference-available"
# These describe the scope of the offer. An unmatched clause goes through normal planning.
PIPELINE = r"(?:(?:give me|create|build|prepare|write|generate) )?(?:(?:an?|the) )?"
AKS = r"(?:aks|azure kubernetes service)"
EXISTING = r"(?:an? |the )?(?:existing|already running)"
RELEASE = r"(?:release|deployment) pipeline"
SIGN = r"sign (?:the |its |a )?(?:sbom|software bill of materials)"
APPROVAL = (
    r"(?:(?:roll out|promote|deploy)(?: to (?:production|stable))? only after "
    r"(?:a human|a reviewer|an operator) (?:approves|accepts) (?:the )?canary results|"
    r"require (?:human|manual) approval of (?:the )?canary results before (?:rollout|promotion|production))"
)
SCOPE = (
    (PIPELINE + AKS + " " + RELEASE, {"pipeline", "aks"}),
    (PIPELINE + r"(?:jenkins )?" + RELEASE + " for " + EXISTING + " " + AKS + " cluster", {"pipeline", "aks", "reuse"}),
    (r"(?:reuse|use|target|deploy to) " + EXISTING + r" (?:aks )?cluster", {"reuse"}),
    (SIGN, {"sbom"}),
    (APPROVAL, {"approval"}),
)


def covers(request):
    if (not isinstance(request.get("userText"), str) or set(request) - {"userText", "context", "mode"} or
            request.get("context", {}) not in ({}, {"target": "jenkins"}) or request.get("mode", "DRAFT") != "DRAFT"):
        return False
    goal = " ".join(request["userText"].lower().split()).rstrip(".")
    meanings = set()
    for clause in re.split(r"\s*(?:[.,;:]\s*(?:and\s+)?|\band\b\s*)", goal):
        scope = next((fields for pattern, fields in SCOPE if re.fullmatch(pattern, clause)), None)
        if scope is None or meanings.intersection(scope):
            return False
        meanings.update(scope)
    return meanings == {"pipeline", "aks", "reuse", "sbom", "approval"}


def packaged_digests():
    return {name: digest((KIT / name).read_bytes()) for name in FILES}


def offer(directory, request_data):
    directory = Path(directory).absolute()
    directory.mkdir(mode=0o700, exist_ok=False)
    state = {"status": STATUS, "hostVersion": "release-reference/1", "files": {}}
    save(directory, "request.json", request_data, state["files"])
    save(directory, "reference.json", canonical(packaged_digests()), state["files"])
    checkpoint(directory, state)
    return state


def view(directory, request):
    command = ["flow-author", "materialize", "--run", str(directory), "--target", "jenkins",
               "--out", str(directory / "release")]
    return {"goal": request["userText"], "status": STATUS, "evidenceKind": "packaged-operator-reference",
            "targetOptions": ["jenkins"], "materializeCommand": shlex.join(command),
            "description": "Use two existing Kubernetes Deployments on AKS, a digest-bound build SBOM, "
                           "an application probe, and a Jenkins reviewer group. Select Jenkins to copy the release kit."}


def materialize(directory, target, destination):
    state = loads(read(directory / "state.json"))
    require(state.get("hostVersion") == "release-reference/1" and state.get("status") == STATUS
            and set(state.get("files", {})) == {"request.json", "reference.json"}, "Expected a release reference session")
    verify_inventory(directory, state)
    require(target == "jenkins" and covers(loads(read(directory / "request.json"))), "Unsupported release reference")
    contents = {name: (KIT / name).read_bytes() for name in FILES}
    require(loads(read(directory / "reference.json")) == {n: digest(data) for n, data in contents.items()},
            "The installed release kit changed. Start a new plan to review the current version.")
    # Reserve the name exclusively, then publish the whole staged directory in one rename.
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp) / "kit"
        staged.mkdir(mode=0o700)
        for name, data in contents.items():
            (staged / name).write_bytes(data)
        destination.mkdir(mode=0o700, exist_ok=False)
        try:
            staged.replace(destination)
        except OSError:
            destination.rmdir()
            raise
    print(f"Release kit: {destination.absolute()}\nConfigure the release using README.md before running the Jenkinsfile.")
