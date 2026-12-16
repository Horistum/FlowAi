# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from authoring_host import release_reference
from authoring_host.contracts import HostError

spec = importlib.util.spec_from_file_location("release_driver", release_reference.KIT / "release.py")
driver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(driver)
GOAL = ("Give me an AKS release pipeline. Reuse an existing cluster, sign the SBOM, "
        "and roll out only after a human approves the canary results.")


class ReleaseReferenceTests(unittest.TestCase):
    def test_require_complete_scope_and_explicit_target_choice(self):
        for goal in (GOAL, "Create a release pipeline for an existing AKS cluster. Sign the SBOM and "
                     "require human approval of the canary results before promotion.", "Prepare an Azure Kubernetes Service deployment pipeline; sign its software bill of materials; "
                     "use the existing cluster and require manual approval of the canary results before promotion."):
            self.assertTrue(release_reference.covers({"userText": goal}))
        for goal in (GOAL + " Also delete the namespace.", GOAL.replace("existing", "new"),
                     GOAL.replace("sign the SBOM", "do not sign the SBOM"), GOAL.replace("only after", "before"),
                     GOAL.replace("release pipeline", "Tekton release pipeline")):
            self.assertFalse(release_reference.covers({"userText": goal}))
        self.assertTrue(release_reference.covers({"userText": GOAL, "context": {"target": "jenkins"}}))
        for context in ({"target": "github-actions"}, {"target": "jenkins", "environment": "prod"}):
            self.assertFalse(release_reference.covers({"userText": GOAL, "context": context}))
        with tempfile.TemporaryDirectory() as work:
            folder, out = Path(work) / "session", Path(work) / "release"
            release_reference.offer(folder, json.dumps({"userText": GOAL}).encode())
            with self.assertRaises(HostError):
                release_reference.materialize(folder, "tekton", out)
            release_reference.materialize(folder, "jenkins", out)
            (out / "Jenkinsfile").write_text("operator edit")
            with self.assertRaises(FileExistsError):
                release_reference.materialize(folder, "jenkins", out)
            self.assertEqual((out / "Jenkinsfile").read_text(), "operator edit")
            (folder / "request.json").write_text(json.dumps({"userText": GOAL + " Delete the cluster."}))
            with self.assertRaises(HostError):
                release_reference.materialize(folder, "jenkins", Path(work) / "second")

    def test_signing_requires_exact_image_subject_and_matching_trusted_key(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            shutil.copyfile(release_reference.KIT / "release.example.json", root / "release.json")
            config = json.loads((root / "release.json").read_text())
            config["image"] = "bank.azurecr.io/pay/api@sha256:" + "d" * 64
            (root / "release.json").write_text(json.dumps(config))
            subject = {"name": "bank.azurecr.io/pay/api", "digest": {"sha256": "d" * 64}}
            doc = {"_type": "https://in-toto.io/Statement/v1", "subject": [subject],
                   "predicateType": "https://cyclonedx.org/bom", "predicate": {"bomFormat": "CycloneDX", "specVersion": "1.5",
                   "components": [{"type": "application", "name": "payments"}]}}
            sbom = root / "sbom.intoto.json"
            sbom.write_text(json.dumps(doc))
            for name in ("trusted", "untrusted"):
                subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                                "-out", root / name], check=True)
            public = root / "public"
            subprocess.run(["openssl", "pkey", "-in", root / "trusted", "-pubout", "-out", public], check=True)

            def phase(name, private="trusted"):
                return subprocess.run([sys.executable, release_reference.KIT / "release.py", name], cwd=root,
                                      env=dict(os.environ, SBOM_SIGNING_KEY=str(root / private), SBOM_PUBLIC_KEY=str(public)),
                                      capture_output=True, text=True)

            self.assertEqual(phase("sign").returncode, 0)
            sbom.write_text(sbom.read_text() + "\n")
            self.assertIn("SBOM signature does not verify", phase("prepare").stderr)
            self.assertIn("SBOM signature does not verify", phase("sign", "untrusted").stderr)
            sbom.write_text('{"subject":[],' + json.dumps(doc)[1:])
            self.assertIn("Duplicate JSON field", phase("sign").stderr)
            doc["predicate"]["components"] = []
            sbom.write_text(json.dumps(doc))
            self.assertIn("missing components", phase("sign").stderr)
            subject["digest"]["sha256"] = "b" * 64
            sbom.write_text(json.dumps(doc))
            self.assertIn("subject differs", phase("sign").stderr)

    def test_stale_report_is_rejected_before_access_to_workloads(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as work, patch.object(driver, "RECEIPT", Path(work) / "report"):
            driver.RECEIPT.write_text('{"substituted":true}')
            with self.assertRaisesRegex(driver.ReleaseError, "Approval does not identify"):
                driver.promote(None, {}, "a" * 64, "reviewer")
