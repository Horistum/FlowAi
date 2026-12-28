# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Local navigation and focused regression checks. Never selects or promotes work."""

import argparse
import json
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
# These are starting points for an edit. Full CI owns acceptance.
CHECKS = {
    "architecture": ("semantic_kernel_isolation", "compiler_isolation"),
    "adapters": ("adapter_isolation", "product_isolation"),
    "semantics": ("partial_operation_order", "scoped_operation_order", "operation_repair_identity"),
    "authoring": ("retry_placement_evidence", "source_regions", "handler_activation"),
    "evaluation": ("authoring_measurement", "authoring_checks", "authoring_replays", "live_authoring_workflow",
                   "compare_authoring_providers", "heldout_separation", "installed_proof_workers"),
}


def owners(root, paths):
    """Report manifest claims only. Actual compiler inputs require the Gradle ownership gate."""
    root = root.resolve()
    sources = {}
    for path in paths:
        if Path(path).is_absolute() or ".." in Path(path).parts:
            raise ValueError(f"Expected a relative file path: {path}")
        resolved = root / path
        if resolved.resolve() != resolved or not resolved.is_file():
            raise ValueError(f"Expected a file in the checkout: {path}")
        sources[resolved.relative_to(root).as_posix()] = []

    for manifest in sorted((root / "gradle").glob("*-sources.txt")):
        if manifest.resolve() != manifest or not manifest.is_file():
            raise ValueError(f"Unsafe manifest: {manifest.name}")
        prefix = "tools/" if manifest.name == "authoring-host-sources.txt" else "src/main/kotlin/"
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if prefix != "tools/":
                line = line.strip()
            if not line or line.startswith("#"):
                continue
            filename = prefix + line
            if filename in sources:
                sources[filename].append(manifest.relative_to(root).as_posix())

    for path, claims in sources.items():
        if len(claims) > 1:
            raise ValueError(f"Conflicting source claims for {path}: {claims}")
        if path.startswith("src/main/kotlin/") and path.endswith(".kt") and not claims:
            raise ValueError(f"Unclaimed Kotlin source: {path}")
    return sources


def selected_modules(groups):
    return list(dict.fromkeys("test_" + name for group in groups for name in CHECKS[group]))


def check(groups):
    modules = selected_modules(groups)
    print("Focused tooling checks only:", ", ".join(modules), file=sys.stderr, flush=True)
    tests = ROOT / "tools" / "tests"
    previous = sys.path.copy()
    try:
        sys.path.insert(0, str(tests))
        suite = unittest.TestSuite()
        for module in modules:
            if not (tests / (module + ".py")).is_file():
                raise ValueError(f"Missing test module: {module}")
            batch = unittest.TestLoader().loadTestsFromName(module)
            if not batch.countTestCases():
                raise ValueError(f"No tests in {module}")
            suite.addTests(batch)
        result = unittest.TextTestRunner().run(suite)
        return 0 if result.wasSuccessful() and len(result.skipped) < result.testsRun else 1
    finally:
        sys.path[:] = previous


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("context", help="Resolve current authoring handoff and evidence pointers")
    owner = commands.add_parser("owners", help="Look up Kotlin and installed authoring host sources")
    owner.add_argument("paths", nargs="+", help="Paths relative to the repository root")
    tests = commands.add_parser("check", help="Run selected offline Python regressions")
    tests.add_argument("groups", nargs="+", choices=sorted(CHECKS))
    tests.add_argument("--list", action="store_true", help="List selected modules without running")
    args = parser.parse_args()
    try:
        if args.action == "check":
            if not args.list:
                return check(args.groups)
            data = selected_modules(args.groups)
        elif args.action == "owners":
            data = owners(ROOT, args.paths)
        else:
            from authoring_context import context
            data = context(ROOT)
        print(json.dumps(data, indent=2))
    except (ImportError, OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Unavailable: {error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
