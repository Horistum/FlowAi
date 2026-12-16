# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Export a reviewed build ticket for comparison with the native workspace jobs in CI."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def export(root, author, output, revision):
    url = "https://github.com/Horistum/FlowAi.git"
    context = "conformance/fixtures/workspace-bytes"
    image = "flow-workspace:consumer1"
    goal = (f"Our build job needs a GitHub Actions workflow. Use {url} at ref {revision}. "
            f"Build {image} using ./{context} as the build context. Keep the image local.")
    # Use a caller-supplied proposal as in the offline export command. The independent
    # native runner envelope fixes the expected ref, workspace bytes, build context and tag.
    proposal = json.loads((root / "examples/proposals/accepted.json").read_text())
    proposal["request"]["userText"] = goal
    intent = proposal["response"]["normalizedIntent"]
    del intent["inputs"]
    checkout, build = intent["workflows"][0]["steps"]
    checkout["params"].update(url=url, branch=revision)
    build["params"].update(image=image, path="./" + context)
    with tempfile.TemporaryDirectory() as work:
        candidate = Path(work) / "proposal.json"
        candidate.write_text(json.dumps(proposal))
        subprocess.run([author, "export", "--proposal", candidate, "--out", output], cwd=work, check=True, timeout=180)


def compile_workspace(root, envelope, evidence, revision):
    """Use the same installed export and comparison for the native run and independent replay."""
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if actual != revision:
        raise ValueError("The workspace source revision differs from the checked-out compiler.")
    author = root / "flow-cli/build/install/flow-core/bin/flow-author"
    with tempfile.TemporaryDirectory(prefix="flow-workspace-ticket-") as work:
        ticket = Path(work) / "export"
        export(root, author, ticket, revision)
        subprocess.run(["java", "-cp", str(root / "flow-conformance-kit/build/install/flow-conformance/lib/*"),
                        "org.flowlang.conformance.GitHubWorkspaceCompositionCli", root, envelope, evidence, revision,
                        ticket / "github-actions.yml"], cwd=root, check=True, timeout=180)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("envelope", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("revision")
    args = parser.parse_args()
    compile_workspace(Path(__file__).resolve().parents[1], args.envelope.resolve(), args.evidence.resolve(), args.revision)
