# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Resolve the documented authoring handoff for navigation, never for promotion."""

from pathlib import Path

import yaml


class _Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError(f"duplicate YAML key in mapping at line {node.start_mark.line + 1}")
        return result


def _file(root, name, directory="", suffix=".yaml"):
    # Never follow a pointer into evidence, a different checkout or a symlink.
    folder = root / ".flow-agent" / directory
    if not isinstance(name, str) or not name.endswith(suffix):
        raise ValueError(f"expected a {suffix} path under {folder.name}")
    path = root / name
    if (path.parent != folder or path.relative_to(root).as_posix() != name
            or path.resolve() != path or not path.is_file()):
        raise ValueError(f"missing or unsafe authoring path: {name}")
    return path


def _read(root, name, directory=""):
    path = _file(root, name, directory)
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)
    except (yaml.YAMLError, ValueError) as error:
        raise ValueError(f"invalid authoring document {name}: {error}") from error


def _agree(label, value, *others):
    if not isinstance(value, str) or not value.strip() or any(v != value for v in others):
        raise ValueError(f"missing or inconsistent {label}")
    return value


def context(root: Path) -> dict:
    """Return repository-relative pointers and recorded gates for this checkout."""
    try:
        return _resolve(root.resolve())
    except (KeyError, TypeError, OSError, RuntimeError) as error:
        raise ValueError(f"unsupported or incomplete authoring route: {error}") from error


def _resolve(root):
    index = ".flow-agent/roadmap.yaml"
    state_path = ".flow-agent/release-state.yaml"
    state = _read(root, state_path)
    route = state["roadmapState"]
    parent_state = state["recoveryBoundedAuthoring"]
    focus_state = parent_state["sourceGoalFidelity"]

    handoff = _read(root, index)["currentDecision"]
    post_path = _agree("post-toolchain pointer", handoff["postToolchainRoadmap"],
                       route["postToolchainRoadmap"])
    post = _read(root, post_path)
    decision = post["currentDecision"]
    selection = post["recoveryRoadmap"]
    recovery_path = _agree("recovery pointer", decision["nextItemRoadmap"], selection["path"])
    recovery = _read(root, recovery_path)
    current = recovery["currentDecision"]
    authoring = recovery["authoringDevelopment"]
    _agree("active authoring route", "active", post["status"], decision["activationState"],
           recovery["status"], current["activationState"], authoring["status"],
           selection["status"], selection["activationState"], route["nextRecoveryActivationState"])

    parent = _agree("parent", current["nextItem"], decision["nextItem"], authoring["selectedSlice"],
                    selection["activeItem"], route["nextRecoveryItem"], parent_state["candidate"])
    parent_package = _agree("parent package", current["workPackage"], current["correctiveWorkPackage"],
                            decision["workPackage"], authoring["workPackage"],
                            selection["activeWorkPackage"], route["activeRecoveryWorkPackage"],
                            parent_state["workPackage"])
    focus = _agree("focus", authoring["selectedFollowupSlice"], focus_state["selectedSlice"])
    package = _agree("focus package", authoring["selectedFollowupWorkPackage"],
                     focus_state["workPackage"])

    def read_package(version, path):
        document = _read(root, path, "work-packages")
        _agree("package version", version, document["version"])
        _agree("package roadmap", f"{recovery_path}#{parent}", document["roadmapReference"])
        _agree("candidate status", "candidate", document["status"], parent_state["status"])
        return document

    read_package(parent, parent_package)
    document = read_package(focus, package)
    _agree("baseline", document["baseline"], focus_state["baselineMain"])
    predecessor = document["predecessorPullRequest"]
    if (type(predecessor) is not int or predecessor <= 0
            or type(focus_state["predecessorPullRequest"]) is not int
            or predecessor != focus_state["predecessorPullRequest"]):
        raise ValueError("invalid or inconsistent predecessor")
    for source in (parent_state, focus_state):
        report = _file(root, source["report"], "reports", ".md")
        if report.stem != Path(source["workPackage"]).stem or source.get("previousReport") == source["report"]:
            raise ValueError("report does not match the selected work package")
    if (type(focus_state["promotionBlocked"]) is not bool
            or type(focus_state["recoveryClosure"]) is not bool
            or parent_state["recoveryClosure"] is not focus_state["recoveryClosure"]):
        raise ValueError("invalid or inconsistent release gates")
    return {
        "roadmaps": [index, post_path, recovery_path], "releaseState": state_path,
        "parent": parent, "parentPackage": parent_package, "parentReport": parent_state["report"],
        "focus": focus, "package": package, "report": focus_state["report"],
        "promotionBlocked": focus_state["promotionBlocked"],
        "liveEvaluationGate": _agree("live gate", parent_state["liveEvaluationGate"]),
        "heldOutRenderGate": _agree("render gate", parent_state["heldOutRenderGate"]),
        "recoveryClosure": focus_state["recoveryClosure"],
    }
