# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Independent declarations, automatic attempts and the provenance of repaired input values."""
from copy import deepcopy
from itertools import product
from random import Random
from unittest import TestCase
from unittest.mock import Mock

from test_catalog_author import inputs
from catalog_author import catalog_draft
from operations_profile import clause_literal_schema
from record_integrity import occurrences
from source_control_review import review_control_policy
from source_occurrences import reconcile_occurrences
from source_retry import number_pair, source_retries, split_quantities
from source_slots import bind_source_slots
from staged_profile import ClauseSelection, StagedDialogue
from workflow_draft import repair_literals


def fixture(text):
    data = inputs()
    data["input"]["request"]["userText"] = text
    data["input"]["capabilityCatalog"][0].update(capability="PROBE", description="Read a sensor")
    return catalog_draft(StagedDialogue(data))


def loop(name, count=3, delay=8, copies=1):
    return f'with retry(attempts={count}, delay={delay}):\n' + f'    PROBE("{name}")\n' * copies


UNCLEAR = {"placement": "unclear"}


class DeclarationEvidenceTests(TestCase):
    def test_instruction_boundaries_respect_quoted_retry_and_failure_text(self):
        body = "Status. Retry up to 7 attempts 6 seconds apart. On failure stop."
        real = "Probe tap-27 at most 3 times, 8 seconds apart."
        for pair in ('""', "''", "``", "«»", "‹›", "„“", "“”", "‚‘", "‘’", "「」", "『』"):
            message = "Relay " + pair[0] + body + pair[1] + "."
            for first in (True, False):
                texts = [message, real] if first else [real, message]
                draft = fixture(" ".join(texts))
                with self.subTest(pair=pair, first=first):
                    self.assertIn(body, draft.dialogue.arguments.quoted)
                    self.assertEqual(texts, list(ClauseSelection(draft.dialogue).clauses.values()))
                    self.assertEqual({"retry_c2" if first else "retry_c1": (3, 8)}, draft.source_retries)

    def test_partial_quantities_do_not_authorize_fixed_retry_bounds(self):
        for value in ("2–5", "2 — 5", "2:15", "2 or 5", "one to five", "2 až 5", "2 bis 5"):
            limit, pause = "Read tap-38 at most 4 times", f"{value} seconds apart."
            text = f"{limit}, {pause}"
            with self.subTest(value=value):
                self.assertFalse(source_retries({"c1": text}))
                self.assertIsNone(number_pair(text))
                self.assertFalse(split_quantities({"c1": limit, "c2": pause}))
                self.assertFalse(source_retries({"c1": f"Read tap-38 {value} times in total, 5 seconds apart."}))

    def test_generated_references_cannot_prove_two_consumers_are_one_invocation(self):
        draft = fixture("Probe tower-37. Deliver its output to cell-43 at most 3 times, 8 seconds apart. "
                        "Deliver its output to cell-43.")
        plan = draft.read('a = PROBE("tower-37")\nwith retry_c2():\n    DELIVER("cell-43", content=a)\n'
                          'DELIVER("cell-43", content=a)')
        before = deepcopy(plan)
        with self.assertRaisesRegex(ValueError, "clarification or correction"):
            reconcile_occurrences(plan, draft.dialogue, Mock(return_value={"placement": "single retried operation"}))
        self.assertEqual(before, plan)
        answers = Mock(side_effect=[{"placement": "independent operations"}, {"occurrences": "2"}])
        self.assertEqual(before, reconcile_occurrences(plan, draft.dialogue, answers))

    def test_disputed_count_uses_a_localized_word_only_for_its_declared_role(self):
        import json
        for source, word in (("Prüfe funk-25 auf bereit höchstens 4 Versuche mit 7 Sekunden Abstand.", "bereit"),
                             ("Ověř funk-25 na stav připraven nejvýše čtyřikrát s odstupem 7 sekund.", "připraven")):
            data = inputs()
            data["input"]["request"]["userText"] = source
            data["input"]["capabilityCatalog"][0].update(optionalParams=["meaning", "note"],
                                                         localizableParams=["meaning"])
            draft = catalog_draft(StagedDialogue(data))
            body = f'    SAMPLE(resource="funk-25", meaning=term("{word}", "ready"))\n'
            plan = draft.read('with retry_c1():\n' + body * 2)
            with self.subTest(source=source):
                ask = Mock(side_effect=[UNCLEAR, {"c1": "retry_c1"}])
                revised = reconcile_occurrences(plan, draft.dialogue, ask)
                op, = occurrences(revised["normalizedIntent"])
                self.assertEqual({"resource": "funk-25", "meaning": "ready"}, op.node["params"])
                evidence = json.loads(ask.call_args.args[0][-1]["content"])
                self.assertEqual({"resource": "funk-25", "meaning": word}, evidence["inputs"])
                wrong = deepcopy(plan)
                for op in occurrences(wrong["normalizedIntent"]):
                    params = op.node["params"]
                    params["note"] = params.pop("meaning")
                with self.assertRaises(ValueError):
                    reconcile_occurrences(wrong, draft.dialogue, Mock(side_effect=[UNCLEAR, {"c1": "retry_c1"}]))

    def test_one_declared_call_in_different_retry_regions_still_requires_placement_evidence(self):
        for first in (True, False):
            for other_limit, other_delay in ((4, 8), (3, 11), (3, 8)):
                a = "Probe well-25 at most 3 times, 8 seconds apart."
                b = f"Probe rock-51 at most {other_limit} times, {other_delay} seconds apart."
                draft = fixture(" ".join((a, b) if first else (b, a)))
                local = loop("well-25", copies=2)
                other = loop("rock-51", other_limit, other_delay) + '    PROBE("well-25")\n'
                original = draft.read(local + other if first else other + local)
                source = "c1" if first else "c2"
                roles = {"c1": "other", "c2": "other", source: "retry_" + source}
                for placement in (UNCLEAR, {"placement": "single retried operation"}):
                    model = Mock(side_effect=[placement, roles])
                    with self.subTest(first=first, bounds=(other_limit, other_delay), placement=placement):
                        if (other_limit, other_delay) == (3, 8):
                            with self.assertRaisesRegex(ValueError, "retry placement"):
                                reconcile_occurrences(original, draft.dialogue, model)
                            continue
                        result = reconcile_occurrences(original, draft.dialogue, model)
                        readings = [(c.node["params"]["resource"], c.scope[-1][3:])
                                    for c in occurrences(result["normalizedIntent"])]
                        expected = [("well-25", (3, 8)), ("rock-51", (other_limit, other_delay))]
                        self.assertEqual(expected if first else expected[::-1], readings)
                        self.assertEqual(2, model.call_count)
                        self.assertEqual(4, len(list(occurrences(original["normalizedIntent"]))))

    def test_clause_evidence_can_resolve_a_disputed_count_without_guessing_from_attempts(self):
        forms = ("Probe {} at most 3 times, 8 seconds apart.",
                 "Probe {} no more than 3 times, 8 seconds apart.",
                 "Prüfe {} höchstens 3 Versuche mit 8 Sekunden Abstand.",
                 "Ověř {} nejvýše třikrát s odstupem 8 sekund.")
        rng = Random(5413)
        for wording, extras, copies in product(forms, ("before", "after", "inside"), (2, 4, 7)):
            name = f"cell-{rng.getrandbits(44):x}"
            draft = fixture(wording.format(name))
            extra = f'PROBE("{name}")\n'
            code = extra * (extras == "before") + loop(name, copies=copies) + extra * (extras == "after")
            plan = draft.read(code)
            original = deepcopy(plan)
            decision = Mock(side_effect=[UNCLEAR, {"c1": "retry_c1"}])
            with self.subTest(wording=wording, extras=extras, copies=copies):
                result = reconcile_occurrences(plan, draft.dialogue, decision)
                self.assertEqual(original, plan)
                call, = occurrences(result["normalizedIntent"])
                self.assertEqual({"resource": name}, call.node["params"])
                self.assertEqual((("retry", "body", None, 3, 8),), call.scope)
                # The second source reading has no access to the first count or the sketch.
                self.assertNotIn('"id":', decision.call_args.args[0][-1]["content"])

    def test_one_extra_copy_among_independent_operations_keeps_both_requested_positions(self):
        for delay in (5, 8):
            text = (f"Probe room-91 at most 3 times, {delay} seconds apart. "
                    "Probe room-91 at most 3 times, 8 seconds apart.")
            draft = fixture(text)
            code = loop("room-91", delay=delay, copies=2) + loop("room-91")
            ask = Mock(side_effect=[{"placement": "independent operations"}, {"occurrences": "2"},
                                    {"c1": "retry_c1", "c2": "retry_c2"}])
            revised = reconcile_occurrences(draft.read(code), draft.dialogue, ask)
            self.assertEqual([delay, 8], [c.scope[-1][-1] for c in occurrences(revised["normalizedIntent"])])
            review_control_policy(revised, draft, ClauseSelection(draft.dialogue).clauses,
                                  Mock(return_value={"retry_c1": "region1", "retry_c2": "region2"}))

    def test_separate_limit_and_ordinary_work_require_their_own_evidence(self):
        draft = fixture("Probe batch-18. Try at most 3 times, 8 seconds apart. Probe batch-18.")
        plan = draft.read(loop("batch-18", copies=2) + 'PROBE("batch-18")')
        evidence = {"c1": "retry_c2", "c2": "other", "c3": "ordinary"}
        result = reconcile_occurrences(plan, draft.dialogue, Mock(side_effect=[UNCLEAR, evidence]))
        calls = list(occurrences(result["normalizedIntent"]))
        self.assertEqual([1, 0], [len(c.scope) for c in calls])
        for malformed in (None, {}, dict(evidence, c1="other"), dict(evidence, c2="ordinary"),
                          dict(evidence, c3="other"), dict(evidence, c3="unclear"),
                          dict(evidence, c3="retry_c2"), dict(evidence, c4="ordinary"),
                          dict(evidence, c1="retry_c9"), dict(evidence, c1=[])):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                reconcile_occurrences(plan, draft.dialogue, Mock(side_effect=[UNCLEAR, malformed]))

    def test_forged_positions_qualifiers_and_different_limits_cannot_authorize_deletion(self):
        for prefix, suffix, delay in (("Never probe", "", 8), ("Probe", "-extra", 8), ("Probe", "", 4)):
            draft = fixture(f"{prefix} zone-4{suffix} at most 3 times, 8 seconds apart. Reference zone-4.")
            plan = draft.read(loop("zone-4", delay=delay, copies=2))
            with self.subTest(prefix=prefix, suffix=suffix, delay=delay), self.assertRaises(ValueError):
                reconcile_occurrences(plan, draft.dialogue,
                                      Mock(side_effect=[UNCLEAR, {"c1": "retry_c1", "c2": "other"}]))
        for quote in ('"{}"', '«{}»', '`{}`', '„{}“', '‹{}›', '‚{}‘', '「{}」', '『{}』'):
            self.assertFalse(source_retries({"c1": "Relay " + quote.format("up to 8 attempts 4 seconds apart")}))

    def test_reference_to_an_extra_occurrence_prevents_removal(self):
        draft = fixture("Probe trench-67 at most 3 times, 8 seconds apart. Deliver the reading to base-5.")
        plan = draft.read('v = PROBE("trench-67")\n' + loop("trench-67") + 'DELIVER("base-5", content=v)')
        with self.assertRaisesRegex(ValueError, "retry placement"):
            reconcile_occurrences(plan, draft.dialogue,
                                  Mock(side_effect=[UNCLEAR, {"c1": "retry_c1", "c2": "other"}]))

    def test_a_second_retry_cannot_use_an_already_consumed_policy(self):
        draft = fixture("Probe cell-5 at most 3 times, 8 seconds apart.")
        plan = draft.read(loop("cell-5", delay=4) * 2)
        original = deepcopy(plan)
        for anchor in ("region1", "region2", "available only"):
            with self.subTest(anchor=anchor), self.assertRaisesRegex(ValueError, "own source policy"):
                review_control_policy(plan, draft, ClauseSelection(draft.dialogue).clauses,
                                      Mock(return_value={"retry_c1": anchor}))
            self.assertEqual(original, plan)

    def test_a_long_request_still_constrains_copies_to_complete_local_phrases(self):
        text = " ".join(f"Probe zone-{i} at most 3 times, 8 seconds apart." for i in range(4))
        draft = fixture(text)
        self.assertNotIn("enum", clause_literal_schema(draft.dialogue.arguments))
        spans = repair_literals(draft.dialogue)
        self.assertIn("8 seconds apart", spans)
        self.assertNotIn("apart. Probe", spans)
        self.assertNotIn("zone", spans)
        self.assertTrue(all(draft.dialogue.arguments.contains_phrase(value) for value in spans))
        self.assertIn("copied ::=", draft.grammar(source_literals=True))
        self.assertNotIn("copied ::=", draft.grammar())

    def test_focused_slot_grammar_leaves_missing_and_visible_values_available(self):
        draft = fixture("Probe node-32. Deliver its output to blue shore.")
        layout = {}
        draft.read('v = PROBE("node-32")\nDELIVER("blue shore", content=v)', capture_layout=layout)
        plan = layout["plan"]
        plan.slots["s2"].evidence = "Deliver its output to blue shore."
        schema = plan.schema("s2", source_only=True)
        choices = schema["$defs"]["argument"]["oneOf"]
        phrases = next(o["properties"]["quote"]["enum"] for o in choices if "quote" in o.get("properties", {}))
        self.assertIn("blue shore", phrases)
        self.assertNotIn("node-32", phrases)
        self.assertTrue(any("missing" in o.get("properties", {}) for o in choices))
        self.assertIn("s1", plan.sources(plan.slots["s2"], "content"))

    def test_even_an_unconstrained_decoder_cannot_copy_its_neighbours_operand(self):
        draft = fixture("Probe shelf-23. Probe shelf-24.")
        layout = {}
        draft.read('PROBE("shelf-23")\nPROBE("shelf-24")', capture_layout=layout)
        clauses = ClauseSelection(draft.dialogue).clauses
        anchors = {"s1": "c1", "s2": "c2"}
        replies = [anchors, {"source": "supplied operands"}, {"s1": {"resource": {"quote": "shelf-23"}}},
                   {"s2": {"resource": {"quote": "shelf-23"}}}]
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            bind_source_slots(draft, layout["plan"], clauses, Mock(side_effect=replies))
        replies[-1]["s2"]["resource"] = {"quote": "shelf-24"}
        proposal = bind_source_slots(draft, layout["plan"], clauses, Mock(side_effect=replies))
        self.assertEqual(["shelf-23", "shelf-24"],
                         [call.node["params"]["resource"] for call in occurrences(proposal["normalizedIntent"])])

    def test_a_single_count_cannot_discard_a_separate_ordinary_or_failure_instruction(self):
        for recovery in (False, True):
            extra = ("On failure probe batch-18 and deliver to relay-32 and recover."
                     if recovery else "Probe batch-18.")
            draft = fixture("Probe batch-18 at most 3 times, 8 seconds apart. " + extra)
            repeat = loop("batch-18")
            if recovery:
                code = ("try:\n" + "".join("    " + line for line in repeat.splitlines(keepends=True))
                        + 'except Failure:\n    PROBE("batch-18")\n    DELIVER("relay-32")')
            else:
                code = repeat + 'PROBE("batch-18")'
            original = draft.read(code)
            first = {"placement": "single retried operation"}
            roles = {"c1": "retry_c1", "c2": "failure" if recovery else "ordinary"}
            with self.subTest(recovery=recovery):
                result = reconcile_occurrences(original, draft.dialogue, Mock(side_effect=[first, roles]))
                self.assertEqual(original, result)
                with self.assertRaises(ValueError):
                    reconcile_occurrences(original, draft.dialogue, Mock(side_effect=[first, dict(roles, c2="other")]))

    def test_limit_and_delay_are_not_evidence_for_an_operand(self):
        for token in ("3", "8 seconds"):
            draft = fixture("Probe batch-18 at most 3 times, 8 seconds apart.")
            with self.subTest(token=token), self.assertRaises(ValueError):
                reconcile_occurrences(draft.read(loop(token, copies=2)), draft.dialogue,
                                      Mock(side_effect=[UNCLEAR, {"c1": "retry_c1"}]))
            draft = fixture(f'Probe "{token}" at most 3 times, 8 seconds apart.')
            revised = reconcile_occurrences(draft.read(loop(token, copies=2)), draft.dialogue,
                                            Mock(side_effect=[UNCLEAR, {"c1": "retry_c1"}]))
            call, = occurrences(revised["normalizedIntent"])
            self.assertEqual(call.node["params"]["resource"], token)

    def test_alignment_cannot_exchange_distinct_policies_on_the_same_inputs(self):
        draft = fixture("Probe crate-44 up to 3 attempts 8 seconds apart. "
                        "Probe crate-44 up to 3 attempts 2 seconds apart.")
        proposal = draft.read(loop("crate-44", copies=2) + loop("crate-44", delay=2))
        roles = {"c1": "retry_c1", "c2": "retry_c2"}
        result = reconcile_occurrences(proposal, draft.dialogue, Mock(side_effect=[UNCLEAR, roles]))
        before = deepcopy(result)
        swapped = {"retry_c1": "region2", "retry_c2": "region1"}
        with self.assertRaisesRegex(ValueError, "policy positions"):
            review_control_policy(result, draft, ClauseSelection(draft.dialogue).clauses, Mock(return_value=swapped))
        self.assertEqual(before, result)

    def test_a_failure_condition_is_not_a_second_declaration_but_its_action_can_be(self):
        for prefix in ("If sensor-41 fails,", "Pokud sensor-41 selže,", "Wenn sensor-41 fehlschlägt,"):
            for extra in (False, True):
                action = "probe sensor-41 and " if extra else ""
                draft = fixture(f"Probe sensor-41 up to 3 attempts 8 seconds apart. "
                                f"{prefix} {action}deliver to box-9.")
                code = ("try:\n" + "".join("    " + line for line in loop("sensor-41", copies=2).splitlines(True))
                        + 'except Failure:\n' + '    PROBE("sensor-41")\n' * extra + '    DELIVER("box-9")')
                roles = {"c1": "retry_c1", "c2": "failure" if extra else "other"}
                with self.subTest(prefix=prefix, extra=extra):
                    plan = reconcile_occurrences(draft.read(code), draft.dialogue, Mock(side_effect=[UNCLEAR, roles]))
                    calls = [op for op in occurrences(plan["normalizedIntent"]) if op.node["capability"] == "PROBE"]
                    self.assertEqual(["body"] + ["onFailure"] * extra, [op.scope[-1][1] for op in calls])
                    with self.assertRaises(ValueError):
                        reconcile_occurrences(draft.read(code), draft.dialogue,
                                              Mock(side_effect=[UNCLEAR, dict(roles, c2="other" if extra else "failure")]))

    def test_a_guessed_count_is_checked_even_if_it_equals_the_sketch_size(self):
        draft = fixture("Probe grid-17 at most 3 times, 8 seconds apart.")
        plan = draft.read(loop("grid-17", copies=3))
        placement = {"placement": "independent operations"}
        for n in ("1", "different or unclear"):
            model = Mock(side_effect=[placement, {"occurrences": n}, {"c1": "retry_c1"}])
            result = reconcile_occurrences(plan, draft.dialogue, model)
            self.assertEqual(1, len(list(occurrences(result["normalizedIntent"]))))
        for n in ("2", "3", "unknown"):
            model = Mock(side_effect=[placement, {"occurrences": n}, {"c1": "retry_c1"}])
            with self.subTest(n=n), self.assertRaisesRegex(ValueError, "independent source"):
                reconcile_occurrences(plan, draft.dialogue, model)
