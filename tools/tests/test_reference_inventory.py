# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from authoring_host import release_reference as references
from authoring_host.contracts import HostError, MAX_BYTES


class ReferenceInventoryTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.work = Path(workspace.name)
        self.root = self.work / "kits"
        self.catalog = {}
        for index in range(5):
            name = f"experiment-{index}"
            folder = self.root / name
            folder.mkdir(parents=True)
            data = f"payload-{index}".encode()
            (folder / "result.bundle").write_bytes(data)
            (folder / "unlisted").write_bytes(b"skip")
            self.catalog[name] = dict(target=f"engine-{index % 4}", files=["result.bundle"],
                                      description=f"Reviewed for cycle {index}")
        self.write()
        install = patch.object(references, "ROOT", self.root)
        install.start()
        self.addCleanup(install.stop)

    def write(self):
        (self.root / "catalog.json").write_text(json.dumps(self.catalog))

    def test_only_selected_members_can_be_copied_even_when_kits_share_a_target(self):
        for name, row in self.catalog.items():
            session, out = self.work / name, self.work / ("out-" + name)
            state = references.offer(session, name)
            view = references.view(session, state)
            self.assertEqual(view["targetOptions"], [row["target"]])
            self.assertEqual(view["description"], row["description"])
            with self.assertRaises(HostError):
                references.materialize(session, "other", out)
            self.assertFalse(out.exists())
            references.materialize(session, row["target"], out)
            self.assertEqual([path.name for path in out.iterdir()], row["files"])
            self.assertEqual((out / "result.bundle").read_bytes(),
                             (self.root / name / "result.bundle").read_bytes())

    def test_review_binds_the_original_target_description_and_member_list(self):
        name = "experiment-0"
        session = self.work / "session"
        state = references.offer(session, name)
        row = self.catalog[name]
        for key, changed in (("target", "another"), ("description", "A different bundle"),
                             ("files", ["result.bundle", "unlisted"])):
            with self.subTest(key=key):
                self.catalog[name] = {**row, key: changed}
                self.write()
                with self.assertRaises(HostError):
                    references.view(session, state)
                with self.assertRaises(HostError):
                    references.materialize(session, self.catalog[name]["target"], self.work / "out")
                self.assertFalse((self.work / "out").exists())

    def test_only_the_selected_package_supplies_payloads_but_packaging_checks_every_entry(self):
        first, other = "experiment-0", "experiment-4"
        # These two bundles share a target. A broken sibling must neither
        # supply a replacement file nor prevent reviewing the selected one.
        (self.root / other / "result.bundle").unlink()
        with self.assertRaises(HostError):
            references.installed_kits(self.root)
        with self.assertRaises(HostError):
            references.offer(self.work / "missing", other)
        session = self.work / "session"
        references.offer(session, first)
        references.materialize(session, self.catalog[first]["target"], self.work / "result")
        self.assertEqual((self.work / "result/result.bundle").read_bytes(), b"payload-0")

    def test_the_limit_applies_to_the_sum_of_members_in_one_bundle(self):
        for key in self.catalog:
            (self.root / key / "result.bundle").write_bytes(b"x" * (MAX_BYTES // 4))
        self.assertEqual(set(references.installed_kits(self.root)), set(self.catalog))
        name = "experiment-1"
        (self.root / name / "extra").write_bytes(b"x" * (3 * MAX_BYTES // 4 + 1))
        self.catalog[name]["files"].append("extra")
        self.write()
        with self.assertRaises(HostError):
            references.offer(self.work / "session", name)
        self.assertFalse((self.work / "session").exists())

    def test_strict_inventory_and_confined_file_access(self):
        name = "experiment-0"
        row = self.catalog[name]
        for extra in ({"files": []}, {"files": ["../catalog.json"]}, {"files": ["/tmp/out"]},
                      {"files": ["result.bundle", "RESULT.BUNDLE"]}, {"files": ["not\\local"]},
                      {"target": " "}, {"target": None}, {"description": "changed\nmessage"},
                      {"script": "unexpected"}):
            with self.subTest(extra=extra):
                self.catalog[name] = {**row, **extra}
                self.write()
                with self.assertRaises(HostError):
                    references.offer(self.work / "session", name)
                self.assertFalse((self.work / "session").exists())
        self.catalog[name] = row
        self.write()
        member = self.root / name / "result.bundle"
        member.write_bytes(b"a" * (MAX_BYTES + 1))
        with self.assertRaises(HostError):
            references.offer(self.work / "session", name)
        member.unlink()
        member.symlink_to(self.root / "catalog.json")
        with self.assertRaises(HostError):
            references.offer(self.work / "session", name)
        self.assertFalse((self.work / "session").exists())
