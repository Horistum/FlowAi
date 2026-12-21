# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Keep SQLite connections in host tools, verifiers and fixtures deterministically closed."""
import ast
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("tools", "examples", "verification")

sys.path.insert(0, str(ROOT / "tools"))
from verify_run_evidence import LocalWork


def bare_connection_contexts(source, name):
    """The sqlite3 connection context manager only commits or rolls back; it never closes."""
    found = []
    for node in ast.walk(ast.parse(source, name)):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                call = item.context_expr
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "connect"
                        and isinstance(call.func.value, ast.Name) and call.func.value.id == "sqlite3"):
                    found.append(f"{name}:{call.lineno}")
    return found


class SqliteConnectionHygieneTests(unittest.TestCase):
    def test_connection_contexts_are_closed(self):
        found = []
        for folder in SCANNED:
            for path in sorted((ROOT / folder).rglob("*.py")):
                found += bare_connection_contexts(path.read_text(encoding="utf-8"), str(path.relative_to(ROOT)))
        self.assertEqual([], found, "Use `with closing(sqlite3.connect(...)) as db, db:` so the connection is closed")

    def test_recovery_closes_handles_on_failure_and_after_backup(self):
        connect = sqlite3.connect
        handles = []

        def observe(*args, **kwargs):
            connection = connect(*args, **kwargs)
            handles.append(connection)
            return connection

        def assert_closed():
            self.assertTrue(handles)
            for db in handles:
                with self.assertRaises(sqlite3.ProgrammingError):
                    db.execute("SELECT 1")
            handles.clear()

        with tempfile.TemporaryDirectory() as directory, patch.object(sqlite3, "connect", observe):
            fixture = LocalWork("data-recovery", Path(directory))
            assert_closed()
            with self.assertRaises(RuntimeError):
                fixture.inspect()
            assert_closed()
            fixture.repair()
            self.assertEqual(2, len(handles))
            assert_closed()
            self.assertEqual({"ready": True}, fixture.inspect())
            assert_closed()

    def test_detector_distinguishes_bare_and_closed_contexts(self):
        bare = "import sqlite3\nwith sqlite3.connect(':memory:') as db:\n    db.execute('SELECT 1')\n"
        closed = ("from contextlib import closing\nimport sqlite3\n"
                  "with closing(sqlite3.connect(':memory:')) as db, db:\n    db.execute('SELECT 1')\n")
        self.assertEqual(["sample.py:2"], bare_connection_contexts(bare, "sample.py"))
        self.assertEqual([], bare_connection_contexts(closed, "sample.py"))


if __name__ == "__main__":
    unittest.main()
