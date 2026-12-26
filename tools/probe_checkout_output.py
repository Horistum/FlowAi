# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise the native checkout step from an exported manual workflow against local Git repositories."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from authoring_host.contracts import MAX_BYTES, HostError, digest, keys, loads, read, require
from probe_outcome import RuntimeMismatch, expect_outcome

# The executable is the reviewed upstream action bundle, never code from the candidate workflow.
CHECKOUT_JS = "ff743df9891fd49ffdf6e6bb11ad574bce26a13862ede59474201ef4c9ae029e"


class CheckoutPayloadMismatch(RuntimeMismatch):
    """The native action checked out known bytes different from the requested file."""


def checkout_inputs(workflow):
    import yaml

    class UniqueLoader(yaml.BaseLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep)
            require(len(mapping) == len(node.value), "Duplicate workflow mapping key")
            return mapping

    require(len(workflow) <= MAX_BYTES, "Workflow exceeds probe byte limit")
    try:
        # This restricted native workflow has no use for aliases, tags or multiple documents.
        require(not any(isinstance(token, (yaml.AliasToken, yaml.AnchorToken, yaml.TagToken)) for token in yaml.scan(workflow)),
                "Unsupported YAML indirection")
        doc = yaml.load(workflow, Loader=UniqueLoader)
    except (yaml.YAMLError, RecursionError) as error:
        raise HostError("Invalid checkout workflow YAML") from error
    keys(doc, ("on", "jobs"), ("name",))
    require(doc["on"] in ("workflow_dispatch", {"workflow_dispatch": ""}, {"workflow_dispatch": {}}),
            "Expected a manually dispatched workflow without parameters")
    require(isinstance(doc["jobs"], dict) and len(doc["jobs"]) == 1, "Expected a single job")
    job, = doc["jobs"].values()
    keys(job, ("runs-on", "steps"), ("name",))
    require(job["runs-on"] == "ubuntu-latest" and isinstance(job["steps"], list) and len(job["steps"]) == 1,
            "The local probe covers one unconditional Linux step")
    step, = job["steps"]
    keys(step, ("uses", "with"), ("name",))
    require(step["uses"] == "actions/checkout@v4", "Unsupported native action")
    args = step["with"]
    keys(args, ("repository", "ref"), ("fetch-depth", "persist-credentials"))
    require(all(isinstance(value, str) for value in args.values()) and
            re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", args["repository"]) and
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", args["ref"]), "Expected literal repository and ref")
    require(args.get("fetch-depth", "1").isdecimal() and args.get("persist-credentials", "true") in ("true", "false"),
            "Unsupported checkout option")
    return args


def git(cwd, env, *args):
    return subprocess.check_output(["git", *args], cwd=cwd, env=env, stderr=subprocess.PIPE, timeout=15)


def prepare(root, repositories, env):
    for index, (name, refs) in enumerate(repositories.items()):
        require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name) and isinstance(refs, dict) and refs,
                "Invalid local repository")
        repo = root / f"remote-{index}"
        repo.mkdir()
        git(repo, env, "init", "--quiet")
        for branch, payload in refs.items():
            git(repo, env, "check-ref-format", "refs/heads/" + branch)
            git(repo, env, "symbolic-ref", "HEAD", "refs/heads/" + branch)
            (repo / "payload.txt").write_text(payload, encoding="utf-8")
            git(repo, env, "add", "payload.txt")
            git(repo, env, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--allow-empty", "--quiet", "-m", "Populate local test data")
        git(root, env, "config", "--global", "url." + repo.as_uri() + ".insteadOf", "https://github.com/" + name)


def native_action(action_dir):
    require(shutil.which("git") and shutil.which("node"), "The local checkout probe requires Git and Node.js")
    action = action_dir.resolve() / "dist/index.js"
    require(digest(action.read_bytes()) == CHECKOUT_JS, "Unexpected checkout action bundle")
    return action


def probe(workflow, action_dir, worlds):
    action = native_action(action_dir)
    args = checkout_inputs(workflow)
    require(isinstance(worlds, list) and worlds, "Missing local checkout worlds")
    results = []
    all_match = True
    wrong_bytes = False
    for world in worlds:
        keys(world, ("id", "repositories", "expectedPayload"))
        # No inherited credentials, real Git configuration, network protocols or candidate commands.
        with tempfile.TemporaryDirectory(prefix="flow-checkout-") as work:
            root = Path(work)
            workspace = root / "workspace"
            workspace.mkdir()
            env = dict(PATH=os.environ["PATH"], HOME=str(root), RUNNER_TEMP=str(root), GIT_CONFIG_NOSYSTEM="1",
                       GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0", GITHUB_WORKSPACE=str(workspace),
                       GITHUB_REPOSITORY="fixture/controller", GITHUB_EVENT_NAME="workflow_dispatch",
                       GITHUB_SERVER_URL="https://github.com", GITHUB_STATE=str(root / "state"), GITHUB_OUTPUT=str(root / "output"),
                       **{"INPUT_TOKEN": "fixture-only", "INPUT_PERSIST-CREDENTIALS": "true"})
            (root / "state").touch()
            (root / "output").touch()
            prepare(root, world["repositories"], env)
            require(args["repository"] in world["repositories"], "Export selected a repository outside the local inventory")
            env.update({"INPUT_" + k.upper(): v for k, v in args.items()})
            run = subprocess.run([shutil.which("node"), action], cwd=workspace, env=env, capture_output=True, timeout=90)
            payload = workspace / "payload.txt"
            expected = world["expectedPayload"]
            require(expected is None or isinstance(expected, str) and
                    any(expected in refs.values() for refs in world["repositories"].values()),
                    "Invalid checkout expectation")
            marker = f"A branch or tag with the name '{args['ref']}' could not be found".encode()
            if run.returncode == 0:
                require(payload.is_file() and not payload.is_symlink(), "Missing local checkout evidence")
                content = payload.read_bytes()
                require(any(content == value.encode() for value in world["repositories"][args["repository"]].values()),
                        "Unknown checkout payload")
                outcome = digest(content)
                matches = expected is not None and content == expected.encode()
                wrong_bytes |= expected is not None and not matches
            else:
                require(run.returncode == 1 and marker in run.stdout + run.stderr and not payload.exists()
                        and not payload.is_symlink() and args["ref"] not in world["repositories"][args["repository"]],
                        f"{world['id']}: unverified checkout failure")
                outcome = "missing-ref"
                matches = expected is None
            all_match &= matches
            results.append(dict(id=world["id"], outcome=outcome, actionExit=run.returncode))
    # Never score an incomplete execution as a mismatch, even if an earlier
    # world produced the wrong file.
    if wrong_bytes:
        raise CheckoutPayloadMismatch("Native checkout file bytes differ")
    expect_outcome(all_match, "Native checkout presence differs from the expected outcome")
    return dict(artifactSha256=digest(workflow), actionBundleSha256=CHECKOUT_JS, worlds=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", type=Path)
    parser.add_argument("--action-dir", required=True, type=Path, help="Local copy of actions/checkout at the documented revision")
    parser.add_argument("--worlds", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.workflow.read_bytes(), args.action_dir, loads(read(args.worlds))), indent=2))
    except (HostError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(4, f"{error}\n")
