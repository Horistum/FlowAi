# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Check the language emitted for a fixed source procedure without a model or vocabulary."""
from dataclasses import replace
from functools import cache
import json
import os
import re
from unittest import TestCase

import test_catalog_author as catalog
from operation_graph import Branch, Call, ForEach, Region, SourceOrder


def matcher(grammar):
    """Translate the acyclic regular subset emitted here. Unknown grammar tokens are test failures."""
    rules = dict(line.split(" ::= ", 1) for line in grammar.splitlines())
    token = re.compile(r'\s+|"(?:[^"\\]|\\.)*"|\[(?:[^\]\\]|\\.)*\]|[a-zA-Z][\w-]*|\{\d+,\d+\}|[?+*|()]')

    @cache
    def expand(name):
        body = rules[name]
        parts = []
        while body:
            match = token.match(body)
            if not match:
                raise AssertionError(f"Unknown token in {name}: {body}")
            word = match[0]
            body = body[match.end():]
            if word.isspace():
                continue
            if word.startswith('"'):
                parts.append("(?:" + re.escape(json.loads(word)) + ")")
            elif word[0].isalpha():
                parts.append("(?:" + expand(word) + ")")
            else:
                parts.append("(?:" if word == "(" else word)
        return "".join(parts)

    return re.compile(expand("root")).fullmatch


def draft(*, protected=True, manual=False, text=None):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = text or (
        "Sample node-blue. Sample node-red up to 3 attempts 7 seconds apart. "
        "After exhaustion deliver to observer. Sample node-gold.")
    controls = ["bounded retry"]
    if protected:
        controls.append("failure-only work")
    if manual:
        controls.append("on-demand workflow start")
    initial = catalog.catalog_draft(catalog.StagedDialogue(data))
    return catalog.ControlSelection.project(initial, {}, {"controls": controls})


class RetryGrammarTests(TestCase):
    def check_native(self, grammar, cases):
        """Use the installed vocabulary on the live runner, before either provider runs."""
        import ctypes
        import math
        from llama_cpp import Llama, llama_cpp as native
        model = Llama(model_path=os.environ["FLOW_TEST_GGUF"], vocab_only=True, n_ctx=128, verbose=False)
        self.addCleanup(model.close)
        for text, expected in cases:
            sampler = native.llama_sampler_init_grammar(model._model.vocab, grammar.encode(), b"root")
            self.assertTrue(sampler)
            try:
                accepted = True
                for token in [*model.tokenize(text.encode(), add_bos=False), model.token_eos()]:
                    row = (native.llama_token_data * 1)(native.llama_token_data(token, 0, 0))
                    candidates = native.llama_token_data_array(row, 1, -1, False)
                    native.llama_sampler_apply(sampler, ctypes.byref(candidates))
                    if not math.isfinite(row[0].logit):
                        accepted = False
                        break
                    native.llama_sampler_accept(sampler, token)
                self.assertEqual(expected, accepted)
            finally:
                native.llama_sampler_free(sampler)

    def test_exact_positions_and_bounds_survive_repairs_with_variables(self):
        reader = draft()
        retry = Region((Call("SAMPLE"),), retry=(3, 7))
        program = (Call("SAMPLE"), Region((retry,), (Call("DELIVER"),), "propagate"), Call("SAMPLE"))
        start = 'result1 = SAMPLE(resource="node-blue")'
        work = 'SAMPLE(resource="node-red")'
        handler = 'DELIVER(destination="observer", content=result1)'
        finish = 'SAMPLE(resource="node-gold")'
        sketch = (f"{start}\ntry:\n    with retry_c2():\n        {work}\n"
                  f"except Failure:\n    {handler}\n    raise\n{finish}")
        for copied in (False, True):
            grammar = reader.grammar(source_literals=copied, program=program)
            accepts = matcher(grammar)
            if os.environ.get("FLOW_TEST_GGUF"):
                self.check_native(grammar, [(sketch, True), (sketch.replace("retry_c2", "retry_c3"), False),
                                            (sketch + "\n" + finish, False), (sketch.replace("\n    raise", ""), False)])
            for valid in (sketch, sketch.replace("retry_c2()", "retry(attempts=3, delay=7)") + "\n"):
                self.assertTrue(accepts(valid))
                initial, attempt, final = reader.read(valid)["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual("node-gold", final["params"]["resource"])
                self.assertEqual("ref:" + initial["id"], attempt["onFailure"][0]["params"]["content"])
                self.assertEqual((3, 7), (attempt["body"][0]["maxAttempts"], attempt["body"][0]["delaySeconds"]))
            for invalid in (sketch.replace("retry_c2()", "retry(attempts=4, delay=7)"),
                            sketch.replace("retry_c2()", "retry(attempts=3, delay=8)"),
                            sketch.replace("retry_c2()", "retry_c3()"),
                            sketch.replace("\n    raise", ""), sketch.replace(work, handler),
                            sketch.replace(handler, work), sketch.replace(work, work + "\n        " + work),
                            sketch.replace(f"{start}\ntry:", "try:\n    " + start),
                            sketch.removesuffix("\n" + finish), sketch + "\n" + finish):
                with self.subTest(sketch=invalid, copied=copied):
                    self.assertFalse(accepts(invalid))
            self.assertTrue(accepts('question("Which destination?")'))
            self.assertTrue(accepts('limitation("Unsupported release process")'))

    def test_mixed_region_has_a_manual_launch_and_only_the_known_outcome_is_fixed(self):
        reader = draft(manual=True)
        region = Region((Call("SAMPLE"),), (Call("DELIVER"),), retry=(3, 7))
        header = "with on_demand_start():\n"
        body = ('    try:\n        with retry_c2():\n            SAMPLE(resource="node-red")\n'
                '    except Failure:\n        DELIVER(destination="observer")')
        for disposition in (None, "propagate", "recover"):
            accepts = matcher(reader.grammar(program=(replace(region, disposition=disposition),)))
            for outcome, suffix in (("propagate", "\n        raise"), ("recover", "")):
                source = header + body + suffix
                self.assertEqual(disposition in (None, outcome), bool(accepts(source)))
                self.assertFalse(accepts(body + suffix))
                parsed = reader.read(source)["normalizedIntent"]
                self.assertEqual(outcome, parsed["workflows"][0]["body"][0]["disposition"])
                self.assertEqual("MANUAL", parsed["triggers"][0]["type"])

    def test_keyword_budget_is_per_signature_and_the_reader_still_checks_arguments(self):
        reader = draft(protected=False, text="Sample node-red and deliver to observer. Try up to 3 attempts 7 seconds apart.")
        program = (Region((Call("SAMPLE"), Call("DELIVER")), retry=(3, 7)),)
        accepts = matcher(reader.grammar(program=program))
        valid = ('with retry_c2():\n    result1 = SAMPLE(resource="node-red")\n'
                 '    DELIVER(content=result1, destination="observer")')
        self.assertTrue(accepts(valid))
        reader.read(valid)
        self.assertFalse(accepts(valid.replace('resource=', 'resource="node-red", resource=')))
        self.assertFalse(accepts(valid.replace("content=", "content=result1, content=")))
        self.assertFalse(accepts(valid.replace("destination=", "resource=")))
        invented = valid.replace("node-red", "invented-resource")
        self.assertTrue(accepts(invented))
        with self.assertRaises(ValueError):
            reader.read(invented)
        self.assertFalse(matcher(reader.grammar(source_literals=True, program=program))(invented))

    def test_bound_occurrences_keep_their_own_handles_and_exclude_fixed_fields(self):
        reader = draft(protected=False)
        reader.source_operands = {("SAMPLE", 1): {"resource": {"quote": "node-blue"}},
                                  ("SAMPLE", 2): {"resource": {"quote": "node-red"}}}
        program = (Call("SAMPLE"), Region((Call("SAMPLE"),), retry=(3, 7)))
        grammar = reader.grammar(program=program)
        accepts = matcher(grammar)
        names = {number: handle for handle, (name, _, number, _) in reader.author_calls().items() if name == "SAMPLE"}
        valid = f"{names[1]}()\nwith retry_c2():\n    {names[2]}()"
        self.assertTrue(accepts(valid))
        self.assertFalse(accepts(valid.replace(names[1], names[2])))
        self.assertFalse(accepts(valid.replace(names[2] + "()", names[2] + '(resource="node-red")')))
        self.assertNotIn("DELIVER(", grammar)
        before, retry = reader.read(valid)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual("node-blue", before["params"]["resource"])
        self.assertEqual("node-red", retry["body"][0]["params"]["resource"])

    def test_incomplete_or_nonportable_structures_keep_the_original_grammar(self):
        reader = draft(protected=False)
        call = Call("SAMPLE")
        unit = Region((call,), retry=(3, 7))
        order = SourceOrder({("SAMPLE", None): call}, frozenset())
        fallback = reader.grammar(source_literals=True)
        for program in ((), [unit], order, (call,), (unit, order), (unit, Branch("flag", (call,))),
                        (replace(unit, body=order),), (unit, ForEach(({},), (call,))),
                        (unit, replace(call, system={})), (unit, Call("UNAVAILABLE")),
                        (replace(unit, retry=(True, 7)),), (replace(unit, retry=(0, 7)),),
                        (replace(unit, retry=(2, 3601)),), (replace(unit, retry=(3,)),),
                        (replace(unit, body=()),), (replace(unit, body=(unit,)),),
                        (replace(unit, disposition="recover"),), (replace(unit, failure=(call,)),)):
            with self.subTest(program=program):
                self.assertEqual(fallback, reader.grammar(source_literals=True, program=program))
        reader.iterate = True
        self.assertEqual(reader.grammar(), reader.grammar(program=(unit,)))
