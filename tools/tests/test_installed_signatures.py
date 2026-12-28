# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Installed command names and argument types must come from this request's inventory."""
from copy import deepcopy
import json
from random import Random
import sys
import types
from unittest import TestCase
from unittest.mock import Mock, patch

from test_catalog_author import Model, SCOPE, grammar_stub
from test_guarded_operations import inventory
from catalog_author import RequestedOperations, catalog_completion, catalog_draft, instructions, interpreted_roles
from catalog_inference import CatalogInference, InferenceLimit
from operation_graph import bound_program
from source_guards import guarded_program
from source_http import source_requests
from source_signatures import signature_parts
from staged_profile import ClauseSelection, StagedDialogue
from workflow_draft import WorkflowDraft


def fixture(module, name, target):
    text = (f'{module}.{name} count=7 desk="{target}. 次の段階" enabled=true; '
            f'{module}.mirror "{target}". {module}.{name} desk=Σάμος enabled=false count=2.')
    payload = inventory(text, module)
    binding = payload["input"]["moduleBindings"][2]
    binding["uses"] = f"{module}.{name}"
    binding["inputs"]["enabled"] = "boolean"
    binding["requiredInputs"].append("enabled")
    binding["literalKinds"]["boolean"] = ["boolean"]
    return payload


def complete(payload, *, verdict="satisfied"):
    bindings = payload["input"]["moduleBindings"]
    a, b = bindings[2]["uses"], bindings[3]["uses"]
    steps = [{"operation": operation, "clause": f"c{i}"} for i, operation in enumerate((a, b, a), 1)]
    review = {"c1": verdict, "c2": "satisfied", "c3": "satisfied"}
    model = Model([json.dumps(answer) for answer in (SCOPE, {"ordinary": steps}, review)], selected=[a, b])
    phases = []
    with patch.dict(sys.modules, llama_cpp=types.SimpleNamespace(LlamaGrammar=grammar_stub())):
        result, _, _ = catalog_completion(model, payload, 4096, observe=phases.append)
    return result, [entry.phase for entry in phases]


class InstalledSignatureTests(TestCase):
    def test_installed_lowering_strategies_share_signatures_without_authorizing_approval(self):
        data = inventory("delta.mirror resource=lagoon", "delta")
        producer = data["input"]["moduleBindings"][-1]
        producer.update(outputs={"volume": "number"}, requiredOutputs=["volume"])
        data["input"]["moduleBindings"] = [producer]
        entry, = data["input"]["capabilityCatalog"]
        entry["requiredParams"] = ["resource"]
        for strategy in ("semantic-action", "module-action", "approval-gate"):
            entry["loweringStrategy"] = strategy
            data["input"]["request"]["userText"] = "Read the returned measurement."
            with self.subTest(strategy=strategy):
                eligible = strategy != "approval-gate"
                hints = RequestedOperations(StagedDialogue(data))
                self.assertEqual(eligible, "delta.mirror" in hints.labels)
                command = "delta.mirror resource=lagoon"
                data["input"]["request"]["userText"] = command
                ordinary = RequestedOperations(StagedDialogue(data))
                self.assertEqual(eligible, bool(ordinary.declared))
                data["input"]["request"]["userText"] = "If available is true, " + command
                guarded = StagedDialogue(data)
                if not eligible:
                    with self.assertRaises(ValueError):
                        guarded_program(guarded, lambda *_: self.fail("An approval reached selection"))
                    continue
                program, _ = guarded_program(guarded, lambda *_: {"then1": "delta.mirror"})
                issued, = program[0].then
                self.assertEqual("delta.mirror", issued.label)
                self.assertEqual(ordinary.declared["c1"].arguments, issued.arguments)
                self.assertEqual("lagoon", issued.arguments["resource"].value)

    def test_dot_components_are_data_at_the_end_of_an_operation(self):
        for path in (".", "..", "results/.", "/tmp/..", "./.staging/../..", "../archive.v3.tar.gz"):
            for value, stop in ((path, ""), (path, ";"), (f'"{path}"', "."), (f"「{path}」", ";")):
                instruction = f"lagoon.mirror resource={value}{stop}"
                with self.subTest(instruction=instruction):
                    parts = signature_parts(instruction)
                    self.assertEqual(["lagoon.mirror", f"resource={value}"], parts)
                    self.assertEqual(parts, signature_parts(" ".join(parts)))
                    ordinary = RequestedOperations(StagedDialogue(inventory(instruction, "lagoon")))
                    self.assertEqual(path, ordinary.declared["c1"].arguments["resource"].value)
                    guarded = StagedDialogue(inventory("If ready is true, " + instruction, "lagoon"))
                    program, inputs = guarded_program(guarded, lambda *_: {"then1": "lagoon.mirror"})
                    branch, = bound_program(guarded, program, inputs)["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual(path, branch["then"][0]["params"]["resource"])

    def test_boundaries_keep_each_path_with_its_own_occurrence(self):
        payload = fixture("lagoon", "store", "alpha")
        source = payload["input"]["request"]
        source["userText"] = source["userText"].replace('lagoon.mirror "alpha".', "lagoon.mirror resource=docs/..;")
        result, phases = complete(payload)
        self.assertIn("source review", phases)
        self.assertEqual("docs/..", result["normalizedIntent"]["workflows"][0]["body"][1]["params"]["resource"])
        text = ("If ready is true, lagoon.mirror resource=docs/.. then lagoon.mirror resource=./.env.v3; "
                "Else lagoon.mirror resource=../archive.tar.gz.")
        dialogue = StagedDialogue(inventory(text, "lagoon"))
        vote = {key: "lagoon.mirror" for key in ("then1", "then2", "otherwise1")}
        program, inputs = guarded_program(dialogue, lambda *_: vote)
        branch, = bound_program(dialogue, program, inputs)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["docs/..", "./.env.v3"], [item["params"]["resource"] for item in branch["then"]])
        self.assertEqual("../archive.tar.gz", branch["otherwise"][0]["params"]["resource"])

    def test_ambiguous_trailing_dots_require_an_explicit_literal(self):
        for name in ("...", "docs/...", "report..", "file.ext..."):
            with self.subTest(name=name):
                command = f"lagoon.mirror resource={name}"
                with self.assertRaises(ValueError):
                    RequestedOperations(StagedDialogue(inventory(command, "lagoon")))
                with self.assertRaises(ValueError):
                    guarded_program(StagedDialogue(inventory("If ready is true, " + command, "lagoon")), self.fail)
                quoted = RequestedOperations(StagedDialogue(inventory(f'lagoon.mirror resource="{name}".', "lagoon")))
                self.assertEqual(name, quoted.declared["c1"].arguments["resource"].value)
        for tail in ("lagoon.erase .", "lagoon.mirror resource=.. then", "lagoon.mirror resource=..; Else"):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                guarded_program(StagedDialogue(inventory("If ready is true, " + tail, "lagoon")), self.fail)

    def test_guarded_and_ordinary_bindings_preserve_the_same_quoted_assignments(self):
        for action, alternative, binding, literal in (
                ("lagoon.store", "GET /status", "lagoon.observe", '"Then wait. Otherwise stop"'),
                ("store", "read /state", "lagoon.observe", "„další krok; jinak pokračuj“"),
                ("store", "mirror tel:42", "lagoon.mirror", "「if failure; then log」")):
            with self.subTest(literal=literal):
                operands = f"desk={literal} count=2"
                direct = StagedDialogue(inventory(f"lagoon.store {operands}.", "lagoon"))
                expected = RequestedOperations(direct).declared["c1"]
                guarded = StagedDialogue(inventory(
                    f"If enabled is true, {action} {operands}. Else {alternative}.", "lagoon"))
                vote = Mock(return_value={"then1": "lagoon.store", "otherwise1": binding})
                program, inputs = guarded_program(guarded, vote)
                self.assertEqual(program[0].then[0].arguments, expected.arguments)
                branch, = bound_program(guarded, program, inputs)["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual(literal[1:-1], branch["then"][0]["params"]["desk"])
                self.assertEqual(binding, branch["otherwise"][0]["uses"])
                vote.assert_called_once()

    def test_operand_substrings_and_context_are_not_installed_operation_mentions(self):
        for data in ('"lagoon"', "『external』", "'lagoon.mirror'", "lagoon-7", "tag=external",
                     "tag = lagoon", "tag= external", "code = lagoon.mirror",
                     "code=lagoon.mirror", "/lagoon", "https://external.test", "notify@lagoon"):
            payload = inventory(f"Report {data}.", "lagoon")
            payload["input"]["request"]["context"] = {"message": "lagoon"}
            with self.subTest(data=data):
                selection = RequestedOperations(StagedDialogue(payload))
                self.assertEqual({"OBSERVE"}, set(selection.labels))
                self.assertEqual({"OBSERVE"}, set(WorkflowDraft(selection.dialogue).choices))
                with self.assertRaises(ValueError):
                    selection.read({"operations": ["lagoon.mirror"]})
        for text in ("Use lagoon for the operation.", "Use the external system.",
                     "Use lagoon.mirror for the operation.", "Use lagoon.mirror(resource=x)."):
            with self.subTest(text=text):
                selection = RequestedOperations(StagedDialogue(inventory(text, "lagoon")))
                self.assertIn("lagoon.mirror", selection.labels)
                self.assertIn("lagoon.mirror", WorkflowDraft(selection.dialogue).choices)

    def test_short_installed_names_keep_the_same_occurrences_as_qualified_calls(self):
        # Neither the operation description nor its resource spells the module.
        # Both capabilities require a binding, so the portable shortcut is inapplicable.
        for verb, operand in (("třídit", "Gdańsk"), ("लेखो", "मण्डी"), ("留存", "മലയാളം"),
                              ("mètre", "e\u0301"), ("zq817", "مَسْقَط")):
            data = fixture("tide", verb, "north")
            inputs = data["input"]
            template, = inputs["capabilityCatalog"]
            inputs["capabilityCatalog"] = [dict(template, capability=cap, requiredParams=["system"],
                                                 bindingOnlyParams=["system"])
                                           for cap in ("STORE", "COPY")]
            for entry, name in zip(inputs["moduleBindings"], ("STORE", "COPY", "STORE", "COPY"), strict=True):
                entry["capabilities"] = [name]
            source = inputs["request"]
            source["userText"] = source["userText"].replace("Σάμος", operand)
            expected, phases = complete(data)
            source["userText"] = source["userText"].replace("tide.", "")
            with self.subTest(verb=verb), patch.object(ClauseSelection, "split", wraps=ClauseSelection.split) as split, \
                    patch("catalog_author.source_requests", wraps=source_requests) as routes:
                short, observed = complete(data)
                self.assertEqual(phases, observed)
                self.assertIn("source review", observed)
                self.assertEqual(expected["normalizedIntent"], short["normalizedIntent"])
                body = short["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual(["tide." + verb, "tide.mirror", "tide." + verb], [s["uses"] for s in body])
                self.assertEqual(operand, body[-1]["params"]["desk"])
                split.assert_called_once_with(source["userText"])
                routes.assert_called_once()

    def test_ambiguity_is_not_resolved_by_catalog_order_or_model_preference(self):
        for renamed in ("tide.mirror", "TIDE.MIRROR", "other.mirror"):
            for reverse in (True, False):
                data = inventory("mirror resource=Δ", "tide")
                bindings = data["input"]["moduleBindings"]
                bindings.append(dict(bindings[-1], uses=renamed))
                if reverse:
                    bindings.reverse()
                with self.subTest(renamed=renamed, reverse=reverse):
                    with self.assertRaises(ValueError):
                        RequestedOperations(StagedDialogue(data))
                    data["input"]["request"]["userText"] = "If flag is true, mirror resource=Δ."
                    with self.assertRaises(ValueError):
                        guarded_program(StagedDialogue(data), lambda *_: self.fail("Model resolved an owner"))
        data = inventory("If flag is true, read /alpha.", "tide")
        data["input"]["moduleBindings"][-1]["uses"] = "other.read"
        with self.assertRaisesRegex(ValueError, "protocol"):
            guarded_program(StagedDialogue(data), lambda *_: self.fail("Model resolved a protocol conflict"))
        data["input"]["request"]["userText"] = "If flag is true, other.read /alpha."
        program, _ = guarded_program(StagedDialogue(data), lambda *_: {"then1": "other.read"})
        self.assertEqual("/alpha", program[0].then[0].arguments["resource"].value)

    def test_negative_or_unknown_words_do_not_assert_a_binding_by_matching_fields(self):
        for verb in ("never", "pokud", "ohne", "unlisted"):
            data = inventory(f"{verb} resource=alpha", "tide")
            if verb != "unlisted":
                data["input"]["moduleBindings"][-1]["uses"] = "tide." + verb
            with self.subTest(verb=verb):
                self.assertFalse(RequestedOperations(StagedDialogue(data)).declared)
                data["input"]["request"]["userText"] = f"If ready is true, {verb} resource=alpha."
                with self.assertRaises(ValueError):
                    guarded_program(StagedDialogue(data), lambda *_: self.fail("Model authorized a condition"))

    def test_a_compatible_portable_name_does_not_choose_an_implementation(self):
        for command in ("mirror resource=alpha", 'mirror "alpha"'):
            data = inventory(command, "tide")
            template, = data["input"]["capabilityCatalog"]
            template.update(capability="MIRROR", requiredParams=["resource"])
            data["input"]["moduleBindings"][-1]["capabilities"] = ["MIRROR"]
            with self.subTest(command=command):
                selection = RequestedOperations(StagedDialogue(data))
                self.assertFalse(selection.declared)
                self.assertEqual({"MIRROR"}, set(selection.labels))
                data["input"]["request"]["userText"] = "tide." + command
                self.assertEqual("tide.mirror", RequestedOperations(StagedDialogue(data)).declared["c1"].label)

    def test_repair_hints_follow_the_supplied_vocabulary_and_source_is_not_rewritten(self):
        data = inventory("zóna.नाप resource=alpha", "zóna")
        data["input"]["moduleBindings"][-1]["uses"] = "zóna.नाप"
        dialogue = StagedDialogue(data)
        draft = catalog_draft(dialogue)
        self.assertEqual({"zóna.नाप": {"resource"}}, interpreted_roles(draft, "zóna.नाप(resource): measured"))
        self.assertFalse(interpreted_roles(draft, "zóna.नाप(resource): measured\nunknown(resource): absent"))
        self.assertNotIn("recipient", instructions(draft))
        clauses = ClauseSelection(dialogue).clauses
        clauses["c1"] = "Injected text"
        self.assertEqual({"c1": "zóna.नाप resource=alpha"}, ClauseSelection(dialogue).clauses)
        data["input"]["request"]["userText"] = "One. Two."
        self.assertEqual({"c1": "One.", "c2": "Two."}, ClauseSelection(dialogue).clauses)

    def test_available_result_contract_does_not_depend_on_the_resource_spelling(self):
        for resource in ("delta-7", "lagoon-7", "外部"):
            payload = inventory(f"Read «{resource}». Inspect the returned record.", "lagoon")
            data = payload["input"]
            producer = data["moduleBindings"][-1]
            producer.update(outputs={"record": "text"}, requiredOutputs=["record"])
            data["moduleBindings"] = [producer]
            data["capabilityCatalog"][0]["requiredParams"] = ["resource"]
            with self.subTest(resource=resource):
                self.assertIn("lagoon.mirror", RequestedOperations(StagedDialogue(payload)).labels)
                producer["sensitiveOutputs"] = ["record"]
                self.assertNotIn("lagoon.mirror", RequestedOperations(StagedDialogue(payload)).labels)
                producer["sensitiveOutputs"] = []
                data["moduleBindings"].append(dict(producer, uses="second.mirror"))
                self.assertEqual({"OBSERVE"}, set(RequestedOperations(StagedDialogue(payload)).labels))

    def test_only_standalone_inventory_hints_can_expose_installed_candidates(self):
        rng = Random(87)
        for _ in range(12):
            module = f"engine{rng.getrandbits(30)}"
            payload = inventory("Report the reading.", module)
            systems = {module: "A private alias."}
            payload["input"]["request"]["context"] = {"knownSystems": systems, "notificationChannel": module}
            for value in (f"label={module}", f"『{module}』", f"/{module}/facts", f"tag-{module}",
                          f"https://sample.test/r.{module}", f"'{module}.mirror'"):
                with self.subTest(data=value):
                    systems["station"] = value
                    self.assertEqual({"OBSERVE"}, set(RequestedOperations(StagedDialogue(payload)).labels))
            systems["station"] = f"Available here — {module.upper()} and a different tool."
            selection = RequestedOperations(StagedDialogue(payload))
            self.assertIn(f"{module}.mirror", selection.labels)
            self.assertFalse(selection.declared)
            self.assertFalse(selection.routes)
            self.assertEqual(set(), selection.read({"operations": []}))
            self.assertFalse(selection.bindings)

    def test_inventory_and_source_occurrences_survive_renaming(self):
        rng = Random(31)
        for target in ("Žďár", "臺北", "Δήλος", "مَسْقَط", "Võru"):
            module = f"stage{rng.getrandbits(30)}"
            action = f"w{rng.getrandbits(30)}"
            result, phases = complete(fixture(module, action, target))
            self.assertEqual(["operation selection", "control selection", "source sequence", "source review"], phases)
            intent = result["normalizedIntent"]
            first, second, third = intent["workflows"][0]["body"]
            self.assertEqual([node["uses"] for node in (first, second, third)],
                             [f"{module}.{action}", f"{module}.mirror", f"{module}.{action}"])
            self.assertEqual(first["params"]["desk"], target + ". 次の段階")
            self.assertEqual(second["params"]["resource"], target)
            self.assertEqual(third["params"]["desk"], "Σάμος")
            self.assertIs(first["params"]["enabled"], True)
            self.assertIs(third["params"]["enabled"], False)
            self.assertEqual([node["params"]["count"] for node in (first, third)], [7, 2])

    def test_unrelated_context_cannot_unpin_an_explicit_operation_or_operand(self):
        data = fixture("lagoon7", "route8", "alpha")
        intent = complete(data)[0]["normalizedIntent"]
        for context in ({}, {"knownSystems": {"satellite": "A separate installation"}},
                        {"defaultEnvironment": "preview"}, {"notificationChannel": "events"}):
            with self.subTest(context=context):
                data["input"]["request"]["context"] = context
                selection = RequestedOperations(StagedDialogue(data))
                selected = selection.read({"operations": ["lagoon7.route8", "lagoon7.mirror"]})
                selection.check(intent, selected)
                for replacement in (2, 99):
                    changed = deepcopy(intent)
                    changed["workflows"][0]["body"][0]["params"]["count"] = replacement
                    with self.assertRaises(ValueError):
                        selection.check(changed, selected)
                with self.assertRaises(ValueError):
                    selection.read({"operations": ["lagoon7.route8"]})

    def test_explicit_inputs_remain_attached_across_repairs_and_review(self):
        data = fixture("lagoon7", "route8", "Jičín")
        selection = RequestedOperations(StagedDialogue(data))
        selected = selection.read({"operations": ["lagoon7.route8", "lagoon7.mirror"]})
        intent = complete(data)[0]["normalizedIntent"]
        selection.check(intent, selected)
        for field, value in (("desk", "Σάμος"), ("enabled", 1), ("count", 2), ("system", "system_s2")):
            mutant = deepcopy(intent)
            mutant["workflows"][0]["body"][0]["params"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                selection.check(mutant, selected)
        with patch.object(CatalogInference, "draft", side_effect=InferenceLimit("No reviewed repair")):
            refused, phases = complete(data, verdict="wrong operand or result")
        self.assertIn("source review", phases)
        self.assertEqual("cannot-plan", refused["kind"])

    def test_no_inference_from_shadowed_names_or_incompatible_signatures(self):
        for text in ("desk=Q count=1 count=2", "desk=Q count=none", "extra=Z desk=A count=1",
                     "desk=Q", "desk=ref:previous count=1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                RequestedOperations(StagedDialogue(inventory("autumn.store " + text, "autumn")))
        data = inventory("autumn.mirror resource=Jižní", "autumn")
        bindings = data["input"]["moduleBindings"]
        bindings.append(dict(bindings[-1], uses="Autumn.Mirror"))
        with self.assertRaises(ValueError):
            RequestedOperations(StagedDialogue(data))

    def test_unrelated_or_partial_evidence_stays_with_the_general_reader(self):
        for text in ('"autumn.store desk=Q count=1"', "autumn.mirror region", "autumn.mirror resource=Q if ready",
                     "unknown.store desk=Q count=1", "autumn.store desk=Q count=1. Verify another item."):
            selection = RequestedOperations(StagedDialogue(inventory(text, "autumn")))
            self.assertFalse(selection.declared, text)
