"""Generate source contracts independently of the author and mutate the resulting plans."""
from copy import deepcopy
from itertools import permutations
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
from source_sequence import source_sequence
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
    source = f"API at {origin}. Use {declarations}. {policy} Apply the procedure separately to every row."
    d = dialogue(source)
    d.inputs["request"]["context"] = {"objects": rows}
    d.arguments = type(d.arguments)(d.inputs)
    draft, selection = catalog_draft(d), RequestedOperations(d)
    selected = selection.read({"operations": ["INVOKE"]})
    selection.route_coverage.read(dict.fromkeys(selection.routes, "for each record"))
    clauses = ClauseSelection(d).clauses
    packet = {"ordinary": [{"operation": f"route{i + 1}", "clause": "c2",
                             "policy": "retry_c3" if i == retry_index else "once"} for i in order],
              "onFailure": [{"operation": "route3", "clause": "c2"}],
              "afterHandling": rng.choice(("recover", "propagate"))}
    decisions = Mock(side_effect=[packet])
    result, observed = source_sequence(draft, selection, selected, clauses, bool(index % 2), decisions,
                                       protected=True, policies=draft.source_retries)
    assert decisions.call_count == 1  # A complete structured table needs no model transcription.
    expected = []
    for row in rows:
        expected.append([(verbs[i], paths[i].format(**row), (attempts, delay) if i == retry_index else None)
                         for i in (*order, 2)])
    return result["normalizedIntent"], selection, observed, expected, packet["afterHandling"]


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
            ask = Mock(return_value={"phrase": None})
            review_source_operands(d, intent, {"c1": text}, ask)
            first, second = intent["workflows"][0]["body"]
            self.assertEqual({"item": "node-77", "snapshot": "seed-99"}, first["params"])
            self.assertEqual({"asset": "node-77"}, second["params"])
            self.assertEqual([first["id"]], second["requires"])
