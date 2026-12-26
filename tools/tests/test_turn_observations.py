# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Synthetic pipe, dispatch binding and disclosure tests. No model or private portfolio required."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import TestCase

import test_catalog_author as catalog

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import compare_authoring_providers as compare
from authoring_host import observations, transport
from authoring_host.contracts import HostError, canonical, digest, loads
from authoring_host.presentation import load_session
from catalog_diagnostics import Decision, Phase, observe_catalog, record_decision
from catalog_inference import TurnUsage


# Only the decoder is synthetic. The real provider reads its ordinary payload
# from stdin, validates the weights, issues model calls and serializes its reply.
PEER = """
import sys, types
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import local_gguf
def complete(**options):
    n = options["max_tokens"]
    return dict(id="synthetic", usage=dict(prompt_tokens=7, completion_tokens=n),
                choices=[dict(finish_reason="length", message=dict(content="private prefix"))])
grammar = types.SimpleNamespace(from_json_schema=lambda *a, **k: object())
llm = types.SimpleNamespace(create_chat_completion=complete)
sys.modules["llama_cpp"] = types.SimpleNamespace(LlamaGrammar=grammar, Llama=lambda **k: llm)
print("private diagnostics", file=sys.stderr)
local_gguf.generate(Path(sys.argv[2]), "composed-v2")
"""


class TurnObservationTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        model = self.root / "example.gguf"
        model.write_bytes(b"synthetic")
        self.model = "sha256:" + digest(model.read_bytes())
        self.argv = [sys.executable, "-I", "-c", PEER, str(ROOT / "examples/goal-authoring"), str(model)]
        self.budget = dict(maxInputTokensPerCall=150000, maxOutputTokensPerCall=4096,
                           maxTotalTokens=462288, maxCostMicrousd=0, inputMicrousdPerMillionTokens=0,
                           outputMicrousdPerMillionTokens=0)

    def test_subprocess_observer_does_not_change_stdout_or_receive_stderr(self):
        request = canonical(dict(catalog.inputs(), schema="command-reasoning/v2", model=self.model, effect_id="effect"))
        plain = transport.invoke(self.argv, request, 10, {})
        counted = transport.invoke(self.argv, request, 10, {}, observe=True)
        self.assertEqual((0, 0), (plain["returncode"], counted["returncode"]))
        self.assertNotIn("observation", plain)
        self.assertEqual(plain["stdout"], counted["stdout"])
        attempt = dict(id="effect", responseSha256=digest(plain["stdout"]), usage=loads(plain["stdout"])["usage"])
        frame = observations.validated(counted["observation"], attempt, self.budget)
        self.assertNotIn(b"private", counted["observation"])
        self.assertEqual([[Phase.INVENTORY, 2, 14, 180, 180, 2, 0, 1, 0]], frame["phases"])

    def test_installed_host_keeps_only_validated_local_receipts_when_enabled(self):
        installed = self.root / "bin"
        for name in ["flow-author", *(ROOT / "gradle/authoring-host-sources.txt").read_text().splitlines()]:
            (installed / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "tools" / name, installed / name)
        peer = Path(__file__).resolve().with_name("fixtures") / "authoring_peer.py"
        compiler = self.root / "compiler.py"
        compiler.write_text("import json,sys,runpy\nif sys.argv[1:] == ['compiler','catalog']:\n"
                            "    print('===== FLOW STANDARD INTENT CATALOG =====')\n"
                            f"    print(json.dumps({catalog.inputs()['input']['capabilityCatalog']!r}))\n"
                            f"elif sys.argv[1:] == ['compiler','modules','--bindings','--contracts',{str(ROOT)!r}]:\n"
                            "    print('===== FLOW MODULE BINDING CHOICES =====')\n    print('[]')\n"
                            f"else: runpy.run_path({str(peer)!r}, run_name='__main__')\n")
        config = dict(formatVersion=1, compiler=dict(argv=[sys.executable, str(compiler), "compiler"],
                                                     commit="c" * 40, contracts=str(ROOT)), budget=self.budget,
                      provider=dict(id="local-gguf", model=self.model, version="demo", evidenceKind="live",
                                    credentialEnv=[], includeModuleBindings=True, argv=self.argv))
        settings = self.root / "author.json"
        settings.write_bytes(canonical(config))
        for observed in (False, True):
            root = self.root / str(observed)
            proc = subprocess.run([sys.executable, "-E", "-s", "flow-author", "plan", "Sample private-12.",
                                   "--config", settings, "--out", root], cwd=installed, timeout=30, capture_output=True,
                                  env={**os.environ, "FLOW_AUTHORING_COUNT_TURNS": "1" if observed else "0"})
            self.assertEqual(4, proc.returncode, proc.stderr)
            state = load_session(root)
            self.assertEqual("provider-cannot-plan", state["status"])
            self.assertNotIn(b"private diagnostics", proc.stdout + proc.stderr)
            frames = compare._verified_observations(root, state["files"], state["attempts"], self.budget)
            self.assertEqual(observed, frames[0] is not None)
            self.assertEqual(observed, (root / "attempt-000/turn-observations.json").exists())
            if observed:
                self.assertEqual(2, frames[0][0]["inventory"].turns)

    def test_deadlines_size_and_process_errors_do_not_publish_partial_receipts(self):
        prefix = 'import os,sys,time; fd=int(os.environ["FLOW_AUTHORING_COUNTER_FD"]); '
        cases = [('os.write(fd,b"x"*1000000)', 5, "process-output-limit"),
                 ('os.write(fd,b"x"); time.sleep(8)', .2, "process-timeout"),
                 ('os.write(fd,b"x"); sys.exit(5)', 5, None)]
        for code, timeout, failure in cases:
            with self.subTest(failure=failure):
                result = transport.invoke([sys.executable, "-I", "-c", prefix + code], b"", timeout, {}, observe=True)
                self.assertEqual(failure, result["failure"])
                self.assertNotIn("observation", result)
                if not failure:
                    self.assertEqual(5, result["returncode"])
        with self.assertRaises(HostError):
            transport.invoke(self.argv, b"", 3, {"DUMMY_TOKEN": "secret"}, observe=True)

    def test_private_frame_codes_match_the_independent_vocabulary(self):
        def name(code):
            word = code.name.title().replace("_", "")
            return word[0].lower() + word[1:]
        for labels, enum, count in ((compare.TURN_PHASES, Phase, observations.PHASE_COUNT),
                                    (compare.DECISIONS, Decision, observations.EVENT_COUNT)):
            self.assertEqual(count, len(labels))
            self.assertEqual(tuple(name(enum(i)) for i in range(count)), labels)

    def test_instrumentation_is_dispatch_scoped_and_phase_keys_cannot_capture_data(self):
        record_decision(Decision.INPUT_CONFLICT)
        with observe_catalog() as outer:
            outer(TurnUsage("private input", 120, 21, 21, True, False))
            for n in range(3):
                outer(TurnUsage("workflow drafting", 100, 8, 100, True, False, enlarged=n == 2))
            with self.assertRaises(ValueError), observe_catalog() as other:
                record_decision(Decision.INPUT_CONFLICT)
                raise ValueError("private message")
            record_decision(Decision.RETRY_RESOLVED)
            with self.assertRaises(TypeError):
                record_decision("private")
        record_decision(Decision.INPUT_AMBIGUOUS)
        self.assertEqual({Decision.INPUT_CONFLICT: 1}, other.events)
        self.assertEqual({Decision.RETRY_RESOLVED: 1}, outer.events)
        self.assertEqual(1, outer.phases[Phase.OTHER][5])
        self.assertEqual(1, outer.phases[Phase.FINAL_DRAFT][7])
        self.assertNotIn("private", repr(outer.phases))

    def test_counter_mutations_and_cross_dispatch_frames_fail_closed(self):
        attempt = dict(id="test", responseSha256="a" * 64, usage=dict(input_tokens=34, output_tokens=89))
        row = [Phase.INVENTORY, 2, 34, 89, 180, 1, 0, 1, 0]
        frame = dict(formatVersion=3, effect="test", responseSha256="a" * 64,
                     phases=[row], events=[0] * len(Decision))
        data = canonical(frame)
        self.assertEqual(frame, observations.validated(data, attempt, self.budget))
        legacy = dict(frame, formatVersion=1, events=[0] * observations.LEGACY_EVENT_COUNT)
        legacy["events"][6] = 1
        self.assertEqual(legacy, observations.validated(canonical(legacy), attempt, self.budget))
        v2 = dict(frame, formatVersion=2, events=[0] * 13)
        self.assertEqual(v2, observations.validated(canonical(v2), attempt, self.budget))
        invalid = [canonical(dict(source, formatVersion=other)) for source in (legacy, v2, frame)
                   for other in (1, 2, 3, 4) if other != source["formatVersion"]]
        for source in (v2, frame):
            # Reserved codes cannot reappear, even in a correctly sized frame.
            modified = deepcopy(source)
            modified["events"][6] = 1
            invalid.append(canonical(modified))
        invalid.extend([data.replace(b'"effect":', b'"effect":"test","effect":'), data + data,
                        data + b" " * observations.MAX_FRAME])
        for field, value in (("effect", "private"), ("responseSha256", "b" * 64), ("formatVersion", True),
                             ("extra", []), ("phases", [row, row]), ("events", [0]), ("events", {"private": 2}),
                             ("events", [False] * len(Decision)), ("events", [65537] * len(Decision))):
            invalid.append(canonical({**frame, field: value}))
        for index, value in ((0, "private"), (0, 500), (1, 1), (2, 33), (3, 10), (4, 8000000),
                             (5, 0), (6, 2), (7, -1), (7, True), (8, 3)):
            changed = deepcopy(frame)
            changed["phases"][0][index] = value
            invalid.append(canonical(changed))
        for i, raw in enumerate(invalid):
            with self.subTest(i=i), self.assertRaisesRegex(HostError, "^Invalid turn observations$"):
                observations.validated(raw, attempt, self.budget)

    def test_only_a_real_prior_draft_cutoff_can_justify_a_larger_last_attempt(self):
        complete = observations.TurnCounts(1, 21, 33, 100, 0, 0, 0, 0)
        capped = complete._replace(outputTokens=100, capStops=1)
        widened = complete._replace(allowance=200, enlargedDrafts=1)
        phases = dict(initialDraft=capped, repairedDraft=complete, finalDraft=widened)
        compare._check_catalog_phases(phases)
        for mutation in (dict(initialDraft=complete), dict(initialDraft=capped._replace(outputTokens=99)),
                         dict(repairedDraft=complete._replace(earlyStops=1)), dict(repairedDraft=widened),
                         dict(finalDraft=widened._replace(allowance=100)),
                         dict(finalDraft=widened._replace(allowance=201)),
                         dict(finalDraft=widened._replace(enlargedDrafts=0))):
            with self.subTest(mutation=mutation), self.assertRaises(HostError):
                compare._check_catalog_phases(phases | mutation)
