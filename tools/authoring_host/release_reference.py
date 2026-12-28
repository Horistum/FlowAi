# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Copy a reviewed operator distribution only after explicit kit and target selection."""
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
import re
import shlex
import tempfile

from .contracts import HostError, MAX_BYTES, canonical, checkpoint, digest, keys, loads, require, save
from .inventory_provenance import read_regular

ROOT = Path(__file__).resolve().parents[1] / "release_kits"
STATUS = "release-reference-available"
VERSION = "release-reference/2"


@dataclass(frozen=True)
class ReferenceKit:
    identifier: str
    target: str
    description: str
    files: tuple[str, ...]


def _component(value, *, filename=False):
    pattern = r"\.?[A-Za-z0-9][A-Za-z0-9_.-]*" if filename else r"[A-Za-z0-9][A-Za-z0-9_.-]*"
    require(isinstance(value, str) and len(value) <= 255 and re.fullmatch(pattern, value)
            and not value.endswith(".") and not PureWindowsPath(value).is_reserved(),
            "Invalid release kit identifier or filename")


def _read(path, limit=MAX_BYTES):
    try:
        return read_regular(path.absolute(), limit)
    except OSError:
        raise HostError("Missing or unsafe release kit file") from None


def _catalog(root):
    root = Path(root).absolute()
    require(".." not in root.parts and root.is_dir() and not root.is_symlink(), "Invalid release kit root")
    catalog = loads(_read(root / "catalog.json"))
    require(isinstance(catalog, dict) and catalog and len({key.casefold() for key in catalog}) == len(catalog),
            "Expected distinct installed release kit identifiers")
    kits = {}
    for identifier, declaration in catalog.items():
        _component(identifier)
        keys(declaration, ("target", "description", "files"))
        target, description, names = declaration["target"], declaration["description"], declaration["files"]
        _component(target)
        require(isinstance(description, str) and description.strip() and description.isprintable(),
                "Expected a printable release kit description")
        require(isinstance(names, list) and names, "Expected release kit files")
        for name in names:
            _component(name, filename=True)
        require(len({name.casefold() for name in names}) == len(names), "Duplicate release kit filename")
        kits[identifier] = ReferenceKit(identifier, target, description, tuple(names))
    return kits


def _snapshot(root, kit):
    # One immutable selection owns one byte budget. An unrelated installed
    # bundle cannot consume the budget or provide files for this selection.
    remaining = MAX_BYTES
    contents = {}
    for name in kit.files:
        contents[name] = _read(root / kit.identifier / name, remaining)
        remaining -= len(contents[name])
    return contents


def installed_kits(root: Path) -> dict[str, ReferenceKit]:
    """Validate all payloads during product isolation, one bundle at a time."""
    kits = _catalog(root)
    for kit in kits.values():
        _snapshot(root, kit)
    return kits


def _selected(identifier):
    kits = _catalog(ROOT)
    require(isinstance(identifier, str) and identifier in kits, "Select an installed reference kit")
    kit = kits[identifier]
    return kit, _snapshot(ROOT, kit)


def _manifest(kit, contents):
    return {"kit": kit.identifier, "target": kit.target, "description": kit.description,
            "files": {name: digest(data) for name, data in contents.items()}}


def offer(directory, kit):
    selected, contents = _selected(kit)
    manifest = canonical(_manifest(selected, contents))
    require(len(manifest) <= MAX_BYTES, "Release kit manifest exceeds host byte limit")
    directory = Path(directory).absolute()
    directory.mkdir(mode=0o700, exist_ok=False)
    state = {"status": STATUS, "hostVersion": VERSION, "files": {}}
    save(directory, "request.json", canonical({"kit": kit}), state["files"])
    save(directory, "reference.json", manifest, state["files"])
    checkpoint(directory, state)
    return state


def _checked_contents(directory, state):
    # Older sessions inferred a kit from user prose. Require a fresh selection.
    require(isinstance(state, dict) and state.get("hostVersion") == VERSION and state.get("status") == STATUS,
            "Select the kit explicitly with flow-author reference --kit KIT_ID --out NEW_DIRECTORY")
    keys(state.get("files"), ("request.json", "reference.json"))
    evidence = {}
    for name, expected in state["files"].items():
        data = _read(directory / name)
        require(digest(data) == expected, "Retained evidence changed")
        evidence[name] = loads(data)
    keys(evidence["request.json"], ("kit",))
    kit, contents = _selected(evidence["request.json"]["kit"])
    require(evidence["reference.json"] == _manifest(kit, contents),
            "The installed release kit changed. Select the kit again to review the current version.")
    return kit, contents


def view(directory, state):
    kit, _ = _checked_contents(directory, state)
    command = ["flow-author", "materialize", "--run", str(directory), "--target", kit.target,
               "--out", str(directory / "release")]
    return {"kit": kit.identifier, "status": STATUS, "evidenceKind": "packaged-operator-reference",
            "targetOptions": [kit.target], "materializeCommand": shlex.join(command), "description": kit.description}


def materialize(directory, target, destination):
    state = loads(_read(directory / "state.json"))
    kit, contents = _checked_contents(directory, state)
    require(target == kit.target, "Unsupported reference target")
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
    print(f"Release kit: {destination.absolute()}\n{kit.description}")
