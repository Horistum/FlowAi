# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Public contracts, source record expansion and independent failure regions."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from composed_profile import RequestInventory, check_inventory
from operations_profile import GroundedArguments
from staged_profile import StagedDialogue
from workflow_draft import WorkflowDraft


def declaration(name, required, optional=()):
    return {"capability": name, "requiredParams": required, "optionalParams": list(optional),
            "description": name, "bindingOnlyParams": [], "requiredDesignQuestions": [], "loweringStrategy": "standard"}


class ComposedAuthorTests(unittest.TestCase):
    def setUp(self):
        self.text = ("For tide-7 with id 6 and wind-2 with id 9, use gauge.read against survey-hub. "
                     "Request /readings/{name}/{number}. Publish each observation to day-shift. "
                     "On error report failure and continue. Leave tide-9 alone.")
        self.binding = {"uses": "gauge.read", "capabilities": ["OBSERVE"], "inputs": {"path": "text"},
                        "outputs": {"reading": "text"}, "requiredOutputs": ["reading"], "requiredInputs": ["path"],
                        "requiredSystemConfig": {"gauge": []}, "publicSystemInputs": {"gauge": {"endpoint": "text"}},
                        "literalKinds": {"text": ["text"]}, "sensitiveInputs": [], "additionalParams": False,
                        "continuity": {"requires": [], "provides": []}}
        data = {"request": {"userText": self.text, "context": {}, "mode": "DRAFT"}, "userAnswers": [],
                "previousResponse": None, "compilerFeedback": None, "moduleBindings": [self.binding],
                "capabilityCatalog": [declaration("OBSERVE", ["path"]), declaration("PUBLISH", ["recipient"], ["content"])]}
        self.dialogue = StagedDialogue({"input": data, "output_schema": {"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]}})
        self.draft = WorkflowDraft(self.dialogue, composed=True)
        self.program = ('for item1, item2 in [("tide-7", "6"), ("wind-2", "9")]:\n'
                        '    try:\n'
                        '        result1 = action("gauge.read", path=fill("/readings/{name}/{number}", name=item1, number=item2), system=using(endpoint="survey-hub"))\n'
                        '        PUBLISH(recipient="day-shift", content=result1.reading)\n'
                        '    except Failure:\n'
                        '        PUBLISH(recipient="day-shift", content=words(item1, "failure"))')

    def test_expanded_rows_keep_data_identity_and_separate_recovery(self):
        proposal = self.draft.read(self.program)
        intent = proposal["normalizedIntent"]
        a, b = intent["workflows"][0]["body"]
        for region, subject, number in ((a, "tide-7", "6"), (b, "wind-2", "9")):
            producer, consumer = region["body"]
            self.assertEqual(f"/readings/{subject}/{number}", producer["params"]["path"])
            self.assertEqual(f"ref:{producer['id']}.reading", consumer["params"]["content"])
            self.assertEqual("recover", region["disposition"])
            self.assertEqual(subject + " failure", region["onFailure"][0]["params"]["content"])
            system = next(s for s in intent["systems"] if s["name"] == producer["params"]["system"])
            self.assertEqual({"endpoint": "survey-hub"}, system["config"])
        self.assertNotEqual(a["body"][0]["id"], b["body"][0]["id"])
        check_inventory(proposal, {"OBSERVE", "PUBLISH"}, set(), ["recover", "recover"])

    def test_local_result_names_can_recur_without_crossing_control_regions(self):
        draft = WorkflowDraft(self.dialogue, composed=True, source_review=True)
        observe = 'reading = action("gauge.read", path="tide-7", system=using(endpoint="survey-hub"))'
        publish = 'PUBLISH(recipient="day-shift", content=reading.reading)'
        region = f'with retry(attempts=2, delay=1):\n    {observe}\n    {publish}'
        body = draft.read(region + "\n" + region)["normalizedIntent"]["workflows"][0]["body"]
        for retry in body:
            source, consumer = retry["body"]
            self.assertEqual("ref:" + source["id"] + ".reading", consumer["params"]["content"])
        self.assertNotEqual(body[0]["body"][0]["id"], body[1]["body"][0]["id"])
        with self.assertRaisesRegex(ValueError, "earlier result assigned in this scope"):
            draft.read(region + "\n" + publish)
        with self.assertRaisesRegex(ValueError, "earlier result assigned in this scope"):
            draft.read(f'try:\n    {observe}\nexcept Failure:\n    {publish}')

    def test_shadowing_preserves_preceding_consumers_and_restores_outer_binding(self):
        draft = WorkflowDraft(self.dialogue, composed=True, source_review=True)
        first = 'reading = action("gauge.read", path="tide-7", system=using(endpoint="survey-hub"))'
        second = first.replace("tide-7", "wind-2")
        publish = 'PUBLISH(recipient="day-shift", content=reading.reading)'
        body = draft.read("\n".join((first, publish, second, publish, 'try:', '    ' + first,
                                      '    ' + publish, 'except Failure:', '    ' + publish,
                                      publish)))["normalizedIntent"]["workflows"][0]["body"]
        a, seen_a, b, seen_b, control, after = body
        for consumer, source in ((seen_a, a), (seen_b, b), (control["body"][1], control["body"][0]),
                                 (control["onFailure"][0], b), (after, b)):
            self.assertEqual("ref:" + source["id"] + ".reading", consumer["params"]["content"])
        with self.assertRaisesRegex(ValueError, "own name"):
            self.draft.read(first + "\n" + second)

    def test_source_rows_and_templates_reject_fabricated_data_and_code(self):
        for old, new in (("tide-7", "tide-70"), ("/readings/", "/private/"), ("number=item2", "extra=item2"),
                         ("number=item2", "number=build(item2)"), ("item1, item2 in", "item1, item1 in"),
                         ("endpoint=", "credential="), ("survey-hub", "some-other-host")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                self.draft.read(self.program.replace(old, new))
        with self.assertRaises(ValueError):
            self.draft.read(self.program + '\nPUBLISH(recipient="day-shift", content=result1.reading)')

    def test_source_record_interpolation_preserves_templates_and_named_columns(self):
        program = self.program.replace("item1", "station").replace("item2", "reading")
        program = program.replace('fill("/readings/{name}/{number}", name=station, number=reading)',
                                  'f"/readings/{station}/{reading}"')
        body = self.draft.read(program)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["/readings/tide-7/6", "/readings/wind-2/9"],
                         [region["body"][0]["params"]["path"] for region in body])
        formatted = program.replace('f"/readings/{station}/{reading}"',
                                    '"/readings/{name}/{number}".format(name=station, number=reading)')
        self.assertEqual(self.draft.read(program), self.draft.read(formatted))
        for expr in ('f"/other/{station}/{reading}"', 'f"/readings/{station.upper()}/{reading}"',
                     'f"/readings/{station!r}/{reading}"', 'f"/readings/{station}/{reading}/suffix"'):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                self.draft.read(program.replace('f"/readings/{station}/{reading}"', expr))

    def test_named_source_records_and_constants_are_immutable_and_grounded(self):
        declared = ('records = [("tide-7", 6), ("wind-2", 9)]\nrecipient = "day-shift"\n'
                    + self.program.replace('[("tide-7", "6"), ("wind-2", "9")]', "records")
                        .replace('recipient="day-shift"', 'recipient=recipient'))
        self.assertEqual(self.draft.read(self.program), self.draft.read(declared))
        table = declared.replace('("wind-2", 9)', '[station, 9]').replace('("tide-7", 6)', '["tide-7", 6]')
        self.assertEqual(self.draft.read(self.program), self.draft.read('station = "wind-2"\n' + table))
        with self.assertRaises(ValueError):
            self.draft.read(table)
        for changed in (declared.replace("tide-7", "unlisted-station"),
                        declared.replace('recipient = "day-shift"', 'recipient = "day-shift"\nrecipient = "survey-hub"'),
                        declared.replace('item1, item2 in records', 'recipient, item2 in records'),
                        declared.replace('"wind-2", 9', '"wind-2", 99')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.draft.read(changed)

    def test_incomplete_or_different_obligations_require_repair(self):
        proposal = self.draft.read(self.program)
        for caps, forbidden, outcomes in (({"OBSERVE", "PUBLISH", "ARCHIVE"}, set(), ["recover", "recover"]),
                                          ({"OBSERVE", "PUBLISH"}, {("PUBLISH", "day-shift")}, ["recover", "recover"]),
                                          ({"OBSERVE", "PUBLISH"}, set(), ["propagate", "recover"])):
            with self.assertRaises(ValueError):
                check_inventory(proposal, caps, forbidden, outcomes)

    def inventory(self, **overrides):
        packet = dict(operations=["PUBLISH"], forbidden=[], terms=[], instructions="Deliver observation",
                      records=False, repeat=False, manualLaunch=False, dataBranch=False, handlers=[],
                      approvalWording=False, notificationSubject=False, notificationBody=False, bindings=[], operands=[])
        return {**packet, **overrides}

    def test_literal_evidence_binds_only_its_declared_occurrence_and_field(self):
        inventory = RequestInventory(self.dialogue)
        facts = [{"operation": "PUBLISH", "occurrence": i, "field": "recipient", "value": {"source": name}}
                 for i, name in enumerate(("day-shift", "survey-hub"), 1)]
        packet = self.inventory(operands=facts)
        draft, _, _ = inventory.prepare(packet)
        proposal = draft.read("PUBLISH()\nPUBLISH()")
        body = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual(["day-shift", "survey-hub"], [step["params"]["recipient"] for step in body])
        with self.assertRaisesRegex(ValueError, "missing"):
            draft.read("PUBLISH()")
        with self.assertRaisesRegex(ValueError, "source evidence"):
            draft.read('PUBLISH(recipient="survey-hub")\nPUBLISH()')
        for change in ({"value": {"source": "fabricated"}}, {"field": "other"}, {"occurrence": 0}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                inventory.prepare(self.inventory(operands=[{**facts[0], **change}]))

    def test_case_resolution_preserves_source_spelling_and_rejects_ambiguity(self):
        inventory = RequestInventory(self.dialogue)
        self.assertEqual("day-shift", inventory.source_span("Day-shift"))
        self.dialogue.arguments = GroundedArguments({"request": {"userText": "Compare Queue-X with queue-x.", "context": {}},
                                                    "userAnswers": []})
        with self.assertRaisesRegex(ValueError, "unique"):
            inventory.source_span("QUEUE-X")

    def test_only_declared_semantic_fields_can_receive_a_localized_state(self):
        self.dialogue.capabilities["PUBLISH"]["localizableParams"] = ["content"]
        packet = self.inventory(terms=[{"source": "observation", "state": "observed"}],
                                operands=[{"operation": "PUBLISH", "occurrence": 1,
                                           "field": "content", "value": {"source": "observation"}}])
        draft, _, _ = RequestInventory(self.dialogue).prepare(packet)
        body = draft.read('PUBLISH(recipient="day-shift")')["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"recipient": "day-shift", "content": "observed"}, body[0]["params"])
        with self.assertRaisesRegex(ValueError, "semantic operand"):
            draft.read('PUBLISH(recipient=term("observation"))')

    def test_typed_system_context_cannot_supply_a_wrong_literal_kind(self):
        self.binding["publicSystemInputs"]["gauge"]["options"] = "object"
        self.binding["literalKinds"]["object"] = ["map"]
        self.dialogue.arguments.context.update({"/settings": {"scale": 2}, "/wrong": "plain text"})
        config = self.program.replace('endpoint="survey-hub"', 'options=context("/settings")')
        intent = self.draft.read(config)["normalizedIntent"]
        self.assertEqual({"options": {"scale": 2}}, intent["systems"][0]["config"])
        with self.assertRaisesRegex(ValueError, "literal kinds"):
            self.draft.read(config.replace("/settings", "/wrong"))

    def test_compact_handler_contract_applies_to_each_independently_expanded_record(self):
        proposal = self.draft.read(self.program)
        self.assertEqual(["recover"], self.draft.handler_template)
        check_inventory(proposal, {"OBSERVE", "PUBLISH"}, set(), ["recover"], handler_template=self.draft.handler_template)
        with self.assertRaisesRegex(ValueError, "outcomes"):
            check_inventory(proposal, {"OBSERVE", "PUBLISH"}, set(), ["propagate"], handler_template=self.draft.handler_template)

    def test_real_native_grammars_compile_for_selected_and_empty_optional_roles(self):
        try:
            from llama_cpp import LlamaGrammar
        except ImportError:
            self.skipTest("llama-cpp-python is optional")
        inventory = RequestInventory(self.dialogue)
        LlamaGrammar.from_json_schema(json.dumps(inventory.schema()), verbose=False)
        LlamaGrammar.from_string(self.draft.grammar(), verbose=False)
        draft, _, _ = inventory.prepare(self.inventory())
        LlamaGrammar.from_string(draft.grammar(), verbose=False)

    def test_returned_values_bind_to_the_exact_earlier_occurrence(self):
        facts = [{"operation": "PUBLISH", "occurrence": 2, "field": "content",
                  "value": {"producer": "PUBLISH", "occurrence": 1, "output": ""}}]
        draft, _, _ = RequestInventory(self.dialogue).prepare(self.inventory(operands=facts))
        intent = draft.read('PUBLISH(recipient="day-shift")\nPUBLISH(recipient="survey-hub")')["normalizedIntent"]
        first, second = intent["workflows"][0]["body"]
        self.assertEqual("ref:" + first["id"], second["params"]["content"])
        self.assertIn(first["id"], second["requires"])
        facts[0]["value"]["occurrence"] = 2
        draft, _, _ = RequestInventory(self.dialogue).prepare(self.inventory(operands=facts))
        with self.assertRaisesRegex(ValueError, "earlier"):
            draft.read('PUBLISH(recipient="day-shift")\nPUBLISH(recipient="survey-hub")')

    def test_partial_template_cannot_drop_the_query_or_identifier_suffix(self):
        args = GroundedArguments({"request": {"userText": "Read /objects/{name}/status?limit=20 for ring-7.",
                                               "context": {}}, "userAnswers": []})
        for truncated in ("/objects/{name}/status", "/objects/{name}/status?limit", "/objects/{name}"):
            with self.assertRaisesRegex(ValueError, "complete template"):
                args.formatted(truncated, {"name": {"quote": "ring-7"}})

    def test_source_handles_omit_bound_arguments_and_cannot_reorder_occurrences(self):
        facts = [{"operation": "PUBLISH", "occurrence": i, "field": "recipient", "value": {"source": name}}
                 for i, name in enumerate(("day-shift", "survey-hub"), 1)]
        draft, _, _ = RequestInventory(self.dialogue).prepare(self.inventory(operands=facts))
        self.assertNotIn('"recipient="', draft.grammar())
        intent = draft.read("step1()\nstep2()")["normalizedIntent"]
        self.assertEqual(["day-shift", "survey-hub"], [s["params"]["recipient"] for s in intent["workflows"][0]["body"]])
        with self.assertRaisesRegex(ValueError, "out of source order"):
            draft.read("step2()\nstep1()")
