# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bounded one-shot processes. Providers are trusted data-only operator infrastructure."""
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import selectors
import signal
import subprocess
import tempfile
import time

from .contracts import MAX_BYTES, canonical, digest, loads, require

# Transport is also shipped in the standalone observer, without the
# authoring diagnostic decoder. Enforce the wire limit before decoding.
MAX_FRAME = 4096


def credentials(config):
    result = {}
    for name in config["provider"]["credentialEnv"]:
        value = os.environ.get(name, "")
        require(bool(value) and "\n" not in value and "\0" not in value, "Missing or invalid provider credential")
        result[name] = value
    return result


def invoke(argv, data, timeout, environment, *, observe=False):
    """One attempt; capped combined stdout/stderr, empty cwd, no shell or inherited credentials."""
    with tempfile.TemporaryDirectory(prefix="flow-authoring-") as temp, ExitStack() as channel:
        with tempfile.TemporaryFile() as stdin:
            stdin.write(data)
            stdin.seek(0)
            env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": temp, **environment}
            # A private pipe shares the process deadline. Drain it concurrently
            # with stdout and stderr. Never parse ordinary stderr as evidence.
            reader, descriptors = None, ()
            observation = bytearray()
            if observe:
                require(not environment, "Turn observations cannot use credentials")
                reader, writer = os.pipe()
                channel.callback(os.close, reader)
                descriptors = (writer,)
                env["FLOW_AUTHORING_COUNTER_FD"] = str(writer)
            started = time.monotonic()
            try:
                process = subprocess.Popen(argv, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                           cwd=temp, env=env, start_new_session=True, pass_fds=descriptors)
            finally:
                for descriptor in descriptors:
                    os.close(descriptor)
            output, count, failure = bytearray(), 0, None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                selector.register(process.stderr, selectors.EVENT_READ)
                if reader is not None:
                    selector.register(reader, selectors.EVENT_READ)
                try:
                    while selector.get_map():
                        remaining = timeout - (time.monotonic() - started)
                        if remaining <= 0:
                            failure = "process-timeout"
                            break
                        for key, _ in selector.select(min(remaining, 0.1)):
                            chunk = os.read(key.fd, 65536)
                            if not chunk:
                                selector.unregister(key.fileobj)
                                continue
                            if key.fd == reader:
                                if len(observation) + len(chunk) > MAX_FRAME:
                                    failure = "process-output-limit"
                                    break
                                observation.extend(chunk)
                                continue
                            count += len(chunk)
                            if key.fileobj is process.stdout:
                                output.extend(chunk[:max(0, MAX_BYTES - len(output))])
                            if count > MAX_BYTES:
                                failure = "process-output-limit"
                                break
                        if failure:
                            break
                    if not failure:
                        try:
                            process.wait(timeout=max(0.01, timeout - (time.monotonic() - started)))
                        except subprocess.TimeoutExpired:
                            failure = "process-timeout"
                finally:
                    # Also retire descendants retaining pipes or outliving their parent.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    process.stdout.close()
                    process.stderr.close()
            result = {"stdout": bytes(output), "returncode": process.returncode,
                      "failure": failure, "latencyMs": round((time.monotonic() - started) * 1000)}
            if observation and not failure and process.returncode == 0:
                result["observation"] = bytes(observation)
            return result


def compiler_fingerprint(config):
    executable = Path(config["compiler"]["argv"][0]).resolve()
    # Installed JVM launchers load adjacent distribution jars. Hash those as well.
    files = [executable, *sorted((executable.parent.parent / "lib").glob("*.jar")),
             *(Path(a) for a in config["compiler"]["argv"][1:] if Path(a).is_absolute() and Path(a).is_file())]
    import hashlib
    result = {}
    for file in files:
        h = hashlib.sha256()
        with file.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                h.update(chunk)
        result[str(file)] = h.hexdigest()
    return digest(canonical(result))


def compiler_environment():
    return {k: os.environ[k] for k in ("JAVA_HOME",) if k in os.environ}


def capability_catalog(config):
    return read_capability_catalog(config["compiler"]["argv"], config["budget"]["timeoutSeconds"])


def read_capability_catalog(command, timeout):
    value = _compiler_list(command + ["catalog"], b"FLOW STANDARD INTENT CATALOG", timeout)
    require(bool(value), "Empty capability catalog")
    return value


def contract_options(root):
    """Use one contract root for discovery and compilation, or the installed defaults."""
    return ["--contracts", root] if root is not None else []


def source_goal_coverage(command, request, timeout, *, contracts=None):
    with tempfile.TemporaryDirectory(prefix="flow-source-goal-") as work:
        path = Path(work) / "request.json"
        path.write_bytes(canonical(request))
        results = _compiler_list([*command, "goal-contract", str(path), "--explain", *contract_options(contracts)],
                                 b"FLOW SOURCE GOAL COVERAGE", timeout)
    require(len(results) == 1 and isinstance(results[0], dict), "Invalid compiler source-goal coverage")
    coverage = results[0]
    clauses = coverage.get("unconsumedClauses")
    require(isinstance(clauses, list) and all(isinstance(item, str) for item in clauses)
            and type(coverage.get("partial")) is bool, "Invalid compiler clause inventory")
    source = coverage.get("contract")
    if source is None:
        scope = coverage.get("infrastructure")
        require(scope is None or (coverage["partial"] and clauses and isinstance(scope, dict)),
                "Invalid infrastructure scope in compiler coverage")
        return None, clauses if coverage["partial"] else [], scope
    doc = source["requirements"]
    require(not clauses and not coverage["partial"] and doc["formatVersion"] in (6, 7, 9)
            and doc["origin"] == "SOURCE_DECLARED", "Invalid source-goal provenance")
    require(coverage.get("infrastructure") is None, "Conflicting source inventories")
    scope = None
    if doc["formatVersion"] == 9:
        from .infrastructure import named_sequence, occurrence_scope
        operations = named_sequence(doc["requirements"])
        if operations is None:
            scope = occurrence_scope(doc["requirements"], source.get("target"))
        else:
            source = dict(source, operations=operations)
    # Keep omitted defaults identical to the caller's original request bytes.
    return {**source, "requirements": {**doc, "request": request}}, [], scope


def verify_source_target(command, request, timeout, expected, *, contracts=None):
    """A retained target constrains the compiler's current reading, never authorizes one."""
    source, _, _ = source_goal_coverage(command, request, timeout, contracts=contracts)
    require(expected and source is not None and source.get("target") == expected,
            "The original source target changed or is no longer available")


def target_ids(config):
    compiler = config["compiler"]
    ids = _compiler_list([*compiler["argv"], "targets", "--ids", *contract_options(compiler.get("contracts"))],
                         b"FLOW TARGET IDS", config["budget"]["timeoutSeconds"])
    require(all(isinstance(target, str) and target and target == target.strip() and
                not any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in target) for target in ids)
            and len(ids) == len(set(ids)), "Invalid target inventory")
    return ids


def module_bindings(config):
    compiler = config["compiler"]
    return _compiler_list([*compiler["argv"], "modules", "--bindings", *contract_options(compiler.get("contracts"))],
                          b"FLOW MODULE BINDING CHOICES", config["budget"]["timeoutSeconds"])


def _compiler_list(command, title, timeout):
    result = invoke(command, b"", timeout, compiler_environment())
    # The JVM may emit startup notices before the CLI sections. Require one
    # complete section header and parse its entire payload as a single document.
    marker = b"\n===== " + title + b" =====\n"
    sections = (b"\n" + result["stdout"]).split(marker, 2)
    require(result["returncode"] == 0 and not result["failure"] and len(sections) == 2,
            f"Compiler did not publish {title.decode()}")
    output = sections[1]
    value = loads(output)
    require(isinstance(value, list), f"Invalid compiler response for {title.decode()}")
    return value
