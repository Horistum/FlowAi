# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Unsupported optional text can only be omitted or replaced after an independent decision."""
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from test_catalog_author import Model, grammar_stub, inputs
from catalog_author import LiteralReview, catalog_completion, catalog_draft
from source_slots import bind_source_slots
from staged_profile import ClauseSelection, StagedDialogue


def inventory(text, *, gate=False):
    data = inputs()
    data["input"]["request"]["userText"] = text
    probe, approval = data["input"]["capabilityCatalog"]
    probe.update(capability="PROBE", description="Check an instrument", optionalParams=["criteria", "note"],
                 localizableParams=["criteria"])
    if gate:
        approval.update(capability="CONSENT", description="Request approval", loweringStrategy="approval-gate",
                        requiredParams=[], optionalParams=["message"])
    return data


class LiteralRecoveryTests(TestCase):
    def test_translation_is_an_option_only_on_declared_semantic_operands(self):
        from catalog_author import instructions

        for field in ("statusWord", "desired", "marker"):
            data = inventory("Probe meter-82 for fertig.")
            data["input"]["capabilityCatalog"][0].update(optionalParams=[field, "note"], localizableParams=[field])
            draft = catalog_draft(StagedDialogue(data))
            for focused in (False, True):
                rules = dict(line.split(" ::= ", 1) for line in draft.grammar(source_literals=focused).splitlines())
                arguments = next(value for key, value in rules.items() if key.startswith("field-") and '"resource="' in value)
                self.assertIn(f'"{field}=" value', arguments)
                self.assertIn('"note=" operand', arguments)
                self.assertIn('"resource=" operand', arguments)
                self.assertNotIn('"term("', rules["operand"])
                self.assertIn('"term("', rules["value"])
                self.assertIn('"quote("', rules["operand"])
                self.assertNotIn("term(source, state) only for", instructions(draft))
                self.assertIn(f"term(source, state) only for {field}.", instructions(draft, explain_translation=True))
            plan = draft.read(f'PROBE(resource="meter-82", {field}=term("fertig", "ready"))')
            op, = plan["normalizedIntent"]["workflows"][0]["body"]
            self.assertEqual({"resource": "meter-82", field: "ready"}, op["params"])

    def test_failed_translation_does_not_supply_vocabulary_to_a_later_sketch(self):
        draft = catalog_draft(StagedDialogue(inventory("Probe meter-82 for fertig. Probe meter-61 for fertig.")))
        for rejected in ('PROBE(resource=term("meter-82", "sensor"))',
                         'PROBE(resource="meter-82", note=term("fertig", "incorrect"))',
                         'PROBE(resource="meter-82", criteria=term("fertig", "incorrect"))\n'
                         'PROBE(resource="meter-61", criteria=term("fertig", "ready"))'):
            with self.subTest(rejected=rejected):
                with self.assertRaises(ValueError):
                    draft.read(rejected)
                self.assertEqual({}, draft.terms)
                with self.assertRaises(ValueError):
                    draft.read('PROBE(resource="meter-82", criteria=term("fertig"))')
        plan = draft.read('PROBE(resource="meter-82", criteria=term("fertig", "ready"))')
        op, = plan["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "meter-82", "criteria": "ready"}, op["params"])
        rule = next(line for line in draft.grammar().splitlines() if line.startswith("value ::="))
        self.assertEqual(1, rule.count('"term("'))

    def test_installed_action_and_public_configuration_never_inherit_portable_translations(self):
        data = inventory("Probe meter-82 for fertig.")
        data["input"]["moduleBindings"] = [{
            "uses": "field.measure", "capabilities": ["PROBE"], "inputs": {"criteria": "text", "resource": "text"},
            "requiredInputs": [], "outputs": {}, "requiredOutputs": [], "literalKinds": {"text": ["text"]},
            "requiredSystemConfig": {"field": []}, "additionalParams": False, "sensitiveInputs": [],
            "publicSystemInputs": {"field": {"criteria": "text"}},
            "continuity": {"requires": [], "provides": []}}]
        draft = catalog_draft(StagedDialogue(data))
        rules = draft.grammar(source_literals=True)
        self.assertIn('"criteria=" value', rules)
        self.assertIn('"criteria=" operand', rules)
        for field in ('criteria="fertig"', 'system=using(criteria="fertig")'):
            valid = f'action("field.measure", resource="meter-82", {field})'
            self.assertIn("normalizedIntent", draft.read(valid))
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "semantic operand"):
                draft.read(valid.replace('"fertig"', 'term("fertig", "ready")'))
            self.assertEqual({}, draft.terms)

    def test_source_spelling_must_stay_with_its_object_across_permutations(self):
        from itertools import permutations
        from workflow_source_review import review_expected_states
        from source_operands import review_source_operands

        labels = ("Anlage-23", "Anlage-74", "Anlage-12")
        unique = (("bereit", "ready"), ("offen", "open"), ("belegt", "occupied"))
        repeated = (("připraven", "ready"), ("připraven", "ready"), ("geschlossen", "closed"))
        for pairs, field in ((unique, "criteria"), (repeated, "criteria"), (repeated, "desired")):
            text = " ".join(f"Prüfe {name} auf {pair[0]}." for name, pair in zip(labels, pairs, strict=True))
            for order in sorted(set(permutations(pairs))):
                data = inventory(text)
                data["input"]["capabilityCatalog"][0].update(optionalParams=[field], localizableParams=[field])
                if field == "desired":
                    data["input"]["request"]["context"] = {"unrelated": "ready"}
                draft = catalog_draft(StagedDialogue(data))
                clauses = ClauseSelection(draft.dialogue).clauses
                plan = draft.read("\n".join(f'PROBE(resource="{name}", {field}=term("{source}", "{state}"))'
                                            for name, (source, state) in zip(labels, order, strict=True)))
                ask = Mock(return_value={"meaning": "expected condition"})
                with self.subTest(order=order, field=field):
                    if order != pairs:
                        with self.assertRaisesRegex(ValueError, "different source occurrence"):
                            review_source_operands(draft.dialogue, plan["normalizedIntent"], clauses, ask)
                        ask.assert_not_called()
                    else:
                        review_source_operands(draft.dialogue, plan["normalizedIntent"], clauses, ask)
                        review_expected_states(draft, clauses, plan, ask)
                        nodes = plan["normalizedIntent"]["workflows"][0]["body"]
                        self.assertEqual([n["params"][field] for n in nodes], [state for _, state in pairs])

    def test_an_invented_translation_is_absent_from_review_and_the_proposal(self):
        data = inventory("Probe meter-82.")
        sketch = 'PROBE(resource="meter-82", criteria=term("presumed", "ready"))'
        model = Model([sketch, '{"s1.criteria":"unspecified"}', '{"c1":"satisfied"}'], selected=("PROBE",))
        with patch.dict(sys.modules, {"llama_cpp": SimpleNamespace(LlamaGrammar=grammar_stub())}):
            proposal, _, _ = catalog_completion(model, data, 500)
        self.assertIn("normalizedIntent", proposal, proposal)
        operation, = proposal["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "meter-82"}, operation["params"])
        self.assertEqual(4, len(model.calls))
        for request in model.calls[2:]:
            self.assertNotIn("presumed", request["messages"][-1]["content"])
            self.assertNotIn('"ready"', request["messages"][-1]["content"])

    def test_an_unknown_optional_term_can_be_rebound_only_to_supplied_data(self):
        draft = catalog_draft(StagedDialogue(inventory('Probe meter-82 for "stable".')))
        sketch = 'PROBE(resource="meter-82", criteria=term("steady", "ready"))'
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            draft.read(sketch)
        rows = {}
        draft.read(sketch, optional_literals=rows)
        self.assertEqual({}, draft.terms)
        review = LiteralReview(rows, draft.dialogue.arguments)
        for unsupported in ("specified", "requested but unavailable", "literal 2"):
            with self.subTest(unsupported=unsupported), self.assertRaises(ValueError):
                review.decide({"s1.criteria": unsupported})
        choice = review.decide({"s1.criteria": "literal 1"})
        result = draft.read(sketch, reviewed_literals=choice)
        step, = result["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "meter-82", "criteria": "stable"}, step["params"])
        self.assertEqual({}, draft.terms)
        with self.assertRaises(ValueError):
            draft.read(sketch, reviewed_literals={("s1", "criteria"): {"quote": "steady"}})

    def test_malformed_required_and_nonsemantic_values_cannot_enter_review(self):
        data = inventory("Probe meter-82.")
        draft = catalog_draft(StagedDialogue(data))
        for argument in ('criteria=term("absent", "bad:state")', 'criteria=term("ref:s1", "valid")',
                         'note=term("absent", "ready")', 'criteria=term("absent")'):
            with self.subTest(argument=argument), self.assertRaises(ValueError):
                draft.read(f'PROBE(resource="meter-82", {argument})', optional_literals={})
        data["input"]["capabilityCatalog"][0].update(requiredParams=["resource", "criteria"], optionalParams=[])
        draft = catalog_draft(StagedDialogue(data))
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            draft.read('PROBE(resource="meter-82", criteria=term("absent", "ready"))', optional_literals={})

    def test_scoped_approval_requires_either_local_wording_or_an_explicit_absence(self):
        def bind(source, answer, *checks):
            draft = catalog_draft(StagedDialogue(inventory(source + " Probe meter-82.", gate=True)))
            layout = {}
            draft.read('CONSENT()\nPROBE(resource="meter-82")', capture_layout=layout)
            model = Mock(side_effect=[{"s1": "c1", "s2": "c2"}, {"message": answer}, *checks,
                                      {"s2": {"resource": "meter-82"}}])
            result = bind_source_slots(draft, layout["plan"], ClauseSelection(draft.dialogue).clauses, model)
            message = model.call_args_list[1].args[1]["properties"]["message"]
            return result["normalizedIntent"]["workflows"][0]["body"][0]["params"], message, model

        source = 'Obtain approval with wording "Ready to inspect".'
        params, schema, _ = bind(source, "Ready to inspect")
        self.assertEqual({"message": "Ready to inspect"}, params)
        phrases = schema["oneOf"][1]["enum"]
        self.assertIn("Ready to inspect", phrases)
        self.assertNotIn("meter-82", phrases)
        params, _, model = bind("Obtain approval.", "Fictional prompt", {"requiresCustomMessage": False})
        self.assertEqual({}, params)
        self.assertNotIn("Fictional prompt", str(model.call_args_list[2]))
        for echo in ("Obtain approval", "Obtain approval."):
            params, _, _ = bind("Obtain approval.", echo, {"requiresCustomMessage": False})
            self.assertEqual({}, params)
        with self.assertRaisesRegex(ValueError, "supplied literal"):
            bind(source, "Fictional prompt", {"requiresCustomMessage": False})
        for answer, check in (("meter-82", False), ("ref:unknown", False), ([], False),
                              ("Fictional prompt", True), ("Fictional prompt", 0)):
            with self.subTest(value=answer, required=check), self.assertRaises(ValueError):
                bind("Obtain approval.", answer, {"requiresCustomMessage": check})

    def test_project_optional_scalars_only_when_an_input_or_producer_can_supply_their_type(self):
        from catalog_author import ControlSelection, instructions
        from test_catalog_author import inputs
        for text, context, outputs, required, expected in (
                ("Read grid-15 from station-A.", {}, {}, [], set()),
                ("Read grid-15 with a window of 7.", {}, {}, [], {"window"}),
                ("Read grid-15 with audit true.", {}, {}, [], {"audit"}),
                ("Read grid-15.", {"limits": {"window": 2, "audit": False}}, {}, [], {"window", "audit"}),
                ("Read grid-15.", {}, {"reading": "number"}, [], {"window"}),
                ("Read grid-15.", {}, {}, ["window"], {"window"})):
            data = inputs()
            data["input"]["request"].update(userText=text, context=context)
            data["input"]["moduleBindings"] = [{
                "uses": "weather.sense", "capabilities": ["SAMPLE"],
                "inputs": {"resource": "text", "window": "number", "audit": "boolean"},
                "requiredInputs": required, "outputs": outputs, "requiredOutputs": [],
                "literalKinds": {"number": ["number"], "boolean": ["boolean"], "text": ["text"]},
                "requiredSystemConfig": {"weather": []}, "additionalParams": False, "sensitiveInputs": [],
                "continuity": {"requires": [], "provides": []}}]
            draft = catalog_draft(StagedDialogue(data))
            with self.subTest(text=text, context=context, required=required):
                narrowed = ControlSelection.project(draft, {}, {"controls": []})
                for field in ("window", "audit"):
                    self.assertEqual(field in expected, field in narrowed.choices["weather.sense"].fields)
                    self.assertEqual(field in expected, field + "=" in narrowed.grammar())
                    self.assertEqual(field in expected, field in instructions(narrowed))
                    self.assertIn(field, draft.choices["weather.sense"].fields)
                records = ControlSelection.project(draft, {}, {"controls": [ControlSelection.iteration]})
                self.assertEqual(draft.choices["weather.sense"].fields, records.choices["weather.sense"].fields)

    def test_empty_installed_action_can_recover_explicit_names_without_inventing_a_configuration(self):
        from anchored_arguments import recover_unbound_action
        from test_catalog_author import inputs
        data = inputs()
        data["input"]["capabilityCatalog"][0].update(requiredParams=[])
        data["input"]["moduleBindings"] = [{
            "uses": "weather.sense", "capabilities": ["SAMPLE"],
            "inputs": {"station": "text", "edition": "text", "window": "number"},
            "requiredInputs": [], "outputs": {}, "requiredOutputs": [],
            "literalKinds": {"number": ["number"], "text": ["text"]},
            "requiredSystemConfig": {"weather": []}, "additionalParams": False, "sensitiveInputs": [],
            "publicSystemInputs": {"weather": {"station": "text"}},
            "continuity": {"requires": [], "provides": []}}]
        source = "Read frost/annual from https://example.test/workshop-24. This is the entire task."
        def recover(text, action, replies):
            data["input"]["request"]["userText"] = text
            draft = catalog_draft(StagedDialogue(data))
            layout = {}
            original = draft.read(action, capture_layout=layout)
            return recover_unbound_action(draft, layout["plan"], original, Mock(side_effect=replies))["normalizedIntent"]
        empty = 'action("weather.sense")'
        intent = recover(source, empty, [{"field": "edition"}, {"field": "station"}])
        node, = intent["workflows"][0]["body"]
        self.assertEqual({"system": intent["systems"][0]["name"], "station": "https://example.test/workshop-24",
                          "edition": "frost/annual"}, node["params"])
        self.assertNotIn("config", intent["systems"][0])
        for wrong in ("invented", "edition", "window"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                recover(source, empty, [{"field": "edition"}, {"field": wrong}])
        for text, action in ((source, 'action("weather.sense", station="https://example.test/workshop-24")'),
                             (source, 'action("weather.sense", system=using(station="https://example.test/workshop-24"))'),
                             ("Never read frost/annual.", empty)):
            preserved = recover(text, action, [])
            self.assertNotIn("edition", preserved["workflows"][0]["body"][0]["params"])
