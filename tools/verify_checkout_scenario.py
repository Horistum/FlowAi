# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Re-export a recorded model candidate and challenge its observable checkout behavior."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

import yaml
from authoring_host.contracts import HostError, canonical, loads, read, require
from evaluate_goal_scenarios import cases
from authoring_host.transport import read_capability_catalog
from probe_checkout_output import probe


def verify(author, action_dir):
    fixtures = Path(__file__).resolve().parents[1] / "conformance/goal-scenarios"
    catalog = {r["capability"] for r in read_capability_catalog([str(author.with_name("flow-core"))], 120)}
    registered = cases(loads(read(fixtures / "portfolio.json")), catalog)
    _, contract, target, fixture, _ = next(trial for trial in registered if trial[0] == "checkout-1")
    worlds = loads(read(fixtures / fixture))
    with tempfile.TemporaryDirectory(prefix="exported-checkout-") as work:
        root = Path(work)
        criteria = root / "scorecard.json"
        criteria.write_bytes(canonical(contract))
        subprocess.run([author, "export", "--proposal", fixtures / "checkout.capture.json", "--requirements", criteria,
                        "--target", target, "--out", root / "export"], check=True, timeout=120)
        actual = (root / "export/github-actions.yml").read_bytes()
        observations = probe(actual, action_dir, worlds)
        for option, substitute in (("repository", "orchard-lab/sensors-archive"), ("ref", "main")):
            mutant = yaml.load(actual, Loader=yaml.BaseLoader)
            job, = mutant["jobs"].values()
            job["steps"][0]["with"][option] = substitute
            try:
                probe(yaml.safe_dump(mutant).encode(), action_dir, worlds)
            except HostError as error:
                # The mutant must reach the native action and fail the independent output oracle.
                require("file bytes differ" in str(error), f"The {option} mutant did not reach the output check")
            else:
                raise AssertionError(f"Undetected checkout {option} substitution")
        print(json.dumps(observations, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", type=Path, required=True)
    parser.add_argument("--action-dir", type=Path, required=True)
    args = parser.parse_args()
    verify(args.author.resolve(), args.action_dir.resolve())
