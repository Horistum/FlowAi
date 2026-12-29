# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Observer admission depends only on the captured compiler target inventory."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import observe
from authoring_host.contracts import HostError, canonical, digest
from observation_host import deployment, journal, session


def at(second):
    return f"2020-01-01T00:00:{second:02d}Z"


def target(name, **path):
    row = dict(nodeId=name, capability="VERIFY")
    if path:
        row["parallelPath"] = path
    return row


class ObserverJournalFixture:
    def open(self, version=2, targets=None):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name) / "journal"
        self.protocol = version - 1
        self.address = dict(scope="archive", type="sheet", key="catalogue")
        resource = (dict(id="record", identity=self.address) if version == 2 else
                    dict(id="record", allocation=dict(scope="archive", type="sheet")))
        requirements = canonical(dict(formatVersion=version, graphDigest="a" * 64, runId="run", challenge="b" * 32,
                                      startedAt=at(0), execution=dict(workflow="main"), resources=[resource]))
        targets = targets or [
            target("before"), target("left", outer=0, inner=0), target("right", outer=0, inner=1),
            target("innerJoin", outer=0), target("other", outer=1), target("otherNext", outer=1), target("after")
        ]
        review = dict(formatVersion=version, graphDigest="a" * 64, runId="run", state="UNRESOLVED",
                      executionAuthorized=False, requirementsSource=dict(sha256=digest(requirements)),
                      results=[dict(id="check", nodeId=targets[0]["nodeId"], resource=self.address)],
                      execution=dict(invocationTargets=targets))
        self.tip = journal._create(self.directory, "intent", b"{}", requirements, canonical(review), "f" * 64)

    def event(self, event_kind, **data):
        capture = b"" if event_kind == "START" else b"captured"
        name = f"transaction-{self.tip['sequence'] + 1}"
        return canonical(journal.event_for(self.tip, name, event_kind, data, capture, self.protocol)), capture

    def append(self, event_kind, **data):
        self.tip = journal.append(self.directory, *self.event(event_kind, **data))

    def reject(self, event_kind, **data):
        with self.assertRaises(HostError):
            self.append(event_kind, **data)
        journal.snapshot(self.directory, self.tip)  # Rejection must preserve the caller's checkpoint.

    def start(self, node, second):
        self.append("START", nodeId=node, invocationId=node, startedAt=at(second), attempt=1)

    def reject_start(self, node, second, **extra):
        self.reject("START", nodeId=node, invocationId=f"rejected-{node}", startedAt=at(second), attempt=1, **extra)

    def finish(self, node, second):
        self.append("FINISH", invocationId=node, completedAt=at(second), status="SUCCEEDED")

    def snapshot(self):
        return journal.public_snapshot(journal.snapshot(self.directory, self.tip))


class ObservationHostParallelTests(ObserverJournalFixture, unittest.TestCase):
    def test_native_flow_bytes_and_source_kind_survive_cli_init_replay_and_export(self):
        self.open(targets=[target("left", fork=0), target("right", fork=1)])
        metadata = journal.snapshot(self.directory, self.tip)["_metadata"]
        root = self.directory.parent
        native = root / "native"
        source = root / "original.flow"
        requirements = root / "requirements.json"
        raw = ('version "1.0"\r\nflow "main" { steps { parallel {\r\n'
               '  branch "levá" { approve manual { message: "Žluťoučký" } }\r\n'
               '  branch "pravá" { approve manual { message: "Kůň" } }\r\n'
               '} } }\r\n').encode("utf-8")
        source.write_bytes(raw)
        requirements.write_bytes(metadata["requirements"])

        def compiler(args, *_):
            self.assertEqual("flow", args[args.index("--source-kind") + 1])
            self.assertNotIn("--contracts", args)
            self.assertEqual(raw, Path(args[2]).read_bytes())
            output = Path(args[args.index("--out") + 1])
            output.mkdir()
            (output / "operation-outcome-review.json").write_bytes(metadata["review"])
            return {"failure": None, "returncode": 3}

        out = StringIO()
        with patch.object(session, "fingerprint", return_value="f" * 64), patch.object(session, "invoke", side_effect=compiler) as invoke:
            with redirect_stdout(out):
                result = observe.main(["init", "--source-kind", "flow", "--source", str(source),
                                       "--requirements", str(requirements), "--cli", "/compiler", "--journal", str(native)])
            self.assertEqual(0, result)
            source.unlink()
            tip = json.loads(out.getvalue())
            reopened = journal.snapshot(native, tip)
            binding = json.loads(reopened["_metadata"]["binding"])
            self.assertEqual("flow", binding["sourceKind"])
            self.assertEqual(digest(raw), binding["sourceSha256"])
            self.assertEqual(raw, reopened["_metadata"]["source"])
            # An open, empty run has no claims or execution to sign.
            with patch.object(session, "Signer") as signer:
                status = session.export(native, tip, "/compiler", b"{}", "key", "observer", root / "export")
                signer.return_value.sign.assert_not_called()
            self.assertEqual(2, invoke.call_count)
            self.assertEqual(raw, (Path(status["directory"]) / "source.input").read_bytes())

    def test_external_inventory_is_bound_by_content_during_init_and_witnessed_export(self):
        self.open()
        metadata = journal.snapshot(self.directory, self.tip)["_metadata"]
        root = self.directory.parent
        compiler = root / "bin" / "compiler"
        compiler.parent.mkdir()
        compiler.write_bytes(b"fixture launcher")
        # A legacy compiler fingerprint is unchanged when no external contracts are selected.
        self.assertEqual(session.compiler_fingerprint({"compiler": {"argv": [str(compiler)]}}),
                         session.fingerprint(compiler))
        contracts = root / "private-contract-path"
        shutil.copytree(TOOLS.parent / "schemas", contracts / "schemas")
        (contracts / "modules").mkdir()
        descriptor = contracts / "modules" / "custom.yml"
        descriptor.write_bytes(b"kind: FlowModule\nname: workshop\n")
        replica = root / "moved-contract-path"
        shutil.copytree(contracts, replica)
        moved = replica / "modules" / descriptor.name
        initial = descriptor.read_bytes()
        original = session.fingerprint(compiler, contracts)
        self.assertNotEqual(original, session.fingerprint(compiler))
        self.assertEqual(original, session.fingerprint(compiler, replica))
        native = root / "native"
        source, requirements = root / "source.flow", root / "requirements.json"
        source.write_bytes(b'version "1.0"\n')
        requirements.write_bytes(metadata["requirements"])
        change_during_review = False

        def assess(args, *_):
            folder = Path(args[args.index("--contracts") + 1])
            self.assertEqual(replica if "--observations" in args else contracts, folder)
            output = Path(args[args.index("--out") + 1])
            output.mkdir()
            (output / "operation-outcome-review.json").write_bytes(metadata["review"])
            if change_during_review:
                (folder / "modules" / descriptor.name).write_bytes(initial + b"# changed")
            return {"failure": None, "returncode": 3}

        with patch.object(session, "invoke", side_effect=assess) as invoke, patch.object(session, "Signer"):
            out = StringIO()
            with redirect_stdout(out):
                result = observe.main(["init", "--source-kind", "flow", "--source", str(source),
                                       "--requirements", str(requirements), "--cli", str(compiler),
                                       "--journal", str(native), "--contracts", str(contracts)])
            self.assertEqual(0, result)
            tip = json.loads(out.getvalue())
            captured = journal.snapshot(native, tip)["_metadata"]
            self.assertEqual(original, json.loads(captured["binding"])["compilerFingerprint"])
            self.assertNotIn(os.fsencode(contracts), (native / "journal.sqlite3").read_bytes())

            def export(output, inventory):
                return session.export(native, tip, compiler, b"{}", "key", "observer", root / output, contracts=inventory)

            moved.write_bytes(initial + b"# changed")
            for inventory in (None, replica):
                with self.assertRaises(HostError):
                    export("wrong", inventory)
                self.assertFalse((root / "wrong").exists())
            self.assertEqual(1, invoke.call_count)
            moved.write_bytes(initial)
            checkpoint, trust = root / "receipt", root / "trust"
            checkpoint.write_bytes(canonical(tip))
            trust.write_bytes(b"{}")
            with patch.object(deployment.channel, "call", return_value=tip), redirect_stdout(StringIO()):
                result = observe.main(["export", "--journal", str(native), "--cli", str(compiler),
                                       "--contracts", str(replica), "--witness-socket", "witness",
                                       "--checkpoint", str(checkpoint), "--trust", str(trust),
                                       "--private-key", "key", "--key-id", "observer", "--out", str(root / "ok")])
            self.assertEqual(3, result)  # Pending assessment of an explicitly open run.
            self.assertTrue((root / "ok/evidence/manifest.json").is_file())
            change_during_review = True
            with self.assertRaises(HostError):
                export("drift", replica)
            self.assertFalse((root / "drift/evidence").exists())
            with self.assertRaises(HostError):
                session.initialize(root / "invalid", compiler, "flow", source.read_bytes(),
                                   metadata["requirements"], contracts=contracts)
            self.assertFalse((root / "invalid").exists())

    def test_only_siblings_may_overlap_and_joins_wait_for_the_latest_completion(self):
        for version in (2, 3):
            with self.subTest(version=version):
                self.open(version)
                self.start("before", 1)
                self.reject_start("left", 2)
                self.finish("before", 3)
                self.start("other", 5)
                self.start("right", 3)
                self.start("left", 4)
                self.assertEqual(["other", "right", "left"], self.snapshot()["pendingInvocations"])
                self.reject_start("otherNext", 6)
                self.reject_start("left", 6)
                self.reject_start("innerJoin", 6)
                self.reject_start("after", 6)
                self.reject("FINISH", invocationId="before", completedAt=at(7), status="SUCCEEDED")
                self.finish("left", 8)
                self.reject_start("innerJoin", 9)
                self.finish("right", 6)
                self.reject_start("innerJoin", 7)
                self.start("innerJoin", 8)
                self.finish("innerJoin", 12)
                self.reject("CLOSE", completedAt=at(13), status="SUCCEEDED")
                self.finish("other", 7)
                self.reject("CLOSE", completedAt=at(11), status="SUCCEEDED")
                self.reject_start("after", 11)
                self.start("after", 12)
                self.finish("after", 13)
                self.append("CLOSE", completedAt=at(13), status="SUCCEEDED")
                snapshot = self.snapshot()
                self.assertEqual("CLOSED", snapshot["state"])
                self.assertEqual([], snapshot["pendingInvocations"])
                self.assertEqual(["before", "left", "right", "innerJoin", "other", "after"],
                                 [row["id"] for row in snapshot["completedInvocations"]])

    def test_late_deliveries_must_respect_all_ordered_predecessors(self):
        self.open()
        self.start("before", 1)
        self.finish("before", 3)
        self.start("left", 3)
        self.finish("left", 20)
        self.reject_start("other", 2)
        self.start("other", 4)
        self.finish("other", 6)
        self.reject_start("otherNext", 5)
        self.start("otherNext", 6)
        self.finish("otherNext", 7)
        self.reject_start("innerJoin", 19)
        self.reject_start("after", 19)

    def test_a_claim_can_only_constrain_its_own_pending_invocation(self):
        for version, fields in [(2, dict(kind="CREATION", created=True)),
                                (3, dict(kind="OWNERSHIP", owner="museum", resourceId="record", instanceId="unit"))]:
            with self.subTest(version=version):
                self.open(version)
                self.start("left", 1)
                self.start("right", 2)
                self.append("OBSERVATION", id="claim", status="SUCCEEDED", nodeId="left",
                            invocationId="left", resource=self.address, observedAt=at(8), **fields)
                self.finish("right", 4)
                self.reject("FINISH", invocationId="left", completedAt=at(6), status="SUCCEEDED")
                self.finish("left", 8)
                self.assertEqual(1, self.snapshot()["observationCount"])

    def test_different_forks_and_foreign_commands_cannot_manufacture_sibling_ancestry(self):
        self.open(targets=[target("one", fork=0), target("two", unrelated=1), target("three", fork=1)])
        self.start("one", 1)
        self.reject_start("two", 2)
        self.reject_start("two", 2, parallelPath={"fork": 1})
        self.append("FINISH", invocationId="one", completedAt=at(5), status="FAILED", errorId="lost")
        self.reject_start("two", 3)
        self.reject_start("three", 6, causedBy="one")

    def test_legacy_inventory_still_allows_only_a_single_open_invocation(self):
        self.open(targets=[target("one"), target("two")])
        self.start("one", 1)
        self.reject_start("two", 3)
        self.assertEqual(["one"], self.snapshot()["pendingInvocations"])
        self.finish("one", 4)
        self.reject_start("two", 3)
        self.start("two", 4)

    def test_invalid_fork_maps_never_open_a_session(self):
        for path in [None, [], {}, {"": 0}, {"leaf": 1}, {"fork": -1}, {"fork": True},
                     {"fork": 256}, {"fork": "1"}, {f"level{i}": 0 for i in range(9)}]:
            with self.subTest(path=path), self.assertRaises(HostError):
                self.open(targets=[dict(target("leaf"), parallelPath=path)])

    def test_process_death_on_both_sides_of_commit_recovers_each_outstanding_invocation(self):
        self.open()
        self.start("left", 1)
        self.start("right", 2)
        event, capture = self.event("FINISH", invocationId="right", status="SUCCEEDED", completedAt=at(3))
        script = """
import os, sys
from observation_host import journal
def crash(db):
    if sys.argv[2] == "after":
        db.commit()
    os._exit(47)
journal._commit = crash
journal.append(sys.argv[1], sys.stdin.buffer.read(), b"captured")
"""
        for phase in ("before", "after"):
            child = subprocess.run([sys.executable, "-B", "-c", script, str(self.directory), phase],
                                   env={**os.environ, "PYTHONPATH": str(TOOLS)}, input=event,
                                   capture_output=True, timeout=15)
            self.assertEqual(47, child.returncode, child.stderr)
            if phase == "before":
                self.assertEqual(["left", "right"], self.snapshot()["pendingInvocations"])
        # Delivery may be retried after losing the acknowledgement to a committed write.
        self.tip = journal.append(self.directory, event, capture)
        self.assertEqual(["left"], self.snapshot()["pendingInvocations"])
        self.assertEqual(1, len(self.snapshot()["completedInvocations"]))
        self.finish("left", 5)
        self.assertEqual("OPEN", self.snapshot()["state"])


if __name__ == "__main__":
    unittest.main()
