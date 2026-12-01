"""Export a reviewed build ticket for comparison with the native workspace jobs in CI."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def export(root, author, output):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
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
        subprocess.run([author, "export", "--proposal", candidate, "--out", output], cwd=work, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("author", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(Path(__file__).resolve().parents[1], args.author.resolve(), args.output.resolve())
