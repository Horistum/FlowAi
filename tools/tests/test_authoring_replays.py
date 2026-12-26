# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""A matching pair of live API responses must still agree with the registered origin."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import authoring_replays as replay


class RegisteredArchiveTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        records = self.root / ".flow-agent/evidence"
        records.mkdir(parents=True)
        self.registry = records / "authoring-replays.json"
        self.repo = "Horistum/FlowAi"
        self.payload = b"synthetic evidence"
        self.checksum = replay.digest(self.payload)
        self.registry.write_text(json.dumps(dict(formatVersion=1, python="3.12", generatorSha256="a" * 64,
                                                 archives=[dict(id="19", sha256=self.checksum)], batches=[])))
        origins = dict(formatVersion=1, repository=self.repo,
                       archives=[dict(id="19", run="20", size=len(self.payload))])
        (records / "archive-origins.json").write_text(json.dumps(origins))
        (self.root / "event").write_text("{}")

    def prepare(self, *, expired, run=20, extra_bytes=0):
        artifact = dict(id=19, name="live-heldout-1", size_in_bytes=len(self.payload) + extra_bytes, expired=expired,
                        digest="sha256:" + self.checksum, workflow_run={"id": run})
        source = dict(id=run, path=".github/workflows/live-goal-authoring.yml", head_repository={"full_name": self.repo})
        output = self.root / "output"
        output.write_text("")
        env = dict(GITHUB_REPOSITORY=self.repo, GITHUB_EVENT_PATH=str(self.root / "event"),
                   GITHUB_OUTPUT=str(output), RUNNER_TEMP=str(self.root),
                   JOB_SPEC=json.dumps(dict(suite="archive", index="19", digest=self.checksum)))

        def download(command, *, stdout, **kwargs):
            self.assertEqual(["gh", "api", f"repos/{self.repo}/actions/artifacts/19/zip"], command)
            stdout.write(self.payload)
            return SimpleNamespace(returncode=0)

        with patch.object(replay, "ROOT", self.root), patch.object(replay, "REGISTRY", self.registry), \
                patch.dict(os.environ, env, clear=True), patch.object(sys, "argv", ["replay", "prepare"]), \
                patch.object(replay, "api", side_effect=[artifact, source]), \
                patch.object(replay.subprocess, "run", side_effect=download) as fetch:
            replay.main()
        return output.read_text(), fetch.call_count

    def test_self_consistent_foreign_run_cannot_trigger_recovery_or_download(self):
        for expired in (True, False):
            with self.subTest(expired=expired):
                self.assertEqual(("status=archive-origin\n", 0), self.prepare(expired=expired, run=21))

    def test_in_range_size_mismatch_cannot_trigger_recovery_or_download(self):
        for expired in (True, False):
            with self.subTest(expired=expired):
                self.assertEqual(("status=archive-identity\n", 0), self.prepare(expired=expired, extra_bytes=1))

    def test_matching_metadata_retains_expiry_and_exact_byte_download(self):
        self.assertEqual(("status=archive-expired\n", 0), self.prepare(expired=True))
        self.assertFalse((self.root / "archive.zip").exists())
        self.assertEqual(("status=ready\n", 1), self.prepare(expired=False))
        self.assertEqual(self.payload, (self.root / "archive.zip").read_bytes())
