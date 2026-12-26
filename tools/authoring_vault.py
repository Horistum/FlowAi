# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Seal a complete custody export or recover one pinned, unavailable Actions archive."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path(".flow-agent/evidence")
REPOSITORY = "Horistum/FlowAi"
SECRET = "FLOW_AUTHORING_REPLAY_KEY"
NONCE, TAG = 12, 16


def check(condition):
    if not condition:
        raise ValueError("Invalid archive evidence")


def parse(raw):
    def unique(pairs):
        obj = dict(pairs)
        check(len(obj) == len(pairs))
        return obj
    return json.loads(raw, object_pairs_hook=unique)


def origins(root):
    """Join original run metadata to mandatory registry pins, never to PR-supplied additions."""
    registry = parse((root / EVIDENCE / "authoring-replays.json").read_bytes())
    source = parse((root / EVIDENCE / "archive-origins.json").read_bytes())
    for doc in (registry, source):
        check(type(doc["formatVersion"]) is int and doc["formatVersion"] == 1
              and isinstance(doc["archives"], list) and 1 <= len(doc["archives"]) <= 6)
    pins = {row["id"]: row["sha256"] for row in registry["archives"]}
    check(source["repository"] == REPOSITORY and len(pins) == len(registry["archives"])
          and len(set(pins.values())) == len(pins))
    result = {}
    for row in source["archives"]:
        index, run, size = row["id"], row["run"], row["size"]
        check(index not in result and all(re.fullmatch(r"[1-9][0-9]{0,18}", x) for x in (index, run))
              and type(size) is int and 0 < size <= 8 * 1024**2 and re.fullmatch("[0-9a-f]{64}", pins[index]))
        result[index] = dict(formatVersion=1, purpose="authoring-archive", repository=REPOSITORY,
                             id=index, run=run, size=size, sha256=pins[index])
    check(pins.keys() == result.keys())
    return result


def cipher(secret):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    check(re.fullmatch("[0-9a-fA-F]{64}", secret))
    return AESGCM(bytes.fromhex(secret))


def aad(origin):
    return json.dumps(origin, sort_keys=True, separators=(",", ":")).encode("ascii")


def verify(raw, origin):
    check(len(raw) == origin["size"] and hashlib.sha256(raw).hexdigest() == origin["sha256"])


def seal(root, bundle, secret):
    """A custodian runs this once with the original export. Never unpack an inner ZIP."""
    records, aes = origins(root), cipher(secret)
    target = root / EVIDENCE / "sealed"
    check(not target.exists() and not target.is_symlink())
    with zipfile.ZipFile(bundle) as archive, tempfile.TemporaryDirectory(dir=target.parent) as work:
        entries = archive.infolist()
        check(len(entries) == len(records) + 1 == len({item.filename for item in entries}))
        manifest, = (item for item in entries if item.filename.endswith(".json"))
        check(manifest.file_size <= 64 * 1024)
        listing = parse(archive.read(manifest))
        check(listing["repository"] == REPOSITORY and isinstance(listing["artifacts"], list))
        pending = Path(work) / "sealed"
        pending.mkdir()
        for row in listing["artifacts"]:
            check(type(row["artifact"]) is int and type(row["run"]) is int)
            index = str(row["artifact"])
            origin = records.pop(index)
            entry = archive.getinfo(row["file"])
            check(entry.filename.endswith(".zip") and entry.file_size == origin["size"]
                  and str(row["run"]) == origin["run"]
                  and row["sha256"].removeprefix("sha256:") == origin["sha256"])
            raw = archive.read(entry)
            verify(raw, origin)
            nonce = os.urandom(NONCE)
            frame = nonce + aes.encrypt(nonce, raw, aad(origin))
            (pending / (index + ".enc")).write_bytes(base64.b64encode(frame) + b"\n")
        check(not records)
        pending.rename(target)


def restore(root, env):
    """Only absence enables recovery. A live identity failure must remain a failure."""
    prior = env["PRIOR_STATUS"]
    check(prior in ("archive-missing", "archive-expired") and env["GITHUB_REPOSITORY"] == REPOSITORY)
    event = parse(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
    check(event["repository"]["full_name"] == REPOSITORY)
    if env["GITHUB_EVENT_NAME"] == "pull_request":
        check(all(event["pull_request"][side]["repo"]["full_name"] == REPOSITORY for side in ("base", "head")))
    else:
        check(env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and "pull_request" not in event)
    job = parse(env["JOB_SPEC"])
    index = job["index"]
    origin = origins(root)[index]
    check(job == dict(suite="archive", index=index, digest=origin["sha256"]))
    path = root / EVIDENCE / "sealed" / (index + ".enc")
    check(not path.is_symlink() and not path.parent.is_symlink())
    if not env.get(SECRET) or not path.exists():
        return prior
    expected = 4 * ((NONCE + origin["size"] + TAG + 2) // 3) + 1
    check(path.is_file() and path.stat().st_size == expected)
    encoded = path.read_bytes()
    frame = base64.b64decode(encoded[:-1], validate=True)
    check(encoded == base64.b64encode(frame) + b"\n" and len(frame) == NONCE + origin["size"] + TAG)
    raw = cipher(env[SECRET]).decrypt(frame[:NONCE], frame[NONCE:], aad(origin))
    verify(raw, origin)
    destination = Path(env["RUNNER_TEMP"]) / "archive.zip"
    with os.fdopen(os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(raw)
    return "ready"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("restore")
    commands.add_parser("seal").add_argument("bundle", type=Path)
    args = parser.parse_args()
    if args.action == "seal":
        try:
            seal(ROOT, args.bundle, os.environ[SECRET])
        except Exception:
            sys.exit("Archive sealing failed. Check custody metadata, key and destination.")
    else:
        try:
            status = restore(ROOT, os.environ)
        except Exception:
            # Never include exception text, archive contents or key material in Actions logs.
            status = "archive-recovery"
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            print("status=" + status, file=output)


if __name__ == "__main__":
    main()
