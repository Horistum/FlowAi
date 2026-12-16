# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Release one immutable image to two existing Deployments using a signed build SBOM."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

CONFIG = Path("release.json")
SBOM = Path("sbom.intoto.json")
EVIDENCE = Path("evidence")
SIGNATURE = EVIDENCE / "sbom.sig"
RECEIPT = EVIDENCE / "canary.json"
OWNERSHIP = EVIDENCE / "canary-change.json"
DNS = r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?"
IMAGE = r"([a-z0-9]+(?:[.-][a-z0-9]+)*(?::[0-9]+)?/[a-z0-9]+(?:[._/-][a-z0-9]+)*)@sha256:([a-f0-9]{64})"


class ReleaseError(Exception):
    pass


def check(condition, message):
    if not condition:
        raise ReleaseError(message)


def write_json(path, value):
    path.with_suffix(".tmp").write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
    path.with_suffix(".tmp").replace(path)


def sha(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def document(path):
    def unique(pairs):
        values = {}
        for key, value in pairs:
            check(key not in values, f"Duplicate JSON field in {path.name}")
            values[key] = value
        return values

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def configuration():
    data = document(CONFIG)
    for name in ("namespace", "container"):
        check(re.fullmatch(DNS, data[name]), f"Invalid {name}")
    for name in ("stable", "canary"):
        check(len(data[name]) <= 253 and all(re.fullmatch(DNS, part) for part in data[name].split(".")),
              f"Invalid {name} Deployment name")
    check(data["canary"] != data["stable"], "Use distinct stable and canary Deployments")
    check(re.fullmatch(IMAGE, data["image"]), "An OCI repository and immutable sha256 digest are required")
    check(re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", data["subscription"]),
          "Invalid Azure subscription UUID")
    for name in ("cluster", "resourceGroup"):
        check(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._()-]{0,89}", data[name]), f"Invalid {name}")
    probe = data["probe"]
    check(type(probe["port"]) is int and 0 < probe["port"] < 65536, "Invalid probe port")
    path = probe["path"]
    check(re.fullmatch(r"/(?:[a-zA-Z0-9._~-]+/)*[a-zA-Z0-9._~-]*", path) and
          not any(part in (".", "..") for part in path.split("/")), "Invalid HTTP probe path")
    check(isinstance(probe["expectedBody"], str) and 0 < len(probe["expectedBody"]) <= 4096,
          "Set a nonempty expected probe response")
    return data


def verify_subject(image):
    statement = document(SBOM)
    repo, digest = image.split("@sha256:")
    subjects = statement.get("subject")
    check(statement.get("_type") == "https://in-toto.io/Statement/v1" and
          isinstance(subjects, list) and len(subjects) == 1 and subjects[0].get("name") == repo and
          subjects[0].get("digest", {}).get("sha256") == digest,
          "Build SBOM subject differs from the release image")
    predicate = statement.get("predicate", {})
    kind = statement.get("predicateType")
    if kind == "https://spdx.dev/Document":
        check(predicate.get("SPDXID") == "SPDXRef-DOCUMENT" and
              re.fullmatch(r"SPDX-2\.[0-9]+", str(predicate.get("spdxVersion"))), "Expected an SPDX 2.x document")
        items = predicate.get("packages", []) + predicate.get("files", [])
        check(items and all(isinstance(item.get("SPDXID"), str) and (item.get("name") or item.get("fileName"))
                            for item in items), "SPDX build inventory is missing packages or files")
    elif kind == "https://cyclonedx.org/bom":
        check(predicate.get("bomFormat") == "CycloneDX" and
              re.fullmatch(r"1\.[0-9]+", str(predicate.get("specVersion"))), "Expected a CycloneDX 1.x document")
        items = predicate.get("components", [])
        check(items and all(item.get("type") and item.get("name") for item in items),
              "CycloneDX build inventory is missing components")
    else:
        raise ReleaseError("Expected a CycloneDX or SPDX build SBOM")


def signature(key, signing=False):
    args = (["-sign", key, "-out", SIGNATURE] if signing else ["-verify", key, "-signature", SIGNATURE])
    result = subprocess.run(["openssl", "dgst", "-sha256", *args, SBOM], stdin=subprocess.DEVNULL, timeout=60)
    check(result.returncode == 0, "Could not sign the build SBOM" if signing else
          "SBOM signature does not verify with the trusted public key")



@contextmanager
def aks(config):
    with tempfile.TemporaryDirectory(prefix="aks-release-") as directory:
        path = str(Path(directory) / "config")
        env = dict(os.environ, KUBECONFIG=path)
        subprocess.run(["az", "aks", "get-credentials", "--subscription", config["subscription"],
                        "--resource-group", config["resourceGroup"], "--name", config["cluster"],
                        "--format", "exec", "--file", path], check=True, env=env, timeout=90)
        subprocess.run(["kubelogin", "convert-kubeconfig", "--login", "azurecli", "--kubeconfig", path],
                       check=True, env=env, timeout=30)
        yield Cluster(config, env)


class Cluster:
    def __init__(self, config, environment):
        self.config = config
        self.environment = environment

    def kubectl(self, *args, timeout=45):
        return subprocess.check_output(["kubectl", "--namespace", self.config["namespace"],
                                        f"--request-timeout={timeout}s", *args],
                                       env=self.environment, timeout=timeout + 5)

    def deployment(self, name):
        return json.loads(self.kubectl("get", "deployment", name, "-o", "json"))

    def snapshot(self, obj):
        spec, meta = obj["spec"], obj["metadata"]
        matches = [(i, c) for i, c in enumerate(spec["template"]["spec"]["containers"])
                   if c["name"] == self.config["container"]]
        check(len(matches) == 1 and not spec.get("paused") and spec.get("replicas", 1) > 0,
              f"{meta['name']} must be an active Deployment with the selected container")
        index, container = matches[0]
        return dict(name=meta["name"], uid=meta["uid"], generation=meta["generation"],
                    index=index, image=container["image"])

    def update(self, snapshot, image):
        base = f"/spec/template/spec/containers/{snapshot['index']}"
        tests = {"/metadata/uid": snapshot["uid"], "/metadata/generation": snapshot["generation"],
                 base + "/name": self.config["container"], base + "/image": snapshot["image"]}
        patch = [dict(op="test", path=k, value=v) for k, v in tests.items()]
        patch.append(dict(op="replace", path=base + "/image", value=image))
        result = json.loads(self.kubectl("patch", "deployment", snapshot["name"], "--type=json",
                                        "--patch", json.dumps(patch), "-o", "json"))
        return self.snapshot(result)

    def wait(self, snapshot):
        self.kubectl("rollout", "status", "deployment/" + snapshot["name"], "--timeout=5m", timeout=315)
        self.current(snapshot)

    def current(self, snapshot):
        obj = self.deployment(snapshot["name"])
        check(self.snapshot(obj) == snapshot, f"{snapshot['name']} changed after the recorded revision")
        return obj

    def probe(self, snapshot):
        obj = self.current(snapshot)
        replicas = obj["spec"]["replicas"]
        status = obj["status"]
        check(status.get("observedGeneration") == snapshot["generation"] and
              all(status.get(field) == replicas for field in ("replicas", "updatedReplicas", "availableReplicas")),
              "Canary rollout is incomplete")
        labels = obj["spec"]["selector"]["matchLabels"]
        selector = ",".join(f"{key}={value}" for key, value in sorted(labels.items()))

        def owned(resource, parents):
            items = json.loads(self.kubectl("get", resource, "-l", selector, "-o", "json"))["items"]
            return [item for item in items if not item["metadata"].get("deletionTimestamp") and
                    any(owner.get("controller") and owner["uid"] in parents
                        for owner in item["metadata"].get("ownerReferences", []))]

        sets = owned("replicasets", {snapshot["uid"]})
        pods = owned("pods", {s["metadata"]["uid"] for s in sets})
        check(len(pods) == replicas, "Unexpected number of live canary Pods")
        probe = self.config["probe"]
        results = []
        for pod in pods:
            meta = pod["metadata"]
            check(any(c["name"] == self.config["container"] and c["image"] == snapshot["image"]
                      for c in pod["spec"]["containers"]) and
                  any(c["type"] == "Ready" and c["status"] == "True" for c in pod["status"].get("conditions", [])),
                  "Canary Pod is unready or runs a different release")
            endpoint = (f"/api/v1/namespaces/{self.config['namespace']}/pods/"
                        f"{meta['name']}:{probe['port']}/proxy{probe['path']}")
            body = self.kubectl("get", "--raw", endpoint, timeout=15)
            check(body == probe["expectedBody"].encode(), f"Application probe failed on {meta['name']}")
            results.append(dict(pod=meta["name"], uid=meta["uid"], responseSha256=hashlib.sha256(body).hexdigest()))
        self.current(snapshot)
        return {"time": int(time.time()), "pods": results}


def prepare(cluster, config):
    stable, canary = (cluster.deployment(config[key]) for key in ("stable", "canary"))
    selectors = [obj["spec"]["selector"].get("matchLabels", {}) for obj in (stable, canary)]
    check(any(k in selectors[1] and selectors[1][k] != v for k, v in selectors[0].items()),
          "Stable and canary selectors must have disjoint label values")
    stable, canary = cluster.snapshot(stable), cluster.snapshot(canary)
    check(stable["image"] != config["image"], "Stable already specifies the candidate image")
    cluster.wait(stable)
    cluster.wait(canary)
    if canary["image"] != config["image"]:
        changed = cluster.update(canary, config["image"])
        write_json(OWNERSHIP, {"before": canary, "after": changed, "configSha256": sha(CONFIG)})
        canary = changed
    cluster.wait(canary)
    samples = [cluster.probe(canary)]
    time.sleep(10)
    samples.append(cluster.probe(canary))
    cluster.current(stable)
    write_json(RECEIPT, {"stable": stable, "canary": canary, "samples": samples,
                         "image": config["image"], "configSha256": sha(CONFIG), "sbomSha256": sha(SBOM)})


def revert_canary(cluster):
    if OWNERSHIP.is_file():
        record = document(OWNERSHIP)
        check(record["configSha256"] == sha(CONFIG), "Release configuration changed")
        before, after = record["before"], record["after"]
        cluster.wait(cluster.update(after, before["image"]))


def promote(cluster, config, approved, reviewer):
    check(re.fullmatch(r"[0-9a-f]{64}", approved or "") and sha(RECEIPT) == approved,
          "Approval does not identify this canary report")
    check(isinstance(reviewer, str) and reviewer.strip(), "Missing Jenkins approval identity")
    receipt = document(RECEIPT)
    check(receipt["configSha256"] == sha(CONFIG) and receipt["sbomSha256"] == sha(SBOM)
          and receipt["image"] == config["image"], "Approval refers to different release inputs")
    cluster.probe(receipt["canary"])
    cluster.current(receipt["stable"])
    stable = cluster.update(receipt["stable"], config["image"])
    cluster.wait(stable)
    write_json(EVIDENCE / "promotion.json", {"approvedReportSha256": approved, "reviewer": reviewer, "stable": stable})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["sign", "prepare", "promote", "revert-canary"])
    args = parser.parse_args()
    config = configuration()
    EVIDENCE.mkdir(exist_ok=True)
    if args.phase == "revert-canary" and not OWNERSHIP.exists():
        return
    if args.phase != "revert-canary":
        verify_subject(config["image"])
        if args.phase == "sign":
            signature(os.environ["SBOM_SIGNING_KEY"], signing=True)
        signature(os.environ["SBOM_PUBLIC_KEY"])
    if args.phase == "sign":
        return
    with aks(config) as cluster:
        if args.phase == "prepare":
            prepare(cluster, config)
        elif args.phase == "promote":
            promote(cluster, config, os.environ.get("APPROVED_REPORT_SHA256"), os.environ.get("APPROVED_BY"))
        else:
            revert_canary(cluster)


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, KeyError, AttributeError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Release stopped: {exc}")
