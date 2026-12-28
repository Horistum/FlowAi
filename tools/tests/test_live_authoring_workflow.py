# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Run the workflow's build and restore scripts on an isolated local checkout."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/live-goal-authoring.yml"


class LiveWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow = yaml.load(WORKFLOW.read_text(), Loader=yaml.BaseLoader)
        cls.jobs = cls.workflow["jobs"]

    def test_only_live_label_lifecycle_can_displace_active_pr_work(self):
        events = self.workflow["on"]["pull_request"]["types"]
        self.assertEqual(set(events), {"labeled", "unlabeled", "synchronize", "reopened",
                                       "ready_for_review", "converted_to_draft", "closed"})
        concurrency = self.workflow["concurrency"]
        self.assertEqual("true", concurrency["cancel-in-progress"])
        group = " ".join(concurrency["group"].split())
        self.assertIn("github.event.pull_request.number || github.ref", group)
        self.assertIn("github.event.label.name != 'live-authoring' && format('ignore-{0}', github.run_id)", group)
        self.assertNotIn("concurrency", self.jobs["measure"])
        active = self.jobs["select"]["if"]
        self.assertIn("github.event.pull_request.state == 'open'", active)
        self.assertIn("!github.event.pull_request.draft", active)
        self.assertIn("contains(github.event.pull_request.labels.*.name, 'live-authoring')", active)
        self.assertIn("github.event.action != 'unlabeled'", active)
        self.assertIn("github.event.action != 'labeled' || github.event.label.name == 'live-authoring'", active)

    def test_all_workers_use_the_same_distribution_and_both_verdicts_wait_for_the_matrix(self):
        compiler, measure, assess = (self.jobs[k] for k in ("compiler", "measure", "assess"))
        checks = [step["run"] for step in self.jobs["select"]["steps"] if "flow_dev.py" in step.get("run", "")]
        self.assertEqual(1, len(checks))
        self.assertIn("tools/flow_dev.py check evaluation", checks[0])
        self.assertEqual("select", compiler["needs"])
        self.assertEqual(["select", "compiler"], measure["needs"])
        self.assertEqual(compiler["env"]["HEAD_SHA"], measure["env"]["HEAD_SHA"])
        self.assertEqual("${{ fromJSON(needs.select.outputs.workers) }}", measure["strategy"]["max-parallel"])
        self.assertEqual("false", measure["strategy"]["fail-fast"])
        self.assertEqual(["select", "measure"], assess["needs"])
        self.assertEqual(["coverage", "quality"], assess["strategy"]["matrix"]["check"])
        self.assertEqual("${{ needs.select.outputs.suites }}", assess["steps"][-1]["env"]["SELECTED"])
        self.assertNotIn("gradlew", str(measure))
        self.assertEqual(1, WORKFLOW.read_text().count(":flow-cli:installDist"))
        upload = compiler["steps"][-1]["with"]
        steps = measure["steps"]
        download = next(step for step in steps if "download-artifact" in step.get("uses", ""))
        self.assertEqual(upload["name"], download["with"]["name"])
        self.assertIn("env.HEAD_SHA", upload["name"])
        self.assertNotIn("run-id", download["with"])
        self.assertLess(next(i for i, step in enumerate(steps) if step.get("id") == "recovery"),
                        steps.index(download))
        restore = steps[steps.index(download) + 1]
        self.assertEqual("${{ needs.compiler.outputs.digest }}", restore["env"]["EXPECTED_DIGEST"])
        self.assertEqual("${{ steps.package.outputs.digest }}", compiler["outputs"]["digest"])

    def test_package_round_trip_preserves_launchers_and_rejects_stale_or_corrupt_inputs(self):
        build = next(s["run"] for s in self.jobs["compiler"]["steps"] if s.get("id") == "package")
        restore = next(s["run"] for s in self.jobs["measure"]["steps"] if "EXPECTED_DIGEST" in s.get("env", {}))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            temp = root / "temp"
            (temp / "compiler").mkdir(parents=True)
            output = temp / "output"
            subprocess.run(["git", "init", "--quiet", str(root)], check=True)
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=ci@localhost",
                            "commit", "--quiet", "--allow-empty", "-m", "temporary"], cwd=root, check=True)
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            wrapper = root / "gradlew"
            wrapper.write_text("""#!/bin/sh
set -eu
test "$*" = "--no-daemon :flow-cli:installDist"
dir=flow-cli/build/install/flow-core/bin
mkdir -p "$dir"
for tool in flow-core flow-author; do
    printf '#!/bin/sh\\necho installed\\n' > "$dir/$tool"
    chmod +x "$dir/$tool"
done
""")
            wrapper.chmod(0o755)
            install = root / "flow-cli/build/install/flow-core"

            def execute(script, **values):
                env = dict(PATH=os.environ["PATH"], HEAD_SHA=head, RUNNER_TEMP=str(temp), GITHUB_OUTPUT=str(output))
                return subprocess.run(["bash", "-c", script], cwd=root, env=env | values,
                                      capture_output=True, text=True, timeout=10)

            self.assertNotEqual(0, execute(build, HEAD_SHA="0" * 40).returncode)
            self.assertFalse(output.exists())
            result = execute(build)
            self.assertEqual(0, result.returncode, result.stderr)
            digest = output.read_text().strip().removeprefix("digest=")
            self.assertRegex(digest, r"^[a-f0-9]{64}$")
            bundle = temp / "compiler/authoring-cli.tar"
            (temp / bundle.name).rename(bundle)
            self.assertNotEqual(0, execute(restore, EXPECTED_DIGEST=digest).returncode)
            shutil.rmtree(install)
            for changed in ({"HEAD_SHA": "1" * 40}, {"EXPECTED_DIGEST": ""}, {"EXPECTED_DIGEST": "a" * 64}):
                failure = execute(restore, **({"EXPECTED_DIGEST": digest} | changed))
                self.assertNotEqual(0, failure.returncode)
                self.assertFalse(install.exists())
            result = execute(restore, EXPECTED_DIGEST=digest)
            self.assertEqual(0, result.returncode, result.stderr)
            for tool in ("flow-core", "flow-author"):
                self.assertEqual("installed", subprocess.check_output([install / "bin" / tool], text=True).strip())
            shutil.rmtree(install)
            with bundle.open("ab") as stream:
                stream.write(b"changed")
            self.assertNotEqual(0, execute(restore, EXPECTED_DIGEST=digest).returncode)
            self.assertFalse(install.exists())
