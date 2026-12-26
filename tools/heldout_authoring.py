# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Generate fresh evaluation data after the provider revision has been fixed.

Only the evaluator consumes this output. No provider, prompt builder or
capability parser is imported here. Archive the resulting JSON for replay.
"""
from itertools import pairwise
import json
from pathlib import Path
import random
import secrets
import string


def identifier(rng):
    stem = "".join(rng.choices(string.ascii_lowercase, k=8))
    return f"{stem}-{rng.getrandbits(48):012x}"


def commands(rng, index, order):
    resource, recipient = identifier(rng), identifier(rng)
    wording = {
        "VERIFY": (f"Inspect {resource}.", f"Zkontroluj {resource}."),
        "NOTIFY": (f"Notify {recipient}.", f"Upozorni {recipient}."),
        "APPROVE": ("Obtain human authorization.", "Vyžádej si souhlas člověka."),
    }
    checks = {"launch": {"kind": "trigger-kinds", "kinds": []}}
    for n, (left, right) in enumerate(pairwise(order)):
        checks[f"order-{n}"] = {"kind": "before", "before": {"capability": left},
                                "after": {"capability": right}}
    for name, field, value in (("VERIFY", "resource", resource), ("NOTIFY", "to", recipient)):
        checks[f"input-{field}"] = {"kind": "literal-parameter", "selector": {"capability": name},
                                   "parameter": field, "expected": value}
    return {
        "id": f"blind-chain-{index}",
        "goals": [" ".join(wording[name][lang] for name in order) for lang in range(2)],
        "counts": dict.fromkeys(order, 1),
        "allowedParameters": {"VERIFY": ["resource"], "NOTIFY": ["to"], "APPROVE": []},
        "checks": checks,
    }


def exhaustion(rng):
    resource, recipient = identifier(rng), identifier(rng)
    count, delay = rng.randint(2, 9), rng.randint(11, 45)
    work = {"capability": "VERIFY", "parameters": {"resource": resource}}
    handler = {"capability": "NOTIFY", "parameters": {"to": recipient}}
    return {
        "id": "blind-exhaustion",
        "goals": [
            f"Inspect {resource}. Make at most {count} attempts, {delay} seconds apart. "
            f"Only after the last failure notify {recipient} and keep the run failed.",
            f"Zkontroluj {resource}. Celkem {count} pokusů s odstupem {delay} sekund. "
            f"Pouze po selhání posledního pokusu upozorni {recipient} a ponech běh neúspěšný.",
        ],
        "declaredCounts": {"VERIFY": 1, "NOTIFY": 1},
        "allowedParameters": {"VERIFY": ["resource"], "NOTIFY": ["to"]},
        "checks": {
            "launch": {"kind": "trigger-kinds", "kinds": []},
            "bounds": {"kind": "retry-region", "operations": [work], "maxAttempts": count, "delaySeconds": delay},
            "outcome": {"kind": "failure-region", "protected": [work], "handler": [handler], "disposition": "PROPAGATE"},
        },
    }


def portfolio(seed):
    rng = random.Random(seed)
    order = ["VERIFY", "APPROVE", "NOTIFY"]
    rng.shuffle(order)
    tasks = [commands(rng, 1, order), commands(rng, 2, order[::-1]), exhaustion(rng)]
    return {"formatVersion": 1, "parameterAliases": {"VERIFY": {"resource": ["subject", "target"]}}, "scenarios": tasks}


def verify_separation(batch, directory):
    def normalized(goal):
        return " ".join(goal.split()).casefold()

    goals = [normalized(goal) for case in batch["scenarios"] for goal in case["goals"]]
    if len(set(goals)) != len(goals):
        raise ValueError("Duplicate holdout inputs.")
    for path in directory.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            public = {normalized(goal) for case in data.get("scenarios", []) for goal in case["goals"]}
            if public.intersection(goals):
                raise ValueError("A holdout input duplicates a development case.")


if __name__ == "__main__":
    import argparse
    import hashlib
    import sys

    parser = argparse.ArgumentParser(description="Generate an independent batch after provider selection.")
    parser.add_argument("--run-id", type=int, help="Reproduce the batch for a GitHub Actions run")
    parser.add_argument("--expect-sha256", help="Reject a changed batch before any model calls")
    args = parser.parse_args()
    if args.run_id is not None and not 0 < args.run_id < 10**19:
        parser.error("Expected a positive workflow run ID")
    if args.expect_sha256 is not None and args.run_id is None:
        parser.error("A replay requires the original run ID")
    batch = portfolio(args.run_id if args.run_id is not None else secrets.randbits(256))
    verify_separation(batch, Path(__file__).resolve().parents[1] / "conformance/goal-scenarios")
    payload = (json.dumps(batch, ensure_ascii=False, indent=2) + "\n").encode()
    if args.expect_sha256 is not None and hashlib.sha256(payload).hexdigest() != args.expect_sha256:
        parser.error("The regenerated portfolio differs from the original measurement")
    sys.stdout.buffer.write(payload)
