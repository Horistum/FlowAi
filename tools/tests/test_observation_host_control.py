# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Control attestation through the same persistent event and signed export paths as task results."""
import base64
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_observation_host_parallel import ObserverJournalFixture, at, target
from authoring_host.contracts import HostError, canonical
from observation_host import journal, session


def member(name, branch, **extra):
    return dict(target(name, outer=0, inner=branch), failFastForks=["inner"], **extra)


class ObservationHostControlTests(ObserverJournalFixture, unittest.TestCase):
    def test_choice_is_mandatory_only_for_success_and_bounded_by_its_own_target(self):
        for version in (2, 3):
            with self.subTest(version=version):
                # The two inventory rows have identical capability text.
                self.open(version, [target("ordinary"), dict(target("decision"), branchCount=3)])
                self.start("ordinary", 1)
                self.reject("FINISH", invocationId="ordinary", status="SUCCEEDED", completedAt=at(2), branchIndex=0)
                self.finish("ordinary", 2)
                self.start("decision", 2)
                completed = dict(invocationId="decision", status="SUCCEEDED", completedAt=at(3))
                self.reject("FINISH", **completed)
                for bad in (-1, 3, 256, "1", True, None, []):
                    self.reject("FINISH", **completed, branchIndex=bad)
                self.reject("FINISH", **dict(completed, status="FAILED", errorId="cause", branchIndex=1))
                self.append("FINISH", **completed, branchIndex=0)
                extra = dict(resourceId="record", instanceId="unit") if version == 3 else {}
                self.reject("OBSERVATION", id="invented", kind="RESULT", status="SUCCEEDED", nodeId="decision",
                            invocationId="decision", resource=self.address, observedAt=at(3), **extra)
                rows = self.snapshot()["completedInvocations"]
                self.assertNotIn("branchIndex", rows[0])
                self.assertEqual(0, rows[1]["branchIndex"])

    def test_a_failed_choice_has_no_selected_branch(self):
        self.open(targets=[dict(target("decision"), branchCount=2)])
        self.start("decision", 1)
        self.append("FINISH", invocationId="decision", completedAt=at(3), status="FAILED", errorId="cause")
        self.assertNotIn("branchIndex", self.snapshot()["completedInvocations"][0])

    def test_invalid_or_inconsistent_control_metadata_prevents_capture(self):
        invalid = [[dict(target("decision"), branchCount=value)] for value in (0, 257, None, False, "3", [])]
        invalid += [[dict(target("work", outer=0, inner=1), failFastForks=value)]
                    for value in ([], "outer", ["unknown"], ["inner", "inner"], [None], True)]
        invalid += [[dict(target("plain"), failFastForks=["fork"])],
                    [member("left", 0), target("right", outer=0, inner=1)]]
        for rows in invalid:
            with self.subTest(targets=rows), self.assertRaises(HostError):
                self.open(targets=rows)

    def test_only_a_failure_can_cancel_never_started_work_inside_its_fail_fast_siblings(self):
        self.open(targets=[member("source", 0), member("same", 0), member("done", 1),
                           member("running", 1), member("idle", 1), member("another", 2),
                           target("outerSibling", outer=1), target("innerJoin", outer=0), target("after")])
        self.start("done", 1)
        self.finish("done", 2)
        self.start("running", 3)
        self.start("source", 3)
        self.start("another", 3)
        self.reject("FINISH", invocationId="source", status="SUCCEEDED", completedAt=at(4), cancelledNodeIds=["idle"])
        failure = dict(invocationId="source", status="FAILED", errorId="cause", completedAt=at(4))
        for bad in (None, [], "idle", [1], ["unknown"], ["idle", "idle"], ["source"], ["same"], ["done"],
                    ["running"], ["outerSibling"], ["innerJoin"], ["after"], ["idle", "same"]):
            self.reject("FINISH", **failure, cancelledNodeIds=bad)
        self.append("FINISH", **failure, cancelledNodeIds=["idle"])
        self.reject_start("idle", 5)
        self.reject("FINISH", invocationId="another", status="FAILED", errorId="other", completedAt=at(5),
                    cancelledNodeIds=["idle"])
        self.finish("another", 6)
        self.finish("running", 7)
        self.append("CLOSE", status="FAILED", errorId="cause", completedAt=at(7))
        self.assertEqual(["done", "source", "another", "running"],
                         [invocation["id"] for invocation in self.snapshot()["completedInvocations"]])

    def test_reopening_cannot_start_cancelled_work_and_signed_history_never_fabricates_a_completion(self):
        for version in (2, 3):
            with self.subTest(version=version):
                self.open(version, [dict(target("decision"), branchCount=256), member("failed", 0),
                                    member("idle", 1), member("gate", 1, capability="APPROVE"),
                                    member("skipped", 1, branchCount=2)])
                self.start("decision", 1)
                self.append("FINISH", invocationId="decision", completedAt=at(2), status="SUCCEEDED", branchIndex=255)
                self.start("failed", 3)
                cancelled = ["idle", "gate", "skipped"]
                self.append("FINISH", invocationId="failed", completedAt=at(4), status="FAILED",
                            errorId="broken", cancelledNodeIds=cancelled)
                for node in cancelled:
                    self.reject_start(node, 5)
                self.append("CLOSE", status="FAILED", completedAt=at(5), errorId="broken")
                exported = self.signed_execution(version)
                self.assertEqual("FAILED", exported["status"])
                self.assertEqual("broken", exported["errorId"])
                self.assertEqual(self.snapshot()["completedInvocations"], exported["invocations"])
                decision, failed = exported["invocations"]
                self.assertEqual(255, decision["branchIndex"])
                self.assertEqual(cancelled, failed["cancelledNodeIds"])

    def signed_execution(self, version):
        root = self.directory.parent
        key = root / "observer.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True, capture_output=True)
        public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"])
        grant = dict(keyId="observer", publicKey=base64.b64encode(public).decode(), scopes=["archive"],
                     resourceTypes=["sheet"], kinds=["RESULT"], workflows=["main"])
        trust = canonical(dict(formatVersion=version, grants=[grant]))
        metadata = journal.snapshot(self.directory, self.tip)["_metadata"]

        def reviewer(cli, kind, pending, observations):
            self.assertTrue(observations)
            (pending / "review").mkdir()
            return metadata["review"], 3

        with patch.object(session, "fingerprint", return_value="f" * 64), patch.object(session, "_review", side_effect=reviewer):
            result = session.export(self.directory, self.tip, "/compiler", trust, key, "observer", root / "out")
        bundle = json.loads((Path(result["directory"]) / "observations.json").read_bytes())
        self.assertEqual([], bundle["observations"])
        envelope = bundle["execution"]
        payload = base64.b64decode(envelope["payload"])
        domain = f"Horistum operation run observation\0v{version}\0".encode()
        message = domain + len(b"observer").to_bytes(4, "big") + b"observer" + payload
        (root / "message").write_bytes(message)
        (root / "signature").write_bytes(base64.b64decode(envelope["signature"]))
        (root / "public.der").write_bytes(public)
        subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(root / "public.der"), "-keyform", "DER",
                        "-rawin", "-in", str(root / "message"), "-sigfile", str(root / "signature")],
                       capture_output=True, check=True)
        return json.loads(payload)
