# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Prepare trusted SCM jobs, drive Jenkins decisions and independently observe Kubernetes."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import time

CASES = ("approve", "reject", "drift", "probe")


def kubectl(*args, data=None):
    return subprocess.check_output(["kubectl", *args], input=data)


def build_inputs(root, kit, old, image):
    repo, digest = image.split("@sha256:")
    binary = hashlib.sha256((root / "image/probe").read_bytes()).hexdigest()
    predicate = {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "components": [{"type": "file", "name": "/probe", "hashes": [{"alg": "SHA-256", "content": binary}]}]}
    statement = {"_type": "https://in-toto.io/Statement/v1", "subject": [{"name": repo, "digest": {"sha256": digest}}],
                 "predicateType": "https://cyclonedx.org/bom", "predicate": predicate}
    for case in CASES:
        work = root / case
        shutil.copytree(kit, work)
        work.chmod(0o755)  # The fixture SCM is read by the separate Jenkins UID.
        config = json.loads((work / "release.example.json").read_bytes())
        config.update(namespace=case, stable="stable", canary="canary", container="app", image=image)
        config["probe"] = {"port": 8080, "path": "/ready", "expectedBody": "broken" if case == "probe" else "ready\n"}
        (work / "sbom.intoto.json").write_text(json.dumps(statement))
        (work / "release.json").write_text(json.dumps(config))
        for args in (["init", "-b", "master"], ["add", "."], ["-c", "user.name=CI", "-c",
                     "user.email=ci@example.invalid", "commit", "-m", "Build release inputs"]):
            subprocess.run(["git", "-C", work, *args], check=True, stdout=subprocess.DEVNULL)
        kubectl("create", "namespace", case)
        for name in ("canary", "stable"):
            obj = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "namespace": case},
                   "spec": {"replicas": 1, "selector": {"matchLabels": {"track": name}},
                            "template": {"metadata": {"labels": {"track": name}}, "spec": {"containers": [
                                {"name": "app", "image": old, "ports": [{"containerPort": 8080}]}]}}}}
            kubectl("create", "-f", "-", data=json.dumps(obj).encode())


def configure_access(root):
    # The simulated Azure credential boundary returns real restricted Kubernetes identities.
    security_ns = "release-operators"
    kubectl("create", "namespace", security_ns)
    server = json.loads(kubectl("config", "view", "--minify", "--raw", "-o", "json"))["clusters"][0]["cluster"]
    for role, writable in (("canary", "canary"), ("promote", "stable")):
        account = "release-" + role
        kubectl("-n", security_ns, "create", "serviceaccount", account)
        rules = [
            {"apiGroups": ["apps"], "resources": ["deployments"], "resourceNames": ["canary", "stable"],
             "verbs": ["get", "list", "watch"]},
            {"apiGroups": ["apps"], "resources": ["deployments"], "resourceNames": [writable], "verbs": ["patch"]},
            {"apiGroups": ["apps"], "resources": ["replicasets"], "verbs": ["list"]},
            {"apiGroups": [""], "resources": ["pods"], "verbs": ["list"]},
            {"apiGroups": [""], "resources": ["pods/proxy"], "verbs": ["get"]}]
        obj = {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRole",
               "metadata": {"name": account}, "rules": rules}
        kubectl("create", "-f", "-", data=json.dumps(obj).encode())
        token = kubectl("-n", security_ns, "create", "token", account, "--duration=30m").decode().strip()
        cfg = {"apiVersion": "v1", "kind": "Config", "current-context": "fixture",
               "clusters": [{"name": "kind", "cluster": server}], "users": [{"name": account, "user": {"token": token}}],
               "contexts": [{"name": "fixture", "context": {"cluster": "kind", "user": account}}]}
        file = root / (role + ".kubeconfig")
        file.write_text(json.dumps(cfg))
        for case in CASES:
            kubectl("-n", case, "create", "rolebinding", account, "--clusterrole=" + account,
                    "--serviceaccount=" + security_ns + ":" + account)
            for name in ("canary", "stable"):
                result = subprocess.run(["kubectl", "--kubeconfig", file, "-n", case, "auth", "can-i",
                                         "patch", "deployment/" + name], capture_output=True, text=True)
                assert result.stdout.strip() == ("yes" if name == writable else "no"), result.stderr


def observe(root, old, new):
    evidence = root / "results"

    def wait(path, case=None):
        deadline = time.monotonic() + 350
        while not path.exists():
            for blocker in (evidence / "error", evidence / f"{case}.result"):
                if blocker.exists():
                    log = evidence / f"{case}.log"
                    raise RuntimeError(blocker.read_text() + (log.read_text()[-5000:] if log.exists() else ""))
            assert time.monotonic() < deadline, f"Timed out waiting for {path.name}"
            time.sleep(.5)

    def image(case, deployment):
        data = json.loads(kubectl("-n", case, "get", "deployment", deployment, "-o", "json"))
        return data["spec"]["template"]["spec"]["containers"][0]["image"]

    for case, expected in zip(CASES, ("SUCCESS", "ABORTED", "FAILURE", "FAILURE")):
        pending, result = evidence / f"{case}.pending", evidence / f"{case}.result"
        if case != "probe":
            wait(pending, case)
            assert new in pending.read_text() and image(case, "canary") == new and image(case, "stable") == old
            if case == "drift":
                kubectl("-n", case, "set", "env", "deployment/stable", "EXTERNAL_CHANGE=1")
            (evidence / f"{case}.decision").write_text("reject" if case == "reject" else "approve")
        wait(result)
        log = (evidence / f"{case}.log").read_text()
        assert result.read_text() == expected, (case, log[-5000:])
        if case == "probe":
            assert "Application probe failed on" in log, log[-5000:]
        if case == "drift":
            assert "stable changed after the recorded revision" in log, log[-5000:]
        assert image(case, "stable") == (new if case == "approve" else old), case
        assert image(case, "canary") == (new if case == "approve" else old), case
        assert pending.exists() == (case != "probe")
        if pending.exists():
            report = evidence / f"{case}-canary.json"
            fingerprint = hashlib.sha256(report.read_bytes()).hexdigest()
            assert fingerprint in pending.read_text()
            samples = json.loads(report.read_bytes())["samples"]
            assert len(samples) == 2 and samples[1]["time"] - samples[0]["time"] >= 10
            assert all(sample["pods"] for sample in samples)
            subprocess.run(["openssl", "dgst", "-sha256", "-verify", root / "public.pem", "-signature",
                            evidence / f"{case}-sbom.sig", root / case / "sbom.intoto.json"], check=True)
            if case == "approve":
                promoted = json.loads((evidence / "approve-promotion.json").read_bytes())
                assert promoted["approvedReportSha256"] == fingerprint and promoted["reviewer"] == "engineer"
        print(f"{case}: {expected}; stable and canary verified via Kubernetes", flush=True)
    wait(evidence / "complete")


def export(root, author):
    run = root / "plan"
    offered = subprocess.run([author, "reference", "--kit", "aks-canary", "--out", run],
                             capture_output=True, text=True)
    assert offered.returncode == 3, offered
    view = json.loads(offered.stdout)
    assert view["kit"] == "aks-canary" and view["targetOptions"] == ["jenkins"], view
    assert view["evidenceKind"] == "packaged-operator-reference" and "planFile" not in view, view
    subprocess.run([author, "materialize", "--run", run, "--target", "jenkins", "--out", root / "kit"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["export", "prepare", "observe"])
    parser.add_argument("work", type=Path)
    parser.add_argument("images", nargs="*")
    args = parser.parse_args()
    if args.phase == "export":
        repo = Path.cwd()
        export(args.work, repo / "flow-cli/build/install/flow-core/bin/flow-author")
    elif args.phase == "prepare":
        build_inputs(args.work, args.work / "kit", *args.images)
        configure_access(args.work)
    else:
        observe(args.work, *args.images)
