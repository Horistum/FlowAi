# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Constrain inference to compatible catalog actions and mutate the compiled source tree."""
from copy import deepcopy
import json
import random
import sys
import types
import unittest
from unittest.mock import patch

from test_catalog_author import grammar_stub, inputs
from catalog_author import catalog_completion
from operation_graph import bound_program, check_program
from source_control_review import handler_outcome
from source_guards import guarded_program
from staged_profile import StagedDialogue


def inventory(text, module):
    payload = inputs()
    payload["input"]["request"]["userText"] = text

    def action(name, **fields):
        return dict(uses=module + "." + name, capabilities=["OBSERVE"], inputs=fields, requiredInputs=list(fields),
                    outputs={}, sensitiveInputs=[], additionalParams=False, requiredSystemConfig={"external": []},
                    literalKinds={kind: [kind] for kind in set(fields.values())}, continuity=dict(requires=[], provides=[]))

    payload["input"]["capabilityCatalog"] = [dict(capability="OBSERVE", description="Use a declared operation",
        requiredParams=[], optionalParams=[], bindingOnlyParams=[], requiredDesignQuestions=[], loweringStrategy="standard")]
    payload["input"]["moduleBindings"] = [action("erase", target="text"), action("observe", method="text", path="text"),
                                           action("store", desk="text", count="number"), action("mirror", resource="text")]
    return payload


class GuardedSourceTests(unittest.TestCase):
    def test_a_transitive_action_is_never_consumed_as_a_continuation(self):
        prefix = "If enabled is true, mirror /data. On failure, mirror /backup and "
        for verb, ordinal in (("resume", "next"), ("recover", "next"), ("continue", "next"),
                              ("move", "next"), ("reanuda", "siguiente"), ("fortsetzen", "nächsten")):
            for article in ("", "the "):
                for resource in ("dataset", "transaction", "journal"):
                    text = f"{prefix}{verb} {article}{ordinal} {resource}."
                    with self.subTest(text=text):
                        session = StagedDialogue(inventory(text, "shadow"))
                        with self.assertRaises(ValueError):
                            guarded_program(session, lambda *_: self.fail("An action was lost before selection"))
        for policy in ("continue", "resume", "recover", "propagate the error"):
            with self.subTest(policy=policy):
                session = StagedDialogue(inventory(prefix + policy + ".", "shadow"))
                program, _ = guarded_program(session, lambda *_: {"then1": "shadow.mirror",
                                                                  "handler1": "shadow.mirror"})
                self.assertEqual("propagate" if policy == "propagate the error" else "recover",
                                 program[0].disposition)

    def test_free_text_changes_names_locales_order_and_scope_of_retries(self):
        rng = random.Random(431)
        languages = [
            ("If {} is true, ", "read", " then ", "Otherwise", "up to {} times, {} seconds apart",
             "On error", "and propagate the error", "and continue"),
            ("Pokud {} je pravda, ", "načti", " pak ", "Jinak", "nejvýše {} pokusy s odstupem {} sekund",
             "Při chybě", "a chybu předej dál", "a pokračuj"),
            ("Wenn {} wahr ist, ", "lies", " dann ", "Sonst", "höchstens {} Mal, {} Sekunden Abstand",
             "Bei Fehler", "und gib den Fehler weiter", "und fahre fort")]
        for n in range(36):
            module, flag = f"lumen{rng.getrandbits(31)}", f"open{n}"
            start, verb, join, other, policy, on_error, propagate, recover = languages[n % 3]
            a, b, c = ["/r" + str(rng.getrandbits(31)) for _ in range(3)]
            count, delay = rng.randint(2, 4), rng.randint(1, 200)
            commands = [(verb + " " + a + " " + policy.format(count, delay), "observe"),
                        (f"{module}.store desk=blue count={n}", "store")]
            if n % 2:
                commands.reverse()
            end = recover if n % 4 < 2 else propagate
            text = (start.format(flag) + join.join(cmd for cmd, _ in commands) +
                    f". {other} {verb} {b}. {on_error} {module}.mirror {c} {end}.")
            payload = inventory(text, module)
            selected = {"then1": module + "." + commands[0][1], "then2": module + "." + commands[1][1],
                        "otherwise1": module + ".observe", "handler1": module + ".mirror"}
            model = types.SimpleNamespace(create_chat_completion=lambda **kw: {
                "id": "test", "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(selected)}}]})
            with patch.dict(sys.modules, llama_cpp=types.SimpleNamespace(LlamaGrammar=grammar_stub())):
                reply, _, _ = catalog_completion(model, payload, 2048)
            self.assertIn("normalizedIntent", reply, text)
            intent = reply["normalizedIntent"]
            attempt, = intent["workflows"][0]["body"]
            branch, = attempt["body"]
            self.assertEqual(attempt["disposition"], "recover" if end == recover else "propagate")
            self.assertEqual(branch["when"], "ref:" + flag)
            retry, store = branch["then"][::(-1 if n % 2 else 1)]
            self.assertEqual((retry["maxAttempts"], retry["delaySeconds"]), (count, delay))
            self.assertEqual((store["params"]["desk"], store["params"]["count"]), ("blue", n))
            self.assertEqual(retry["body"][0]["params"]["path"], a)
            self.assertEqual(branch["otherwise"][0]["params"]["path"], b)
            self.assertEqual(attempt["onFailure"][0]["params"]["resource"], c)

    def test_model_cannot_repurpose_a_typed_operand_or_add_an_operation(self):
        dialogue = StagedDialogue(inventory("If ready is false, read /in. Else read /out.", "atlas"))
        selection = {"then1": "atlas.observe", "otherwise1": "atlas.observe"}
        for mutation in ({}, dict(selection, then1="atlas.erase"), dict(selection, then1="unsupported"),
                         dict(selection, then1=["atlas.observe"]), dict(selection, then2="atlas.observe")):
            with self.assertRaises(ValueError):
                guarded_program(dialogue, lambda *_: mutation)
        program, fields = guarded_program(dialogue, lambda *_: selection)
        intent = bound_program(dialogue, program, fields)["normalizedIntent"]
        branch = intent["workflows"][0]["body"][0]
        self.assertEqual(branch["then"][0]["params"]["path"], "/out")
        self.assertEqual(branch["otherwise"][0]["params"]["path"], "/in")
        for mutation in (dict(path="/in"), dict(method="PATCH"), dict(system=intent["systems"][1]["name"])):
            mutant = deepcopy(intent)
            mutant["workflows"][0]["body"][0]["then"][0]["params"].update(mutation)
            with self.assertRaises(ValueError):
                check_program(program, mutant["workflows"], None, dialogue, systems=mutant["systems"])

    def test_ambiguous_operands_and_policies_cannot_reach_the_model(self):
        for command in ("read /x up to 3 times", "read /x once. On error read /log", "read /x unless disabled",
                        "read /x. On failure read /log and do not continue", "store desk=x desk=y count=1",
                        "store desk=x count=one", "read /x. Otherwise", "mirror ref:other.ok", "run /x"):
            dialogue = StagedDialogue(inventory("If valid is true, " + command, "atlas"))
            with self.subTest(command=command), self.assertRaises(ValueError):
                guarded_program(dialogue, lambda *_: self.fail("An incomplete operation reached inference"))
        for last in ("Continue.", "On error do not record and continue.", "On error if ready, continue.",
                     "On error recover or propagate the error."):
            self.assertIsNone(handler_outcome({"a": last}))
        self.assertEqual(handler_outcome({"a": "On failure inspect /a and propagate the failure."}), "propagate")
