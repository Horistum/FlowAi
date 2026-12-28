# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise the installed proof scheduler with independent, synthetic checks."""
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from io import StringIO
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_authoring_host as host


def _probe(name, peer, root, cli):
    # A serial implementation cannot pass this rendezvous even on a fast host.
    with (root / name).open("x") as marker:
        marker.write(str(os.getpid()))
    deadline = monotonic() + 10
    while not (root / peer).exists():
        if monotonic() >= deadline:
            raise TimeoutError("Second worker never started")
        sleep(0.01)
    print(name, cli.read_text())
    if (root / f"fail-{name}").exists():
        raise AssertionError(f"failure in {name}")


class InstalledProofWorkersTests(unittest.TestCase):
    def test_default_order_and_infrastructure_only_do_not_start_workers(self):
        order = []

        def corpus(root, cli, *, infrastructure_only=False):
            order.append("infrastructure" if infrastructure_only else "corpus")

        with patch.object(host, "ProcessPoolExecutor", side_effect=AssertionError), \
                patch.object(host, "_verify_corpus", corpus), \
                patch.object(host, "_verify_integrations", lambda *_: order.append("integrations")), \
                redirect_stderr(StringIO()) as timing:
            host.verify(".", "cli")
            host.verify(".", "cli", infrastructure_only=True, workers=2)
            for count in (0, 3):
                with self.assertRaises(ValueError):
                    host.verify(".", "cli", workers=count)
        self.assertEqual(["corpus", "integrations", "infrastructure"], order)
        self.assertIn("corpus elapsed", timing.getvalue())
        self.assertIn("integrations elapsed", timing.getvalue())

    def test_parallel_checks_preserve_both_reports_and_all_failures(self):
        names = ("corpus", "integrations")
        for failures in ((), names[:1], names[1:], names):
            with self.subTest(failures=failures), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                cli = root / "cli"
                cli.write_text("same installation")
                for name in failures:
                    (root / f"fail-{name}").touch()
                with patch.object(host, "_verify_corpus", partial(_probe, *names)), \
                        patch.object(host, "_verify_integrations", partial(_probe, *reversed(names))), \
                        redirect_stdout(StringIO()) as reports, redirect_stderr(StringIO()) as diagnostics:
                    if failures:
                        with self.assertRaisesRegex(RuntimeError, "Installed proofs failed: " + ", ".join(failures) + "$"):
                            host.verify(root, cli, workers=2)
                    else:
                        host.verify(root, cli, workers=2)
                self.assertEqual([f"{name} same installation" for name in names], reports.getvalue().splitlines())
                pids = {int((root / name).read_text()) for name in names}
                self.assertEqual(2, len(pids))
                self.assertNotIn(os.getpid(), pids)
                for name in failures:
                    self.assertIn(f"failure in {name}", diagnostics.getvalue())
