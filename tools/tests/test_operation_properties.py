# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Generate source contracts independently of the author and mutate the resulting plans."""
from copy import deepcopy
from itertools import permutations, product
import json
import random
import string
import sys
import types
import unittest
from unittest.mock import Mock, patch

from test_authoring_source_http import dialogue
from test_authoring_staged import capability
from test_catalog_author import Model, SCOPE, grammar_stub, inputs
from catalog_author import RequestedOperations, catalog_completion, catalog_draft
from source_operands import review_source_operands
from operation_graph import Call, compile_operations, operation_plan
from source_sequence import check_instruction_order, instruction_order, source_sequence
from staged_profile import ClauseSelection, StagedDialogue


def identifier(rng):
    return "".join(rng.choices(string.ascii_lowercase, k=9)) + "-" + str(rng.getrandbits(31))


def generate_batch(rng, index):
    count = rng.randint(2, 6)
    rows = [{"object": identifier(rng), "desk": identifier(rng)} for _ in range(count)]
    if count > 2:
        rows[2]["desk"] = rows[0]["desk"]  # Repeated projection, distinct complete tuples.
    origin = "https://" + identifier(rng) + ".example.test"
    paths = ["/" + identifier(rng) + "/" + token for token in ("{object}", "{object}", "{desk}")]
    verbs = ("GET", "HEAD", "POST")
    order = (0, 1) if index % 2 else (1, 0)
    retry_index = order[(index // 2) % 2]
    attempts, delay = rng.randint(2, 99), rng.randint(1, 3600)
    policy = (f"Try {attempts} times in total, waiting {delay} seconds between attempts."
              if index % 3 else f"Celkem {attempts} pokusů s odstupem {delay} sekund.")
    declarations = " and ".join(f"{verb} {path}" for verb, path in zip(verbs, paths))
    disposition = rng.choice(("recover", "propagate"))
    after = "continue with the next record" if disposition == "recover" else "propagate the original error"
    source = (f"API at {origin}. Use {declarations}. {policy} Apply the procedure separately to every row. "
              f"On failure use the last route and {after}.")
    d = dialogue(source)
    d.inputs["request"]["context"] = {"objects": rows}
    d.arguments = type(d.arguments)(d.inputs)
    draft, selection = catalog_draft(d), RequestedOperations(d)
    selected = selection.read({"operations": ["INVOKE"]})
    selection.route_coverage.read(dict.fromkeys(selection.routes, "for each record"))
    clauses = ClauseSelection(d).clauses
    packet = {"ordinary": [{"operation": f"route{i + 1}", "clause": "c2",
                             "policy": "retry_c3" if i == retry_index else "once"} for i in order],
              "onFailure": [{"operation": "route3", "clause": "c2"}]}
    decisions = Mock(side_effect=[packet])
    result, observed = source_sequence(draft, selection, selected, clauses, bool(index % 2), decisions,
                                       protected=True, policies=draft.source_retries)
    assert decisions.call_count == 1  # A complete structured table needs no model transcription.
    expected = []
    for row in rows:
        expected.append([(verbs[i], paths[i].format(**row), (attempts, delay) if i == retry_index else None)
                         for i in (*order, 2)])
    return result["normalizedIntent"], selection, observed, expected, disposition


def unpack(node):
    if node["kind"] == "retry":
        child, = node["body"]
        return child, (node["maxAttempts"], node["delaySeconds"])
    return node, None


def mutations(original):
    for case in range(10):
        intent = deepcopy(original)
        blocks = intent["workflows"][0]["body"]
        first, second = blocks[:2]
        retry, = (node for node in first["body"] if node["kind"] == "retry")
        if case == 0:
            first["onFailure"], second["onFailure"] = second["onFailure"], first["onFailure"]
        elif case == 1:
            blocks.pop()
        elif case == 2:
            blocks[-1] = deepcopy(first)
        elif case == 3:
            for block in blocks:
                block["body"].reverse()
        elif case == 4:
            for block in blocks:
                block["body"], block["onFailure"] = block["onFailure"], block["body"]
        elif case == 5:
            retry["delaySeconds"] -= 1
        elif case == 6:
            retry["maxAttempts"] -= 1
        elif case == 7:
            first["disposition"] = "recover" if first["disposition"] == "propagate" else "propagate"
        elif case == 8:
            first["body"].append(deepcopy(first["body"][0]))
        else:
            # All matching routes are still present alongside an extra, unmatched call.
            extra = deepcopy(first["onFailure"][0])
            extra["params"]["path"] += "/unreviewed"
            first["onFailure"].append(extra)
        yield case, intent


class OperationProperties(unittest.TestCase):
    def test_source_rows_order_retry_and_failure_mutations(self):
        rng = random.Random(213780)
        for index in range(100):
            intent, selection, observed, expected, disposition = generate_batch(rng, index)
            selection.check(intent, observed)
            blocks = intent["workflows"][0]["body"]
            for block, wanted in zip(blocks, expected, strict=True):
                self.assertEqual(disposition, block["disposition"])
                actual = [unpack(step) for step in [*block["body"], *block["onFailure"]]]
                self.assertEqual(wanted, [(node["params"]["method"], node["params"]["path"], retry)
                                          for node, retry in actual])
            rng.shuffle(blocks)
            selection.check(intent, observed)
            # Restore two distinct handler projections before swapping them.
            blocks.sort(key=lambda block: block["onFailure"][0]["params"]["path"])
            blocks[1], blocks[-1] = blocks[-1], blocks[1]
            for case, mutant in mutations(intent):
                with self.subTest(batch=index, mutation=case), self.assertRaises(ValueError):
                    selection.check(mutant, observed)

    def test_generated_command_permutations_preserve_distinct_operands_through_catalog_completion(self):
        rng = random.Random(5917)
        verbs = [("Measure", "Weigh", "Inspect"), ("Změř", "Zvaž", "Prověř"),
                 ("Mide", "Pesa", "Inspecciona"), ("Miss", "Wiege", "Prüfe")]
        for language in verbs:
            for order in permutations(range(3)):
                names = ["OP" + identifier(rng).split("-")[0].upper() for _ in language]
                objects = [identifier(rng) for _ in language]
                data = inputs()
                data["input"]["capabilityCatalog"] = [
                    dict(capability(name, []), optionalParams=["object", "item"], authoringAliases={"object": ["item"]})
                    for name in names]
                data["input"]["request"]["userText"] = " ".join(f"{language[i]} {objects[i]}." for i in order)
                actions = {f"c{n}": names[i] for n, i in enumerate(order, 1)}
                packets = [SCOPE, {"actions": actions, "sequence": "listed order"},
                           *(reply for _ in order for reply in ({"object": None}, {"field": "unused"})),
                           dict.fromkeys(actions, "satisfied")]
                model = Model(list(map(json.dumps, packets)), selected=names)
                with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar_stub())}):
                    response, _, _ = catalog_completion(model, data, 4096)
                body = response["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual([(names[i], objects[i]) for i in order],
                                 [(node["capability"], node["params"]["object"]) for node in body])
                for prior, current in zip(body, body[1:]):
                    self.assertEqual([prior["id"]], current["requires"])
                draft = catalog_draft(StagedDialogue(data))
                expected = tuple(Call(names[i], f"{language[i]} {objects[i]}.", clause_id=f"c{n}")
                                 for n, i in enumerate(order, 1))
                # With no usable ordering answer, recover each command from its own source clause.
                fallback = Mock(side_effect=[{"sequence": "uncertain"},
                                             *({"operation": names[i]} for i in order)])
                commands = instruction_order(draft, set(names), ClauseSelection(draft.dialogue).clauses, {}, fallback)
                self.assertEqual(expected, commands)
                for index in range(3):
                    wrong_object = deepcopy(response["normalizedIntent"])
                    steps = wrong_object["workflows"][0]["body"]
                    steps[index]["params"]["object"] = objects[order[(index + 1) % 3]]
                    with self.assertRaisesRegex(ValueError, "identifier"):
                        check_instruction_order(draft, wrong_object, commands, Mock())
                    reordered = deepcopy(response["normalizedIntent"])
                    steps = reordered["workflows"][0]["body"]
                    steps.insert((index + 1) % 3, steps.pop(index))
                    with self.assertRaisesRegex(ValueError, "order"):
                        check_instruction_order(draft, reordered, commands, Mock())

    def test_omissions_in_unknown_signatures_preserve_the_same_three_operations(self):
        rng = random.Random(892301)
        languages = [("Lift", "Tag", "Weigh"), ("Zvedni", "Označ", "Zvaž"),
                     ("Alza", "Marca", "Pesa"), ("Hebe", "Markiere", "Wiege")]
        for verbs, order in product(languages, permutations(range(3))):
            data = inputs()
            names = ["OP" + identifier(rng).split("-")[0].upper() for _ in verbs]
            fields = [identifier(rng).split("-")[0] for _ in verbs]
            objects = [identifier(rng) for _ in verbs]
            data["input"]["capabilityCatalog"] = [capability(op, [fields[i]]) for i, op in enumerate(names)]
            data["input"]["request"]["userText"] = " ".join(f"{verbs[i]} {objects[i]}." for i in order)
            actions = {f"c{n}": names[i] for n, i in enumerate(order, 1)}
            expected = [(names[i], {fields[i]: objects[i]}) for i in order]
            for missing in product([False, True], repeat=3):
                with self.subTest(order=order, verbs=verbs, missing=missing):
                    packets = [SCOPE, {"actions": actions, "sequence": "listed order"},
                               *({fields[i]: None if missing[i] else objects[i]} for i in order),
                               dict.fromkeys(actions, "satisfied")]
                    model = Model(map(json.dumps, packets), selected=names)
                    with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar_stub())}):
                        result, _, _ = catalog_completion(model, data, 4096)
                    body = result["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual(expected, [(op["capability"], op["params"]) for op in body])

    def test_interleaving_in_a_flat_procedure_is_not_a_whole_record_permutation(self):
        d = dialogue("At https://a.example.test use GET /a/{x} and POST /b/{x} on m-1 and s-2.")
        draft, authority = catalog_draft(d), RequestedOperations(d)
        selected = authority.read({"operations": ["INVOKE"]})
        authority.route_coverage.read(dict.fromkeys(authority.routes, "for each record"))
        intent = draft.read('for x in ["m-1", "s-2"]:\n    route1(x)\n    route2(x)')["normalizedIntent"]
        authority.check(intent, selected)
        steps = intent["workflows"][0]["body"]
        steps[1], steps[2] = steps[2], steps[1]
        with self.assertRaisesRegex(ValueError, "Interleaved"):
            authority.check(intent, selected)

    def test_an_extra_role_must_have_independent_support_without_removing_order(self):
        data = inputs()
        data["input"]["capabilityCatalog"] = [
            dict(capability("REBUILD", ["item"]), optionalParams=["snapshot", "target"]),
            dict(capability("ASSESS", []), optionalParams=["asset", "thing", "predicate", "zone"],
                 authoringAliases={"asset": ["thing"]})]
        text = "Rebuild node-77 from seed-99, then assess node-77."
        data["input"]["request"]["userText"] = text
        d = StagedDialogue(data)
        for predicate in ('"seed-99"', 'v'):
            sketch = ('v = REBUILD(item="node-77", target="node-77", snapshot="seed-99")\n'
                      f'ASSESS(asset="node-77", zone="node-77", predicate={predicate})')
            intent = catalog_draft(d).read(sketch)["normalizedIntent"]
            ask = Mock(return_value={"clause": None})
            review_source_operands(d, intent, {"c1": text}, ask)
            first, second = intent["workflows"][0]["body"]
            self.assertEqual({"item": "node-77", "snapshot": "seed-99"}, first["params"])
            self.assertEqual({"asset": "node-77"}, second["params"])
            self.assertEqual([first["id"]], second["requires"])
            self.assertEqual(0 if predicate.startswith('"') else 1, ask.call_count)

        # A spurious affirmative answer cannot reuse the same source occurrence.
        sketch = ('REBUILD(item="node-77", target="node-77", snapshot="seed-99")\n'
                  'ASSESS(asset="node-77", zone="node-77", predicate="seed-99")')
        intent = catalog_draft(d).read(sketch)["normalizedIntent"]
        review_source_operands(d, intent, {"c1": text + " Exclude seed-99-alt."},
                               Mock(side_effect=AssertionError("no independent mention")))
        self.assertEqual({"asset": "node-77"}, intent["workflows"][0]["body"][1]["params"])
        intent = catalog_draft(d).read(sketch)["normalizedIntent"]
        review_source_operands(d, intent, {"c1": text, "c2": "Use the same value for zone."}, Mock())
        self.assertEqual({"asset": "node-77", "zone": "node-77"}, intent["workflows"][0]["body"][1]["params"])

    def test_context_answers_and_other_occurrences_do_not_grant_an_optional_role(self):
        rng = random.Random(9207)
        for verbs in (("Measure", "Retain"), ("Změř", "Ulož"), ("Mesurer", "Garder")):
            for _ in range(10):
                first, second = identifier(rng), identifier(rng)
                source = f"{verbs[0]} {first}. {verbs[1]} {second}."
                data = inputs()
                data["input"]["capabilityCatalog"] = [
                    dict(capability("SENSE", ["resource"]), optionalParams=["zone", "destination"]),
                    capability("STORE", ["item"])]
                data["input"]["request"].update(userText=source, context={"note": first})
                data["input"]["userAnswers"] = [{"question": "Which ticket?", "answer": second}]
                d = StagedDialogue(data)
                sketch = (f'SENSE(resource="{first}", zone="{first}", destination="{second}")\n'
                          f'STORE(item="{second}")')
                draft = catalog_draft(d).read(sketch)["normalizedIntent"]
                for suffix in ("", f" See https://docs.example/zone/{first} and {second}.backup."):
                    mutated = deepcopy(draft)
                    review_source_operands(d, mutated, {"a": source, "b": suffix},
                                           Mock(side_effect=AssertionError("No second occurrence")))
                    a, b = mutated["workflows"][0]["body"]
                    self.assertEqual({"resource": first}, a["params"])
                    self.assertEqual({"item": second}, b["params"])
                data["input"]["request"]["context"] = {"zone": first}
                data["input"]["userAnswers"] = [{"question": "Which destination?", "answer": second}]
                review_source_operands(StagedDialogue(data), draft, {"a": source}, Mock())
                self.assertEqual({"resource": first, "zone": first, "destination": second},
                                 draft["workflows"][0]["body"][0]["params"])

    def test_several_returned_values_are_bound_by_role_and_visible_occurrence(self):
        from source_slots import bind_source_slots

        data = inputs()
        data["input"]["capabilityCatalog"] = [
            capability("MILL", ["stock"]), capability("ALLOW", [], lowering="approval-gate"),
            dict(capability("SHAPE", ["piece"]), optionalParams=["pattern", "target"]),
            dict(capability("WEIGH", []), optionalParams=["asset", "thing", "baseline", "area"],
                 authoringAliases={"asset": ["thing"]})]
        first = "Mill sample-731."
        second = ("With clearance, shape tile-47 with the pattern generated earlier "
                  "and weigh the piece against the mass returned by shaping.")
        data["input"]["request"]["userText"] = first + " " + second
        d = StagedDialogue(data)
        draft = catalog_draft(d)
        calls = [Call("MILL", first), Call("ALLOW", second), Call("SHAPE", second), Call("WEIGH", second)]
        links = {"s3": "pattern from s1", "s4": "baseline from s3"}
        bound = compile_operations(draft, calls, ask=Mock(side_effect=[links, {"stock": "sample-731"}]))
        plan, _, _ = operation_plan(draft, calls)
        rebound = bind_source_slots(draft, plan, {"c1": first, "c2": second},
                                   Mock(side_effect=[links, {"s1": {"stock": "sample-731"}}, {"s2": {}}]))
        self.assertEqual(bound, rebound)
        materialized = bound["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"piece": "tile-47", "pattern": "ref:s1"}, materialized[2]["params"])
        self.assertEqual(["s2", "s1"], materialized[2]["requires"])
        self.assertEqual({"asset": "tile-47", "baseline": "ref:s3"}, materialized[3]["params"])
        # A sketch may contain plausible copied prose instead of live result references.
        # It has no occurrence annotations and may already have passed the optional literal review.
        from source_slots import review_result_descriptions
        layout = {}
        prose = ('MILL(stock="sample-731")\nALLOW()\n'
                 'SHAPE(piece="tile-47", pattern="the pattern generated earlier", target="tile-47")\n'
                 'WEIGH(asset="tile-47", area="the pattern generated earlier", baseline="the mass returned by shaping")')
        copied = draft.read(prose, capture_layout=layout)
        clauses = {"c1": first, "c2": second}
        before = deepcopy(copied)
        with self.assertRaisesRegex(ValueError, "visible producers"):
            review_result_descriptions(layout, copied, clauses, Mock(return_value=dict(links, s4="unresolved")))
        self.assertEqual(before, copied)
        review_result_descriptions(layout, copied, clauses, Mock(return_value=links))
        self.assertEqual(bound, copied)
        review_result_descriptions(layout, copied, clauses, Mock(side_effect=AssertionError("redundant review")))
        for bad in ("pattern from s2", "pattern from s4", "piece from s1", "stock from s1"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "visible"):
                compile_operations(draft, calls, ask=Mock(return_value=dict(links, s3=bad)))

    def test_duration_must_be_unquoted_unambiguous_and_not_an_explicit_target(self):
        for phrase, target in (("for PT7H", False), ("for P3W", False), ('for "P3W"', True),
                               ("for target P3W", True), ("for PT", True), ("for P0D2", True)):
            data = inputs()
            data["input"]["capabilityCatalog"] = [
                dict(capability("BUFFER", ["item"]), optionalParams=["target", "duration"])]
            text = "Buffer unit-18 " + phrase + "."
            data["input"]["request"]["userText"] = text
            d = StagedDialogue(data)
            value = phrase.split()[-1].strip('"')
            intent = catalog_draft(d).read(f'BUFFER(item="unit-18", target="{value}")')["normalizedIntent"]
            review_source_operands(d, intent, {"c1": text}, Mock())
            expected = {"item": "unit-18", ("target" if target else "duration"): value}
            self.assertEqual(expected, intent["workflows"][0]["body"][0]["params"])

    def test_action_evidence_survives_projection_without_becoming_a_control(self):
        from catalog_author import ControlSelection
        data = inputs()
        text = "On failure deliver to observer."
        data["input"]["request"]["userText"] += " " + text
        draft = catalog_draft(StagedDialogue(data))
        scope = {"controls": ["failure-only work"], "failureAction": "deliver to observer"}
        projected = ControlSelection.project(draft, {}, scope)
        self.assertEqual({"failureHandler"}, projected.controls)
        for mutation in (dict(scope, failureAction="invented text"), dict(scope, controls=[]),
                         dict(scope, unknownAction=text)):
            with self.assertRaises(ValueError):
                ControlSelection.project(draft, {}, mutation)

    def test_misplaced_recipient_is_not_treated_as_a_message(self):
        data = inputs()
        data["input"]["capabilityCatalog"] = [
            dict(capability("PAGE", []), optionalParams=["subject", "to", "channel"], category="communication"),
            dict(capability("SORT", []), optionalParams=["bin", "item"], authoringAliases={"bin": ["item"]}),
            capability("CLEAR", [], lowering="approval-gate")]
        clauses = {"c1": "Sort bin-834.", "c2": "Page support-67.", "c3": "Request permission."}
        data["input"]["request"]["userText"] = " ".join(clauses.values())
        draft = catalog_draft(StagedDialogue(data))
        intent = draft.read('SORT()\nPAGE(subject="support-67")\nCLEAR()')["normalizedIntent"]
        selected = {"PAGE", "SORT", "CLEAR"}
        def evidence(*replies):
            model = Mock(side_effect=[{"sequence": "uncertain"}, *replies])
            return instruction_order(draft, selected, clauses, {"CLEAR": "c3"}, model)
        commands = evidence({"role": "standalone"}, {"operation": "SORT"}, {"operation": "PAGE"})
        self.assertEqual(["SORT", "PAGE", "CLEAR"], [cmd.label for cmd in commands])
        check_instruction_order(draft, intent, commands, Mock())
        self.assertEqual([{"bin": "bin-834"}, {"to": "support-67"}, {}],
                         [step["params"] for step in intent["workflows"][0]["body"]])
        self.assertFalse(evidence({"role": "standalone"}, {"operation": "PAGE"}, {"operation": "PAGE"}))
        for order in permutations(intent["workflows"][0]["body"]):
            if list(order) == intent["workflows"][0]["body"]:
                continue
            with self.assertRaisesRegex(ValueError, "order"):
                check_instruction_order(draft, {"workflows": [{"body": list(order)}]}, commands, Mock())
        clauses["c3"] = "Request permission before contacting anyone."
        self.assertFalse(evidence({"role": "qualified"}))

    def test_incomplete_inventory_is_checked_against_unknown_actions_before_narrowing(self):
        from source_sequence import atomic_inventory
        data = inputs()
        data["input"]["capabilityCatalog"] = [
            dict(capability(name, ["unit"]), optionalParams=["caption", "extra"])
            for name in ("DRY", "FOLD", "PACK")]
        clauses = {"c1": "Seca tela-14.", "c2": "Dobla tela-29.", "c3": "Embala tela-38."}
        data["input"]["request"]["userText"] = " ".join(clauses.values())
        actions = dict(zip(clauses, ("DRY", "FOLD", "PACK")))
        scope = dict(SCOPE, **{"on-demand workflow start": "c1"})
        replies = [*({"action": name} for name in actions.values()), scope, {"launchMechanism": None},
                   {"actions": actions, "sequence": "listed order"}]
        # The input binder sees the same term twice and asks which role it actually supplies.
        for obj in ("tela-14", "tela-29", "tela-38"):
            replies.extend(({"unit": obj, "caption": obj, "extra": None}, {"input": "unit"}))
        replies.append(dict.fromkeys(clauses, "satisfied"))
        model = Model(list(map(json.dumps, replies)), selected=("FOLD",))
        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(LlamaGrammar=grammar_stub())}):
            response, _, _ = catalog_completion(model, data, 4096)
        intent = response["normalizedIntent"]
        self.assertNotIn("triggers", intent)
        body = intent["workflows"][0]["body"]
        self.assertEqual(list(actions.values()), [node["capability"] for node in body])
        self.assertEqual([{"unit": obj} for obj in ("tela-14", "tela-29", "tela-38")],
                         [node["params"] for node in body])
        draft = catalog_draft(StagedDialogue(data))
        recovery = Mock(side_effect=[{"sequence": "uncertain"}, *({"operation": n} for n in actions.values())])
        expected = instruction_order(draft, set(actions.values()), clauses, {}, recovery)
        self.assertEqual(list(actions.values()), [cmd.label for cmd in expected])
        reordered = deepcopy(intent)
        reordered["workflows"][0]["body"].reverse()
        with self.assertRaisesRegex(ValueError, "order"):
            check_instruction_order(draft, reordered, expected, Mock())
        for response in ("compound", "none", "DRY"):
            model = Mock(side_effect=[{"action": "DRY"}, {"action": response}])
            self.assertEqual({"FOLD"}, atomic_inventory(draft, {"FOLD"}, clauses, {}, model))

    def test_a_manual_launch_needs_its_own_clause_evidence_even_without_a_gate(self):
        from catalog_author import ControlSelection
        d = StagedDialogue(inputs())
        key = "on-demand workflow start"
        for text, quote in (("Třiď box-43.", None), ("Spusť tuto úlohu ručně.", "Spusť tuto úlohu ručně")):
            answer = Mock(return_value={"launchMechanism": quote})
            scope = ControlSelection.resolve_controls(dict(SCOPE, **{key: "c1"}), {"c1": text},
                                                      d, RequestedOperations(d), answer)
            self.assertEqual(bool(quote), key in scope["controls"])
            self.assertEqual(text, answer.call_args.args[0][-1]["content"])
