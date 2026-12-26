# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise the isolated custody CLI with temporary synthetic ZIPs and disposable keys."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO = "Horistum/FlowAi"
SECRET = "FLOW_AUTHORING_REPLAY_KEY"


def pack(entries):
    with io.BytesIO() as raw:
        with zipfile.ZipFile(raw, "w") as archive:
            for name, value in entries.items():
                archive.writestr(name, value)
        return raw.getvalue()


class ArchiveCustodyTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.entry = self.root / "tools/authoring_vault.py"
        self.entry.parent.mkdir()
        shutil.copyfile(Path(__file__).resolve().parents[1] / self.entry.name, self.entry)
        self.records = self.root / ".flow-agent/evidence"
        self.records.mkdir(parents=True)
        self.sealed = self.records / "sealed"
        self.file = self.sealed / "101.enc"
        self.output = self.root / "archive.zip"
        self.bundle = self.root / "export.zip"
        self.archives = {str(n): pack({"synthetic": f"TEST PAYLOAD {n}"}) for n in (101, 102)}
        self.rows = [dict(artifact=int(i), run=int(i) + 10, file=i + ".zip", sha256=hashlib.sha256(raw).hexdigest())
                     for i, raw in self.archives.items()]
        self.registry = dict(formatVersion=1, archives=[dict(id=str(r["artifact"]), sha256=r["sha256"])
                                                       for r in self.rows])
        self.origin = dict(formatVersion=1, repository=REPO,
                           archives=[dict(id=i, run=str(int(i) + 10), size=len(raw)) for i, raw in self.archives.items()])
        self.metadata()
        self.export()
        self.job = dict(suite="archive", index="101", digest=self.rows[0]["sha256"])
        self.env = dict(PATH=os.defpath, GITHUB_EVENT_NAME="pull_request", GITHUB_REPOSITORY=REPO,
                        GITHUB_EVENT_PATH=str(self.root / "event"), GITHUB_OUTPUT=str(self.root / "output"),
                        PRIOR_STATUS="archive-missing", JOB_SPEC=json.dumps(self.job), RUNNER_TEMP=str(self.root),
                        FLOW_AUTHORING_REPLAY_KEY=os.urandom(32).hex())
        self.event()

    def metadata(self):
        (self.records / "authoring-replays.json").write_text(json.dumps(self.registry))
        (self.records / "archive-origins.json").write_text(json.dumps(self.origin))

    def event(self, head=REPO, base=REPO, dispatch=False):
        data = {"repository": {"full_name": REPO}}
        if not dispatch:
            data["pull_request"] = {key: {"repo": {"full_name": repo}} for key, repo in (("base", base), ("head", head))}
        (self.root / "event").write_text(json.dumps(data))

    def export(self, rows=None, repo=REPO):
        entries = {i + ".zip": raw for i, raw in self.archives.items()}
        entries["manifest.json"] = json.dumps(dict(repository=repo, artifacts=self.rows if rows is None else rows))
        self.bundle.write_bytes(pack(entries))

    def call(self, *args, fail=False, **env):
        result = subprocess.run([sys.executable, "-I", str(self.entry), *args], env=self.env | env,
                                cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(fail, result.returncode != 0)
        self.assertEqual(b"", result.stdout)
        if fail:
            self.assertEqual(b"Archive sealing failed. Check custody metadata, key and destination.\n", result.stderr)
        else:
            self.assertEqual(b"", result.stderr)

    def restore(self, expected="archive-recovery", **env):
        dest = Path(self.env["GITHUB_OUTPUT"])
        dest.unlink(missing_ok=True)
        self.call("restore", **env)
        self.assertEqual(f"status={expected}\n", dest.read_text())
        self.assertEqual(expected == "ready", self.output.exists())

    def test_round_trip_only_the_selected_original_and_preserve_unavailability(self):
        self.restore("archive-missing")
        self.call("seal", self.bundle)
        self.assertEqual(["101.enc", "102.enc"], sorted(p.name for p in self.sealed.iterdir()))
        before = self.file.read_bytes()
        self.assertEqual(before, base64.b64encode(base64.b64decode(before[:-1], validate=True)) + b"\n")
        self.assertNotIn(b"TEST PAYLOAD", base64.b64decode(before))
        self.call("seal", self.bundle, fail=True)
        self.assertEqual(before, self.file.read_bytes())
        self.restore("archive-expired", PRIOR_STATUS="archive-expired", FLOW_AUTHORING_REPLAY_KEY="")
        self.restore("ready")
        self.assertEqual(self.archives["101"], self.output.read_bytes())
        self.assertEqual(0o600, stat.S_IMODE(self.output.stat().st_mode))
        self.output.unlink()
        self.event(dispatch=True)
        second = dict(self.job, index="102", digest=self.rows[1]["sha256"])
        self.restore("ready", PRIOR_STATUS="archive-expired", GITHUB_EVENT_NAME="workflow_dispatch",
                     JOB_SPEC=json.dumps(second))
        self.assertEqual(self.archives["102"], self.output.read_bytes())

    def test_partial_or_misidentified_export_cannot_publish_any_ciphertext(self):
        self.export(repo="other/project")
        self.call("seal", self.bundle, fail=True)
        for last in (None, self.rows[0], dict(self.rows[1], run=999), dict(self.rows[1], artifact=True),
                     dict(self.rows[1], sha256="f" * 64), dict(self.rows[1], file="101.zip")):
            self.export([self.rows[0], last] if last else [self.rows[0]])
            self.call("seal", self.bundle, fail=True)
            self.assertFalse(self.sealed.exists())

    def test_foreign_events_jobs_and_existing_destinations_cannot_receive_bytes(self):
        self.call("seal", self.bundle)
        for prior in ("ready", "archive-identity", "archive-origin", "archive-service", "batch-integrity", ""):
            self.restore(PRIOR_STATUS=prior)
        for change in (dict(index="999"), dict(digest="a" * 64), dict(suite="repeat"), dict(extra=True)):
            self.restore(JOB_SPEC=json.dumps(self.job | change))
        self.restore(GITHUB_REPOSITORY="other/project")
        self.restore(GITHUB_EVENT_NAME="pull_request_target")
        self.event(head="fork/FlowAi")
        self.restore()
        self.event(base="fork/FlowAi")
        self.restore()
        self.event()
        self.output.write_bytes(b"existing")
        self.call("restore")
        self.assertEqual("status=archive-recovery\n", Path(self.env["GITHUB_OUTPUT"]).read_text().splitlines(True)[-1])
        self.assertEqual(b"existing", self.output.read_bytes())

    def test_wrong_key_swapped_archives_invalid_encoding_and_changed_run_fail_closed(self):
        self.call("seal", self.bundle)
        self.restore(FLOW_AUTHORING_REPLAY_KEY="invalid")
        self.restore(FLOW_AUTHORING_REPLAY_KEY=os.urandom(32).hex())
        encoded = self.file.read_bytes()
        swapped = (self.sealed / "102.enc").read_bytes()
        raw = base64.b64decode(encoded)
        for bad in (swapped, encoded[:-1], encoded + b"\n", encoded[:-1] + b" ", b"x" * len(encoded),
                    base64.b64encode(raw[:-1] + bytes([raw[-1] ^ 1])) + b"\n"):
            self.file.write_bytes(bad)
            self.restore()
        self.file.write_bytes(encoded)
        self.origin["archives"][0]["run"] = "999"
        self.metadata()
        self.restore()

    def test_even_an_authenticated_envelope_must_contain_the_exact_registered_bytes(self):
        self.call("seal", self.bundle)
        origin = dict(self.origin["archives"][0], repository=REPO, formatVersion=1, purpose="authoring-archive",
                      sha256=self.job["digest"])
        nonce = os.urandom(12)
        raw = self.archives["102"]
        frame = AESGCM(bytes.fromhex(self.env[SECRET])).encrypt(
            nonce, raw, json.dumps(origin, sort_keys=True, separators=(",", ":")).encode())
        self.file.write_bytes(base64.b64encode(nonce + frame) + b"\n")
        self.restore()
