# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bounded transactional event journal; the compiler remains the semantic authority."""
from __future__ import annotations

import calendar
from contextlib import contextmanager
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
import time

from authoring_host.contracts import HostError, canonical, digest, integer, keys, loads, require

MAX_CAPTURE = 65536
MAX_EVENTS = 1024
MAX_TOTAL = 8 * 1024 * 1024
DB_LIMIT = 32 * 1024 * 1024
SOURCE_KINDS = ("intent", "proposal", "flow")
ID = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}")
SHA = re.compile(r"[a-f0-9]{64}")
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z")


def identifier(value):
    require(isinstance(value, str) and ID.fullmatch(value), "Invalid observation identifier")


def text(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 1000, "Invalid observation text")


def timestamp(value):
    require(isinstance(value, str), "Invalid observation timestamp")
    match = STAMP.fullmatch(value)
    require(match is not None, "Observation timestamps require UTC with at most nine fractional digits")
    try:
        seconds = calendar.timegm(datetime.strptime(match[1], "%Y-%m-%dT%H:%M:%S").timetuple())
    except ValueError:
        raise HostError("Invalid observation timestamp") from None
    return seconds * 1_000_000_000 + int((match[2] or "").ljust(9, "0"))


def checkpoint(value):
    keys(value, ("sessionId", "sequence", "digest"))
    integer(value["sequence"], 0, MAX_EVENTS)
    require(all(isinstance(value[k], str) and SHA.fullmatch(value[k]) for k in ("sessionId", "digest")),
            "Invalid journal checkpoint")


def private(path, directory=False):
    info = Path(path).lstat()
    require((stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) and
            info.st_uid == os.getuid() and info.st_mode & 0o077 == 0, "Observer storage must be private and owned by the caller")


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _commit(connection):
    """Acknowledgement follows this synchronous commit; no external work is executed."""
    connection.commit()


def _context(source_kind, source, requirements, review, compiler_fingerprint):
    require(source_kind in SOURCE_KINDS, "Unsupported observation source kind")
    require(all(isinstance(b, bytes) and 0 < len(b) <= 2_000_000 for b in (source, requirements, review)), "Observer input size exceeded")
    req, assessment = loads(requirements), loads(review)
    require(req.get("formatVersion") in (2, 3) and assessment.get("formatVersion") == req["formatVersion"], "Observer requires matching outcome contracts version 2 or 3")
    require(assessment.get("state") == "UNRESOLVED" and assessment.get("executionAuthorized") is False,
            "Expected a pending, non-authorizing compiler review")
    require(assessment.get("graphDigest") == req["graphDigest"] and assessment["requirementsSource"]["sha256"] == digest(requirements)
            and assessment["runId"] == req["runId"], "Compiler review does not bind the captured requirements")
    identifier(req["runId"])
    require(SHA.fullmatch(req["graphDigest"]) and SHA.fullmatch(compiler_fingerprint), "Invalid observer context digest")
    require(isinstance(req["challenge"], str) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}", req["challenge"]), "Invalid run challenge")
    require(timestamp(req["startedAt"]) <= time.time_ns(), "Run start is in the future")
    text(req["execution"]["workflow"])
    targets = assessment["execution"]["invocationTargets"]
    require(isinstance(targets, list) and 0 < len(targets) <= 256, "Unsupported observer target inventory")
    nodes, forks = {}, {}
    for target in targets:
        optional = ("outputs", "componentInputs") if req["formatVersion"] == 2 else ("outputs",)
        keys(target, ("nodeId", "capability"), optional + ("parallelPath", "failFastForks", "branchCount"))
        text(target["nodeId"]); text(target["capability"])
        if "branchCount" in target:
            integer(target["branchCount"], 1, 256)
        path = target.get("parallelPath", {})
        if "parallelPath" in target:
            require(isinstance(path, dict) and 1 <= len(path) <= 8, "Invalid parallel ancestry")
        fail_fast = target.get("failFastForks", [])
        if "failFastForks" in target:
            require(isinstance(fail_fast, list) and 1 <= len(fail_fast) <= len(path), "Invalid fail-fast ancestry")
            for fork in fail_fast:
                text(fork)
                require(fork in path, "Fail-fast fork is outside the invocation path")
            require(len(set(fail_fast)) == len(fail_fast), "Duplicate fail-fast fork")
        for fork, branch in path.items():
            text(fork)
            integer(branch, 0, 255)
            enabled = fork in fail_fast
            require(forks.setdefault(fork, enabled) == enabled, "Conflicting fail-fast fork settings")
        inputs = target.get("componentInputs", [])
        require(isinstance(inputs, list) and len(inputs) <= 256, "Invalid component input inventory")
        for name in inputs:
            identifier(name)
        require(len(set(inputs)) == len(inputs), "Ambiguous component input inventory")
        outputs = target.get("outputs", [])
        require(isinstance(outputs, list) and len(outputs) <= 256, "Invalid observer output inventory")
        for output in outputs:
            text(output)
        require(len(set(outputs)) == len(outputs), "Ambiguous observer output inventory")
        require(target["nodeId"] not in nodes and target["capability"] != "UNKNOWN", "Ambiguous observer targets")
        nodes[target["nodeId"]] = target
    require(forks.keys().isdisjoint(nodes), "A parallel fork cannot be an invocation target")
    require(all(r.get("nodeId") in nodes for r in assessment["results"]), "Unresolved operation selectors")
    binding = dict(formatVersion=1, sourceKind=source_kind, sourceSha256=digest(source), requirementsSha256=digest(requirements),
                   reviewSha256=digest(review), compilerFingerprint=compiler_fingerprint)
    return binding, req, nodes


def _create(directory, source_kind, source, requirements, review, compiler_fingerprint):
    """Internal constructor: public initialization obtains the review from the installed compiler."""
    binding, _, _ = _context(source_kind, source, requirements, review, compiler_fingerprint)
    root = Path(directory).absolute()
    root.mkdir(mode=0o700)
    private(root, True)
    path = root / "journal.sqlite3"
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with _connection(root, write=True) as db:
        db.execute("CREATE TABLE metadata (name TEXT PRIMARY KEY, value BLOB NOT NULL)")
        db.execute("CREATE TABLE events (sequence INTEGER PRIMARY KEY, event_id TEXT UNIQUE NOT NULL, event BLOB NOT NULL, capture BLOB NOT NULL, digest TEXT NOT NULL)")
        db.executemany("INSERT INTO metadata VALUES (?, ?)", [("binding", canonical(binding)), ("source", source),
                      ("requirements", requirements), ("review", review)])
        _commit(db)
    sync_directory(root)
    sync_directory(root.parent)
    return snapshot(root)["checkpoint"]


@contextmanager
def _connection(root, write=False):
    root = Path(root).absolute()
    private(root, True)
    path = root / "journal.sqlite3"
    private(path)
    require(path.stat().st_size <= DB_LIMIT, "Observer database size exceeded")
    db = None
    try:
        db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5, isolation_level=None)
        db.execute("PRAGMA trusted_schema=OFF")
        if write:
            require(db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete", "Unsupported observer journal mode")
            db.execute("PRAGMA synchronous=FULL")
        else:
            db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
    except (sqlite3.Error, KeyError, TypeError, ValueError, OverflowError):
        raise HostError("Observer journal unavailable or invalid") from None
    finally:
        if db is not None:
            db.close()


def event_for(tip, event_id, kind, data, capture=b"", format_version=1):
    """Build a command using a caller-retained checkpoint, never an implicit latest tip."""
    checkpoint(tip)
    return dict(formatVersion=format_version, sessionId=tip["sessionId"], sequence=tip["sequence"] + 1,
                previousDigest=tip["digest"], id=event_id, type=kind, data=data,
                sourceSha256=digest(capture), sourceSizeBytes=len(capture))


def _event_digest(previous, raw, capture):
    return hashlib.sha256(b"Horistum observer event\0v1\0" + bytes.fromhex(previous) + len(raw).to_bytes(4, "big") + raw +
                          len(capture).to_bytes(4, "big") + capture).hexdigest()


def _baseline_targets(req, results):
    """Only compiler-selected restore baselines can be sampled before run closure."""
    pairs = [p for p in req["execution"].get("compensations", []) if p["kind"] == "RESTORE"]
    if not pairs:
        return {}
    resources = {resource["id"]: resource for resource in req["resources"]}
    operations = {op["id"]: op["resource"] for op in req["operations"]}
    nodes = {result["id"]: result["nodeId"] for result in results}
    targets = {}
    for pair in pairs:
        baseline, change = pair["baseline"], pair["change"]
        resource = operations[baseline]
        require(resource == operations[change], "Restore operations must address the same resource")
        address = resource if req["formatVersion"] == 3 else canonical(resources[resource]["identity"])
        targets.setdefault((nodes[baseline], address), set()).add(nodes[change])
    return targets


class History:
    def __init__(self, req, targets, results):
        self.req, self.targets = req, targets
        self.binding_values = {}
        self.baselines = _baseline_targets(req, results)
        self.baseline_times = {}
        self.started, self.finished, self.claims, self.closed = {}, [], [], None
        self.pending, self.completed_by_node = {}, {}
        self.cancelled = set()
        self.last_time = timestamp(req["startedAt"])
        self.claim_ids, self.slots, self.errors = set(), set(), set()

    def _time(self, value):
        at = timestamp(value)
        require(timestamp(self.req["startedAt"]) <= at <= time.time_ns(), "Observation time is outside the run interval")
        return at

    def _unordered(self, first, second, *, fail_fast=False):
        """Only compiler-provided ancestry can establish sibling work."""
        left, right = self.targets[first], self.targets[second]
        origin, other = left.get("parallelPath", {}), right.get("parallelPath", {})
        forks = left.get("failFastForks", ()) if fail_fast else origin
        return any(fork in other and origin[fork] != other[fork] for fork in forks)

    def _start(self, data):
        keys(data, ("invocationId", "nodeId", "attempt", "startedAt"), ("causedBy",))
        invocation, node = data["invocationId"], data["nodeId"]
        identifier(invocation); integer(data["attempt"], 1, 100)
        require(node in self.targets and node not in self.cancelled, "Unknown or cancelled canonical invocation target")
        require(invocation not in self.started and len(self.started) < 256, "Invocation is duplicated or over the limit")
        require(all(self._unordered(node, active) for active in self.pending.values()),
                "Concurrent invocations require distinct parallel branches")
        at = self._time(data["startedAt"])
        # A late sibling START may precede the latest received FINISH. A join
        # must still wait for every ordered predecessor, including inner forks.
        if at < self.last_time:
            require(all(at >= end or self._unordered(node, prior) for prior, end in self.completed_by_node.items()),
                    "Invocation starts before the preceding completion")
        require(at >= self.baseline_times.get(node, at), "Change precedes its baseline sample")
        if "causedBy" in data:
            require(any(i["id"] == data["causedBy"] and i["status"] == "FAILED"
                        and not self._unordered(node, i["nodeId"]) for i in self.finished), "Unknown failed invocation cause")
        self.pending[invocation] = node
        self.started[invocation] = dict(id=invocation, **{k: v for k, v in data.items() if k != "invocationId"})

    def _completion_evidence(self, node, data):
        """Check each attestation against the immutable inventory. Never infer a skipped invocation."""
        succeeded = data["status"] == "SUCCEEDED"
        count = self.targets[node].get("branchCount")
        require(("branchIndex" in data) == (succeeded and count is not None),
                "Only a successful choice must identify its selected branch")
        if "branchIndex" in data:
            integer(data["branchIndex"], 0, count - 1)
        if "cancelledNodeIds" not in data:
            return ()
        cancellations = data["cancelledNodeIds"]
        require(not succeeded and isinstance(cancellations, list) and 1 <= len(cancellations) <= 256,
                "Only a failed invocation can attest cancellations")
        for target in cancellations:
            text(target)
            require(target in self.targets and self._unordered(node, target, fail_fast=True),
                    "Cancellation must identify a sibling in an enclosing fail-fast fork")
            require(target not in self.cancelled and target not in self.completed_by_node and target not in self.pending.values(),
                    "A started or previously cancelled target cannot be cancelled")
        require(len(set(cancellations)) == len(cancellations), "Duplicate cancellation")
        return cancellations

    def apply(self, event, capture):
        kind, data = event["type"], event["data"]
        require(event["formatVersion"] == (2 if self.req["formatVersion"] == 3 else 1), "Event version does not match its captured outcome contract")
        require(self.closed is None or kind == "OBSERVATION", "The run is already closed")
        if kind == "START":
            self._start(data)
        elif kind == "FINISH":
            keys(data, ("invocationId", "completedAt", "status"), ("errorId", "branchIndex", "cancelledNodeIds"))
            invocation = data["invocationId"]
            identifier(invocation)
            require(invocation in self.pending, "Invocation has no unmatched start")
            require(data["status"] in ("SUCCEEDED", "FAILED") and bool(capture), "Known completion and actual capture are required")
            require((data["status"] == "FAILED") == ("errorId" in data), "Failure needs an explicit error identity")
            if "errorId" in data:
                identifier(data["errorId"])
                require(data["errorId"] not in self.errors, "Duplicate failure identity")
            start = self.started[invocation]
            cancellations = self._completion_evidence(start["nodeId"], data)
            end = self._time(data["completedAt"])
            require(end >= timestamp(start["startedAt"]), "Completion precedes invocation start")
            require(all(timestamp(claim["observedAt"]) <= end
                        for claim, _ in self.claims if claim["invocationId"] == invocation
                        and claim["kind"] in ("CREATION", "OWNERSHIP")),
                    "Completion precedes a creation or ownership sample")
            if "errorId" in data:
                self.errors.add(data["errorId"])
            self.cancelled.update(cancellations)
            self.finished.append(dict(start, **{k: v for k, v in data.items() if k != "invocationId"}))
            self.completed_by_node[self.pending.pop(invocation)] = end
            self.last_time = max(self.last_time, end)
        elif kind == "CLOSE":
            keys(data, ("completedAt", "status"), ("errorId",))
            require(not self.pending and bool(capture), "An outstanding invocation cannot be closed")
            require(data["status"] in ("SUCCEEDED", "FAILED") and (data["status"] == "FAILED") == ("errorId" in data), "Invalid run closure")
            require("errorId" not in data or data["errorId"] in self.errors, "Closure references an unknown error")
            require(self._time(data["completedAt"]) >= max([self.last_time, *self.baseline_times.values()]),
                    "Run closure precedes an invocation or baseline")
            self.closed = data
        elif kind == "OBSERVATION":
            self._claim(data, capture)
        else:
            raise HostError("Unknown observer event type")

    def _state_time(self, data, at):
        address = data["resourceId"] if self.req["formatVersion"] == 3 else canonical(data["resource"])
        changes = self.baselines.get((data["nodeId"], address))
        if not changes:
            require(self.closed is not None and at >= timestamp(self.closed["completedAt"]),
                    "Final state requires an explicitly closed run and a fresh capture")
            return
        before = next((event for event in self.finished if event["id"] == data["invocationId"]), None)
        require(before is not None and before["status"] == "SUCCEEDED" and at >= timestamp(before["completedAt"]),
                "A baseline must follow its successful sampling invocation")
        # A capture may arrive before the change starts or be delivered after
        # closure. Enforce the timestamp ordering in both journal directions.
        require(all(at <= timestamp(event["startedAt"]) for event in self.started.values() if event["nodeId"] in changes)
                and (self.closed is None or at <= timestamp(self.closed["completedAt"])),
                "A baseline must precede its change and run closure")
        for change in changes:
            self.baseline_times[change] = max(self.baseline_times.get(change, at), at)

    def _claim(self, data, capture):
        allocated = self.req["formatVersion"] == 3
        keys(data, ("id", "kind", "status", "invocationId", "resource", "observedAt") + (("resourceId",) if allocated else ()),
             ("nodeId", "facts", "owner", "created", "binding", "path", "component", "presence") + (("instanceId",) if allocated else ()))
        identifier(data["id"]); identifier(data["invocationId"])
        require(data["kind"] in (("RESULT", "STATE", "OWNERSHIP", "CREATION", "BINDING", "ALLOCATION") if allocated else ("RESULT", "STATE", "OWNERSHIP", "CREATION", "BINDING")) and data["status"] in ("SUCCEEDED", "FAILED", "UNKNOWN"), "Unsupported observation claim")
        if "component" in data:
            require(data["kind"] == "BINDING" and data["component"] in ("KEY", "SCOPE"), "Invalid binding component")
        if "presence" in data:
            require(data["kind"] == "STATE" and data["presence"] in ("PRESENT", "ABSENT"), "Invalid resource presence")
        external = "nodeId" not in data
        start = self.started.get(data["invocationId"])
        require(start is not None, "Observation requires an actual invocation")
        target = self.targets[start["nodeId"]]
        require("branchCount" not in target and target["capability"] != "APPROVE" and
                ((external and not allocated and "component" in data) or data.get("nodeId") == start["nodeId"]),
                "Observation does not identify an actual operation invocation")
        keys(data["resource"], ("scope", "type", "key"))
        for value in data["resource"].values():
            text(value)
        if allocated:
            identifier(data["resourceId"])
            declaration = next((r for r in self.req["resources"] if r["id"] == data["resourceId"]), None)
            require(declaration is not None and all(data["resource"][k] == declaration["allocation"][k] for k in ("scope", "type")),
                    "Undeclared allocation scope or type")
            if "instanceId" in data:
                text(data["instanceId"])
        else:
            require(data["resource"] in [r["identity"] for r in self.req["resources"]], "Undeclared resource identity")
        at = self._time(data["observedAt"])
        require((data["kind"] == "OWNERSHIP") == ("owner" in data) and (data["kind"] == "CREATION") == ("created" in data)
                and (data["kind"] == "STATE" or "facts" not in data)
                and (data["kind"] in ("BINDING", "ALLOCATION")) == ("binding" in data)
                and (data["kind"] in ("BINDING", "ALLOCATION") or "path" not in data), "Invalid observation fields for its kind")
        if data["kind"] in ("BINDING", "ALLOCATION"):
            identifier(data["binding"])
            path = data.get("path", [])
            require(isinstance(path, list) and len(path) <= 8 and all(
                isinstance(part, str) and 0 < len(part.strip()) and len(part) <= 128 for part in path), "Invalid output path")
            if external:
                require(not path and data["binding"] in target.get("componentInputs", []) and
                        data["status"] == "SUCCEEDED" and at <= timestamp(start["startedAt"]),
                        "Input binding requires its consumer's declared scalar input at invocation start")
            else:
                require(data["binding"] in target.get("outputs", []), "Binding is not a declared output of its producer")
                result = next((i for i in self.finished if i["id"] == data["invocationId"]), None)
                require(result is not None and data["status"] == result["status"] == "SUCCEEDED"
                        and at == timestamp(result["completedAt"]), "Binding requires its producer's actual successful completion")
        if "owner" in data:
            text(data["owner"])
            if allocated:
                finish = next((i for i in self.finished if i["id"] == data["invocationId"]), None)
                require(finish is None or at <= timestamp(finish["completedAt"]), "Ownership was observed after invocation completion")
            else:
                require(at <= timestamp(self.started[data["invocationId"]]["startedAt"]), "Ownership was observed after invocation start")
        if "created" in data:
            require(type(data["created"]) is bool, "Creation requires a Boolean observation")
            start = self.started[data["invocationId"]]
            finish = next((i for i in self.finished if i["id"] == data["invocationId"]), None)
            require(at >= timestamp(start["startedAt"]) and (finish is None or at <= timestamp(finish["completedAt"])),
                    "Creation capture is outside its actual invocation")
        facts = data.get("facts", {})
        require(isinstance(facts, dict) and len(facts) <= 32, "Invalid observation facts")
        for key, value in facts.items():
            identifier(key)
            require(type(value) in (str, bool, int) and (not isinstance(value, str) or len(value) <= 1000)
                    and (type(value) is not int or len(str(value)) <= 100), "Observer facts require bounded strings, Booleans or exact integers")
        if data["kind"] == "RESULT":
            result = next((i for i in self.finished if i["id"] == data["invocationId"]), None)
            require(result is not None and data["status"] == result["status"] and at == timestamp(result["completedAt"]), "Result does not match the recorded completion")
        if data["kind"] == "BINDING":
            # A single scalar may participate in several addresses. Its value
            # stays fixed across those uses and across consumers of one input.
            source = (data.get("nodeId"), None if external else data["invocationId"], data["binding"], tuple(path))
            value = data["resource"][data["component"].lower()] if "component" in data else None
            require(self.binding_values.get(source, value) == value, "Contradictory claims for the same binding")
            slot = canonical([source, data["invocationId"], data.get("component"), data["resource"] if value is not None else None])
        elif data["kind"] == "ALLOCATION":
            slot = canonical(["ALLOCATION", data["resourceId"]])
        else:
            slot = canonical([data["kind"], data["nodeId"], data["invocationId"], data["resource"]])
        require(bool(capture) and data["id"] not in self.claim_ids and slot not in self.slots and len(self.claims) < 256,
                "Observation is empty, duplicated or over the limit")
        if data["kind"] == "STATE":
            self._state_time(data, at)
        if data["kind"] == "BINDING":
            self.binding_values[source] = value
        self.claim_ids.add(data["id"]); self.slots.add(slot)
        self.claims.append((data, capture))


def _read(db):
    rows = db.execute("SELECT name, value FROM metadata LIMIT 5").fetchall()
    require(len(rows) == 4 and {r[0] for r in rows} == {"binding", "source", "requirements", "review"}, "Invalid observer metadata")
    metadata = dict(rows)
    require(all(isinstance(v, bytes) and len(v) <= 2_000_000 for v in metadata.values()), "Observer metadata limit exceeded")
    binding = loads(metadata["binding"])
    expected, req, nodes = _context(binding["sourceKind"], metadata["source"], metadata["requirements"], metadata["review"], binding["compilerFingerprint"])
    require(binding == expected, "Observer context changed")
    session = digest(b"Horistum observer session\0v1\0" + canonical(binding))
    tip = dict(sessionId=session, sequence=0, digest=session)
    history = History(req, nodes, loads(metadata["review"])["results"])
    entries = db.execute("SELECT sequence, event_id, event, capture, digest FROM events ORDER BY sequence LIMIT ?", (MAX_EVENTS + 1,)).fetchall()
    require(len(entries) <= MAX_EVENTS, "Journal event limit exceeded")
    total, ids = sum(len(v) for v in metadata.values()), set()
    for sequence, event_id, raw, capture, stored in entries:
        require(isinstance(raw, bytes) and isinstance(capture, bytes), "Invalid journal record")
        total += len(raw) + len(capture)
        require(total <= MAX_TOTAL and event_id not in ids, "Journal budget or identity violation")
        event = _validate_event(raw, capture)
        require(sequence == tip["sequence"] + 1 and event["sequence"] == sequence and event["id"] == event_id
                and event["sessionId"] == session and event["previousDigest"] == tip["digest"], "Broken journal sequence or context")
        require(stored == _event_digest(tip["digest"], raw, capture), "Journal content changed")
        history.apply(event, capture)
        ids.add(event_id)
        tip = dict(sessionId=session, sequence=sequence, digest=stored)
    return metadata, history, tip, entries, total


def _validate_event(raw, capture):
    require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_CAPTURE and isinstance(capture, bytes) and len(capture) <= MAX_CAPTURE, "Observer record size exceeded")
    event = loads(raw)
    keys(event, ("formatVersion", "sessionId", "sequence", "previousDigest", "id", "type", "data", "sourceSha256", "sourceSizeBytes"))
    require(type(event["formatVersion"]) is int and event["formatVersion"] in (1, 2), "Unsupported observer event version")
    checkpoint(dict(sessionId=event["sessionId"], sequence=event["sequence"], digest=event["previousDigest"]))
    require(event["sequence"] > 0, "Invalid observer event sequence")
    identifier(event["id"])
    require(event["sourceSha256"] == digest(capture) and type(event["sourceSizeBytes"]) is int and event["sourceSizeBytes"] == len(capture), "Capture bytes do not match event")
    require(raw == canonical(event), "Observer events require canonical JSON encoding")
    return event


def append(directory, event_bytes, capture=b""):
    event = _validate_event(event_bytes, capture)
    with _connection(directory, write=True) as db:
        metadata, history, tip, entries, total = _read(db)
        previous = next((row for row in entries if row[1] == event["id"]), None)
        if previous:
            require(previous[2] == event_bytes and previous[3] == capture, "Event identity reused with different contents")
            return dict(sessionId=tip["sessionId"], sequence=previous[0], digest=previous[4])
        require(event["sessionId"] == tip["sessionId"] and event["sequence"] == tip["sequence"] + 1 and event["previousDigest"] == tip["digest"], "Stale or foreign checkpoint")
        require(total + len(event_bytes) + len(capture) <= MAX_TOTAL, "Journal byte budget exceeded")
        history.apply(event, capture)
        # Reserve enough space for the existing version 2 run envelope before committing.
        require(len(canonical(history.finished)) <= 56000, "Invocation history exceeds export budget")
        leaf = _event_digest(tip["digest"], event_bytes, capture)
        db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)", (event["sequence"], event["id"], event_bytes, capture, leaf))
        _commit(db)
        return dict(sessionId=tip["sessionId"], sequence=event["sequence"], digest=leaf)


def snapshot(directory, expected=None):
    with _connection(directory) as db:
        metadata, history, tip, entries, _ = _read(db)
        if expected is not None:
            checkpoint(expected)
            require(tip == expected, "Journal does not match the caller-retained checkpoint")
        state = "CLOSED" if history.closed else "PENDING_INVOCATION" if history.pending else "OPEN"
        review = loads(metadata["review"])
        return dict(formatVersion=1, checkpoint=tip, state=state, pendingInvocations=list(history.pending),
                    completedInvocations=history.finished, observationCount=len(history.claims), executionAuthorized=False,
                    invocationTargets=review["execution"]["invocationTargets"],
                    operationTargets=[{k: r[k] for k in ("id", "nodeId", "resource")} for r in review["results"]],
                    _metadata=metadata, _history=history)


def public_snapshot(value):
    return {k: v for k, v in value.items() if not k.startswith("_")}
