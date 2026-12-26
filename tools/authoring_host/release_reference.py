# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Copy a reviewed operator distribution only after explicit kit and target selection."""
from pathlib import Path
import shlex
import tempfile

from .contracts import canonical, checkpoint, digest, loads, read, require, save, verify_inventory

KIT_ID = "aks-canary"
KIT = Path(__file__).resolve().parents[1] / "release_kits" / KIT_ID
FILES = ("Jenkinsfile", "release.py", "release.example.json", "README.md")
STATUS = "release-reference-available"
VERSION = "release-reference/2"


def _contents():
    return {name: (KIT / name).read_bytes() for name in FILES}


def _manifest(contents):
    return {"kit": KIT_ID, "target": "jenkins", "files": {name: digest(data) for name, data in contents.items()}}


def offer(directory, kit):
    require(kit == KIT_ID, "Select an installed reference kit")
    manifest = _manifest(_contents())
    directory = Path(directory).absolute()
    directory.mkdir(mode=0o700, exist_ok=False)
    state = {"status": STATUS, "hostVersion": VERSION, "files": {}}
    save(directory, "request.json", canonical({"kit": kit}), state["files"])
    save(directory, "reference.json", canonical(manifest), state["files"])
    checkpoint(directory, state)
    return state


def _checked_contents(directory, state):
    # Older sessions inferred a kit from user prose. Require a fresh selection.
    require(state.get("hostVersion") == VERSION and state.get("status") == STATUS
            and set(state.get("files", {})) == {"request.json", "reference.json"},
            f"Select the kit explicitly with flow-author reference --kit {KIT_ID} --out NEW_DIRECTORY")
    verify_inventory(directory, state)
    require(loads(read(directory / "request.json")) == {"kit": KIT_ID}, "Invalid reference selection")
    contents = _contents()
    require(loads(read(directory / "reference.json")) == _manifest(contents),
            "The installed release kit changed. Select the kit again to review the current version.")
    return contents


def view(directory, state):
    _checked_contents(directory, state)
    command = ["flow-author", "materialize", "--run", str(directory), "--target", "jenkins",
               "--out", str(directory / "release")]
    return {"kit": KIT_ID, "status": STATUS, "evidenceKind": "packaged-operator-reference",
            "targetOptions": ["jenkins"], "materializeCommand": shlex.join(command),
            "description": "Use two existing Kubernetes Deployments on AKS, a digest-bound build SBOM, "
                           "an application probe, and a Jenkins reviewer group. Select Jenkins to copy the release kit."}


def materialize(directory, target, destination):
    state = loads(read(directory / "state.json"))
    require(target == "jenkins", "Unsupported reference target")
    contents = _checked_contents(directory, state)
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
