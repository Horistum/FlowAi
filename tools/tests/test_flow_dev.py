# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

from contextlib import redirect_stderr
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    import flow_dev
finally:
    sys.path.pop(0)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.name = "org/flowlang/a/Item.kt"
        self.source = "src/main/kotlin/" + self.name
        self.host = "tools/authoring_host/export.py"
        self.manifest = "gradle/extra-sources.txt"
        self.write(self.source)
        self.write(self.host)
        self.write(self.manifest, f"# declared owner\n  {self.name}  \n")
        self.write("gradle/authoring-host-sources.txt", "authoring_host/export.py\n")

    def write(self, name, body=""):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")

    def test_exact_claims_and_unlisted_files(self):
        self.write("examples/export.py")
        result = flow_dev.owners(self.root, [self.source, self.host, "examples/export.py"])
        self.assertEqual(result, {self.source: [self.manifest],
                                  self.host: ["gradle/authoring-host-sources.txt"],
                                  "examples/export.py": []})

    def test_ambiguous_and_missing_kotlin_claims(self):
        self.write("gradle/another-sources.txt", self.name)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            flow_dev.owners(self.root, [self.source])
        self.write("gradle/another-sources.txt", "org/flowlang/b/*.kt")
        other = self.source.replace("/a/", "/b/")
        self.write(other)
        with self.assertRaisesRegex(ValueError, "Unclaimed"):
            flow_dev.owners(self.root, [other])

    def test_unavailable_paths_and_symbolic_redirects(self):
        (self.root / "alias.kt").symlink_to(self.root / self.source)
        for path in ["../other", str(self.root / self.source), "missing", "alias.kt", "gradle"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                flow_dev.owners(self.root, [path])
        (self.root / "gradle/link-sources.txt").symlink_to(self.root / self.manifest)
        with self.assertRaisesRegex(ValueError, "Unsafe manifest"):
            flow_dev.owners(self.root, [self.host])


class FocusedChecksTests(unittest.TestCase):
    def test_preview_deduplicates_and_does_not_run_tests(self):
        result = subprocess.run(
            [sys.executable, "-B", "-S", str(flow_dev.ROOT / "tools/flow_dev.py"),
             "check", "architecture", "architecture", "--list"],
            capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), flow_dev.selected_modules(["architecture"]))
        self.assertFalse(result.stderr)

    def test_missing_empty_failed_or_skipped_suite_cannot_pass(self):
        before = sys.path.copy()
        with tempfile.TemporaryDirectory() as work, patch.object(flow_dev, "ROOT", Path(work)), \
                patch.dict(flow_dev.CHECKS, {"trial": ("probe",)}), redirect_stderr(StringIO()):
            with self.assertRaisesRegex(ValueError, "Missing test module"):
                flow_dev.check(["trial"])
            tests = Path(work) / "tools/tests"
            tests.mkdir(parents=True)
            (tests / "test_probe.py").touch()
            with patch.object(unittest.TestLoader, "loadTestsFromName", return_value=unittest.TestSuite()):
                with self.assertRaisesRegex(ValueError, "No tests"):
                    flow_dev.check(["trial"])
            for probe, code in [(lambda: self.fail("control"), 1),
                                (lambda: self.skipTest("unavailable"), 1), (lambda: None, 0)]:
                suite = unittest.TestSuite([unittest.FunctionTestCase(probe)])
                with patch.object(unittest.TestLoader, "loadTestsFromName", return_value=suite):
                    self.assertEqual(flow_dev.check(["trial"]), code)
        self.assertEqual(sys.path, before)

    def test_local_workflow_links_and_check_commands(self):
        root = flow_dev.ROOT
        index = (root / "AGENTS.md").read_text(encoding="utf-8")
        links = re.findall(r"\((\.agents/skills/flowai-[a-z-]+/SKILL\.md)\)", index)
        groups = set()
        for link in links:
            path = root / link
            _, header, body = path.read_text(encoding="utf-8").split("---\n", 2)
            metadata = yaml.safe_load(header)
            self.assertEqual(metadata["name"], path.parent.name)
            self.assertTrue(metadata["description"].strip())
            interface = yaml.safe_load((path.parent / "agents/openai.yaml").read_text(encoding="utf-8"))
            self.assertIn("$" + metadata["name"], interface["interface"]["default_prompt"])
            commands = re.findall(r"`python3 -B tools/flow_dev\.py check ([a-z -]+)`", body)
            self.assertTrue(commands, link)
            for command in commands:
                groups.update(command.split())
        self.assertEqual(groups, set(flow_dev.CHECKS))
        for module in flow_dev.selected_modules(groups):
            self.assertTrue((root / "tools/tests" / (module + ".py")).is_file(), module)
