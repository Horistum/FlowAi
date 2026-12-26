# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Exercise inference boundaries through the same provider as the installed host."""
import json
from random import Random
import sys
import types
from unittest import TestCase
from unittest.mock import patch

import test_catalog_author as catalog


def response_packet():
    return json.dumps({"c1": {"observation": "The object was recorded.", "verdict": "satisfied"}})


def inventory():
    return json.dumps({"operations": ["SAMPLE"]})


class Decoder:
    """Partial outputs may be valid JSON. Only the finish signal authorizes decoding."""

    def __init__(self, packets):
        self.packets = iter(packets)
        self.calls = []
        self.generated = 0

    def create_chat_completion(self, **args):
        self.calls.append(args)
        packet, stop, cost = next(self.packets)
        if stop == "by-size":
            # Use a controlled character-level decoder for generated ASCII programs.
            cost = min(len(packet), args["max_tokens"])
            stop = "length" if cost < len(packet) else "stop"
            packet = packet[:cost]
        n = cost if cost is not None else args["max_tokens"]
        self.generated += n
        return dict(id=str(len(self.calls)), usage=dict(prompt_tokens=21, completion_tokens=n),
                    choices=[dict(finish_reason=stop, message=dict(content=packet))])


DRAFT = 'SAMPLE(resource="cradle-84")'


class CatalogInferenceTests(TestCase):
    def run_model(self, model, limit=1024, **options):
        request = catalog.inputs()
        request["input"]["request"]["userText"] = "Sample cradle-84."
        grammar = types.SimpleNamespace(LlamaGrammar=catalog.grammar_stub())
        with patch.dict(sys.modules, {"llama_cpp": grammar}):
            result, usage, identifier = catalog.catalog_completion(model, request, limit, **options)
        self.assertEqual(model.generated, usage["completion_tokens"])
        self.assertEqual(21 * len(model.calls), usage["prompt_tokens"])
        self.assertLessEqual(model.generated, limit)
        self.assertEqual(str(len(model.calls)), identifier)
        return result

    def test_truncated_selection_restarts_only_the_limited_decision(self):
        model = Decoder([('{"operations":["DELIVER"]}', 'length', None), (inventory(), 'stop', 61),
                         (DRAFT, 'stop', 15), (response_packet(), 'stop', 23)])
        proposal = self.run_model(model)
        node, = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(("SAMPLE", {"resource": "cradle-84"}), (node["capability"], node["params"]))
        self.assertEqual(4, len(model.calls))
        self.assert_repeated_call(model.calls[:2])

    def assert_repeated_call(self, calls):
        first, retry = calls
        self.assertEqual(first["messages"], retry["messages"])
        self.assertIsNot(first["grammar"], retry["grammar"])
        self.assertGreater(retry["max_tokens"], first["max_tokens"])
        self.assertLessEqual(retry["max_tokens"], 2 * first["max_tokens"])

    def test_truncated_review_preserves_the_materialized_program_and_never_uses_the_prefix(self):
        prefix = response_packet().replace("satisfied", "used excluded resource")
        model = Decoder([(inventory(), "stop", 8), (DRAFT, "stop", 15),
                         (prefix, "length", None), (response_packet(), "stop", 103)])
        result = self.run_model(model)
        self.assertIn("normalizedIntent", result)
        self.assert_repeated_call(model.calls[-2:])
        self.assertEqual(4, len(model.calls))
        self.assertNotIn(prefix, json.dumps(model.calls[-1]["messages"]))

    def test_no_retry_with_a_smaller_or_equal_allowance_or_context_cutoff(self):
        for limit, consumed in ((120, None), (1024, 17)):
            with self.subTest(limit=limit):
                model = Decoder([(inventory(), "length", consumed)])
                result = self.run_model(model, limit)
                self.assertEqual("cannot-plan", result["kind"])
                self.assertIn("operation selection", result["reason"])
                self.assertEqual(1, len(model.calls))

    def test_repeated_truncation_cannot_start_a_semantic_repair_or_reset_the_budget(self):
        for first in (True, False):
            with self.subTest(retry_spent_on_selection=first):
                packets = [(inventory(), "length", None)] if first else []
                packets.extend([(inventory(), "stop", 8), (DRAFT, "stop", 15), (response_packet(), "length", None)])
                if not first:
                    packets.append((response_packet(), "length", None))
                model = Decoder(packets)
                result = self.run_model(model)
                self.assertEqual(4, len(model.calls))
                self.assertEqual("cannot-plan", result["kind"])
                self.assertIn("source review", result["reason"])
                self.assertNotIn("normalizedIntent", result)

    def test_optional_interpretation_cannot_starve_the_only_valid_repair(self):
        for limit in (90, 120):
            with self.subTest(limit=limit):
                packets = [(inventory(), "stop", 8), ('SAMPLE(bad_field="cradle-84")', "stop", 10)]
                if limit == 120:
                    packets.append(("irrelevant suggestion", "length", None))
                packets.extend([(json.dumps(catalog.SCOPE), "stop", 22), (DRAFT, "stop", 22),
                                (response_packet(), "stop", 23)])
                turns = []
                model = Decoder(packets)
                result = self.run_model(model, limit, observe=turns.append)
                self.assertIn("normalizedIntent", result)
                self.assertEqual(["control selection", "workflow drafting", "source review"],
                                 [t.phase for t in turns[-3:]])
                self.assertEqual([30] if limit == 120 else [],
                                 [t.limit for t in turns if t.phase == "operation interpretation"])
                self.assertEqual(model.generated, sum(t.completion_tokens for t in turns))
                self.assertFalse(any(t.retry for t in turns))
                self.assertNotIn("irrelevant suggestion", json.dumps(model.calls[-2]["messages"]))

    def test_observations_count_both_decodings_without_exposing_model_content(self):
        turns = []
        model = Decoder([("not a JSON prefix", "length", None), (inventory(), "stop", 62),
                         (DRAFT, "stop", 13), (response_packet(), "stop", 23)])
        self.assertIn("normalizedIntent", self.run_model(model, 180, observe=turns.append))
        self.assertEqual([(True, False), (False, True), (False, False), (False, False)],
                         [(t.truncated, t.retry) for t in turns])
        self.assertEqual(sum(t.completion_tokens for t in turns), model.generated)
        self.assertEqual(4 * 21, sum(t.prompt_tokens for t in turns))
        self.assertEqual([60, 120, 58, 45], [t.limit for t in turns])
        for private in ("cradle-84", "SAMPLE", "not a JSON prefix", "The object was recorded"):
            self.assertNotIn(private, repr(turns))

    @staticmethod
    def repair_sequence(first, second, final):
        return [(inventory(), "stop", 8), first, ("interpretation", "stop", 16),
                (json.dumps(catalog.SCOPE), "stop", 22), second, final]

    def test_only_a_real_drafting_cap_can_enlarge_the_final_existing_attempt(self):
        hit = ("discarded prefix", "length", None)
        early = ("discarded prefix", "length", 17)
        bad = ('SAMPLE(unknown="cradle-84")', "stop", 12)
        for first, second, widen in ((hit, hit, True), (bad, hit, True), (hit, bad, True),
                                     (early, bad, False), (bad, early, False), (bad, bad, False),
                                     (hit, early, False)):
            with self.subTest(first=first[1:], second=second[1:]):
                turns = []
                model = Decoder([*self.repair_sequence(first, second, (DRAFT, "stop", 15)),
                                 (response_packet(), "stop", 23)])
                result = self.run_model(model, 4096, observe=turns.append)
                self.assertIn("normalizedIntent", result)
                a, b, c = [t.limit for t in turns if t.phase == "workflow drafting"]
                self.assertEqual(a, b)
                self.assertEqual(2 * a if widen else a, c)
                self.assertEqual("source review", turns[-1].phase)
                self.assertNotIn("discarded prefix", str(model.calls))
                self.assertFalse(any(t.retry for t in turns))

    def test_final_draft_uses_only_surplus_and_keeps_source_review_mandatory(self):
        hit = ("discarded prefix", "length", None)
        for spare in (0, 1, 200, 2000):
            with self.subTest(spare=spare):
                turns = []
                model = Decoder([*self.repair_sequence(hit, hit, (DRAFT, "stop", None)),
                                 (response_packet(), "stop", None)])
                budget = 8 + 16 + 22 + 3 * 386 + 102 + spare
                result = self.run_model(model, budget, observe=turns.append)
                self.assertIn("normalizedIntent", result)
                self.assertEqual([386, 386, 386 + min(386, spare)],
                                 [t.limit for t in turns if t.phase == "workflow drafting"])
                self.assertEqual(("source review", 102), (turns[-1].phase, turns[-1].limit))

    def test_long_generated_operands_cross_the_phase_boundary_intact_or_fail_closed(self):
        rng = Random(301758)
        grammar = types.SimpleNamespace(LlamaGrammar=catalog.grammar_stub())
        with patch.dict(sys.modules, {"llama_cpp": grammar}):
            for i in range(32):
                request = catalog.inputs()
                name = f"X{rng.getrandbits(30):X}"
                request["input"]["capabilityCatalog"][0]["capability"] = name
                verb = ("Sample", "Změř", "Messe", "Mide")[i % 4]
                sizes = (rng.randint(80, 230), rng.randint(395, 672), rng.randint(795, 986))
                for size, drafts, valid in zip(sizes, (1, 3, 3), (True, True, False), strict=True):
                    with self.subTest(operation=name, size=size):
                        value = "key-" + "".join(rng.choices("abcdef0123456789", k=size))
                        request["input"]["request"]["userText"] = f"{verb} {value}."
                        program = f'{name}(resource="{value}")'
                        draft = (program, "by-size", None)
                        packets = [(json.dumps({"operations": [name]}), "stop", 12), draft]
                        if drafts > 1:
                            packets.extend([("Use the supplied value.", "stop", 12),
                                            (json.dumps(catalog.SCOPE), "stop", 12), draft, draft])
                        if valid:
                            packets.append((response_packet(), "stop", 12))
                        model = Decoder(packets)
                        turns = []
                        answer, usage, _ = catalog.catalog_completion(model, request, 4096, observe=turns.append)
                        self.assertEqual(model.generated, usage["completion_tokens"])
                        self.assertLessEqual(model.generated, 4096)
                        self.assertEqual(drafts, sum(t.phase == "workflow drafting" for t in turns))
                        if valid:
                            node, = answer["normalizedIntent"]["workflows"][0]["body"]
                            self.assertEqual((name, {"resource": value}), (node["capability"], node["params"]))
                            self.assertEqual("source review", turns[-1].phase)
                        else:
                            self.assertEqual("cannot-plan", answer["kind"])
                            self.assertIn("workflow drafting", answer["reason"])

    def test_exhausted_draft_is_never_accepted_or_retried_a_fourth_time(self):
        hit = (DRAFT, "length", None)
        turns = []
        model = Decoder(self.repair_sequence(hit, hit, hit))
        result = self.run_model(model, 4096, observe=turns.append)
        self.assertEqual("cannot-plan", result["kind"])
        self.assertIn("workflow drafting", result["reason"])
        self.assertEqual(3, sum(t.phase == "workflow drafting" for t in turns))
        self.assertEqual(6, len(model.calls))

    def test_empty_inventory_cannot_disguise_a_truncated_draft_as_missing_capabilities(self):
        model = Decoder([('{"operations":[]}', "stop", 8), (DRAFT, "length", None)])
        result = self.run_model(model)
        self.assertEqual("cannot-plan", result["kind"])
        self.assertIn("workflow drafting", result["reason"])

    def test_invalid_second_receipt_is_an_inference_error_and_never_a_semantic_refusal(self):
        model = Decoder([(inventory(), "length", None), (inventory(), "stop", 121)])
        with self.assertRaisesRegex(OSError, "Local inference failed"):
            self.run_model(model)
        self.assertEqual(2, len(model.calls))

    def test_conflicting_fields_never_silently_overwrite_the_first_value(self):
        from catalog_inference import CatalogInference

        for value in ('{"verdict":"rejected","verdict":"satisfied"}',
                      '{"operand":{"from":"s1","from":"s2"}}', '{"number": NaN}', '{"number": Infinity}',
                      '{"number": 1e309}', '{"number": -1e9999}'):
            with self.subTest(value=value), patch.dict(
                    sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=catalog.grammar_stub())}):
                model = Decoder([(value, "stop", 21)])
                inference = CatalogInference(model, 200)
                with self.assertRaises(ValueError):
                    inference.structured([], {}, 40, "input review")
                self.assertEqual(179, inference.remaining)
                self.assertFalse(inference.restarted)

    def test_each_structured_phase_can_recover_in_isolation_across_unknown_catalogs(self):
        from random import Random
        from test_authoring_staged import capability

        rng = Random(247901)
        for verbs in (("Sort", "Mark"), ("Seřaď", "Označ"), ("Ordne", "Markiere"), ("Ordena", "Marca")):
            names = [f"UNIT{rng.randrange(10**8)}" for _ in verbs]
            fields = [f"arg{rng.randrange(10**8)}" for _ in verbs]
            values = [f"station-{rng.randrange(10**8)}" for _ in verbs]
            request = catalog.inputs()
            request["input"]["capabilityCatalog"] = [capability(k, [f]) for k, f in zip(names, fields)]
            request["input"]["request"]["userText"] = " ".join(f"{v} {x}." for v, x in zip(verbs, values))
            clauses = {"c1": names[0], "c2": names[1]}
            packets = [{"operations": names}, catalog.SCOPE, {"actions": clauses, "sequence": "listed order"},
                       *({k: v} for k, v in zip(fields, values)),
                       {key: {"observation": "The input matches.", "verdict": "satisfied"} for key in clauses}]
            for cut in range(len(packets)):
                answers = [(json.dumps(v), "stop", 17) for v in packets]
                answers.insert(cut, ("truncated private text", "length", None))
                model = Decoder(answers)
                turns = []
                with self.subTest(language=verbs, cut=cut), patch.dict(
                        sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=catalog.grammar_stub())}):
                    result, usage, _ = catalog.catalog_completion(model, request, 4096, observe=turns.append)
                    body = result["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual(list(zip(names, ({k: v} for k, v in zip(fields, values)))),
                                     [(step["capability"], step["params"]) for step in body])
                    self.assertEqual([body[0]["id"]], body[1]["requires"])
                    self.assertEqual([cut + 1], [i for i, t in enumerate(turns) if t.retry])
                    self.assertEqual(len(packets) + 1, len(turns))
                    self.assert_repeated_call(model.calls[cut:cut+2])
                    self.assertEqual(model.generated, usage["completion_tokens"])
                    self.assertNotIn("truncated private text", str(model.calls))
