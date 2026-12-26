# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Synthetic source decisions and mutations of the corresponding operation inputs."""
from itertools import permutations
import json
from unittest import TestCase

import test_catalog_author as catalog
from operation_graph import Call, Region
from source_identity import BindingReview, source_bindings


def complete(data, replies):
    names = [entry["capability"] for entry in data["input"]["capabilityCatalog"]]
    model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies], selected=names)
    return catalog.CatalogAuthorTests().complete(model, 4096, data)[0]


class SourceBindingReviewTests(TestCase):
    def test_only_the_disputed_occurrence_can_change_and_it_must_change(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample plate-47 instead of disk-01. Deliver to vault-93 with content alarm-04.")
        start = [catalog.SCOPE, {"actions": {"c1": "SAMPLE", "c2": "DELIVER"}, "sequence": "listed order"},
                 {"resource": "disk-01"}, {"destination": "vault-93", "content": "alarm-04"}]
        accepted = {"c1": "satisfied", "c2": "satisfied"}
        valid = 'SAMPLE(resource="plate-47")\nDELIVER(destination="vault-93", content="alarm-04")'
        unchanged = valid.replace("plate-47", "disk-01")
        dropped = valid.replace(', content="alarm-04"', "")
        optional = {"s2.content": "specified"}
        for verdict in ("wrong operand or result", "used excluded resource"):
            first = [*start, {**accepted, "c1": verdict}]
            for bad, evidence in ((unchanged, [optional]), (dropped, [])):
                with self.subTest(verdict=verdict, draft=bad):
                    attempts = [*first, bad, *evidence, "Use the given inputs", bad, *evidence]
                    refused = complete(data, [*attempts, bad, *evidence])
                    self.assertEqual("cannot-plan", refused["kind"])
                    corrected = complete(data, [*attempts, valid, optional, accepted])
                    work, send = corrected["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual({"resource": "plate-47"}, work["params"])
                    self.assertEqual({"destination": "vault-93", "content": "alarm-04"}, send["params"])

    def test_an_incomplete_review_cannot_freeze_an_unverified_guess(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = "Sample plate-47 instead of disk-01. Deliver to vault-93."
        replies = [catalog.SCOPE, {"actions": {"c1": "SAMPLE", "c2": "DELIVER"}, "sequence": "listed order"},
                   {"resource": "disk-01"}, {"destination": "vault-93", "content": None}, {"c2": "satisfied"},
                   'SAMPLE(resource="plate-47")\nDELIVER(destination="vault-93")',
                   {"c1": "satisfied", "c2": "satisfied"}]
        work, send = complete(data, replies)["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual({"resource": "plate-47"}, work["params"])
        self.assertEqual({"destination": "vault-93"}, send["params"])

    def test_first_complete_repair_cannot_exchange_objects_with_a_handler(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample plate-47. Inspect lamp-01. On failure deliver to vault-93 and propagate the failure.")
        entries = data["input"]["capabilityCatalog"]
        entries.append(dict(entries[0], capability="INSPECT", description="Inspect"))
        start = [dict(catalog.SCOPE, **{"failure-only work": "c3"}), {"handler": "deliver to vault-93"},
                 {"action": "DELIVER"},
                 {"ordinary": [{"operation": "SAMPLE", "clause": "c1"}, {"operation": "INSPECT", "clause": "c2"}],
                  "onFailure": [{"operation": "DELIVER", "clause": "c3"}]},
                 {"resource": "plate-47"}, {"resource": "not-in-source"}]
        operands = ("plate-47", "lamp-01", "vault-93")
        for values in permutations(operands):
            sketch = ('try:\n    SAMPLE(resource="%s")\n    INSPECT(resource="%s")\n'
                      'except Failure:\n    DELIVER(destination="%s")\n    raise') % values
            with self.subTest(values=values):
                if values != operands:
                    refused = complete(data, [*start, sketch, "Use separate source clauses", sketch, sketch])
                    self.assertEqual("cannot-plan", refused["kind"])
                    self.assertIn("direct source operand", refused["reason"])
                else:
                    accepted = complete(data, [*start, sketch, dict.fromkeys(("c1", "c2", "c3"), "satisfied")])
                    region, = accepted["normalizedIntent"]["workflows"][0]["body"]
                    self.assertEqual({"destination": values[-1]}, region["onFailure"][0]["params"])

    def test_confirmed_handler_object_survives_partial_binding_and_a_disputed_payload(self):
        data = catalog.inputs()
        data["input"]["request"]["userText"] = (
            "Sample plate-47. On failure deliver to vault-93 with content alarm-04 instead of alarm-07.")
        dialogue = catalog.StagedDialogue(data)
        draft = catalog.catalog_draft(dialogue)
        selection = catalog.RequestedOperations(dialogue)
        selected = selection.read({"operations": ["SAMPLE", "DELIVER"]})
        selection.failure_call = Call("DELIVER", "deliver to vault-93")
        call = Call("SAMPLE", "Sample plate-47.", clause_id="c1")
        handler = Call("DELIVER", "On failure deliver to vault-93 with content alarm-04 instead of alarm-07.",
                       clause_id="c2")
        selection.pin_program((Region((call,), (handler,), "propagate"),), selected)

        def check(destination, content):
            sketch = ('try:\n    SAMPLE("plate-47")\nexcept Failure:\n'
                      f'    DELIVER(destination="{destination}", content="{content}")\n    raise')
            selection.check(draft.read(sketch)["normalizedIntent"], selected, draft=draft,
                            ask=lambda *_: {"role": "object"})

        with self.assertRaisesRegex(ValueError, "DELIVER.destination"):
            check("plate-47", "alarm-07")
        check("vault-93", "alarm-07")
        selection.input_review.dispute({"c2": {"verdict": "wrong operand or result"}})
        with self.assertRaisesRegex(ValueError, "DELIVER.destination"):
            check("alarm-07", "alarm-04")
        check("vault-93", "alarm-04")

    def test_rejected_origins_are_stable_across_aliases_id_changes_and_later_repairs(self):
        data = catalog.inputs()
        data["input"]["capabilityCatalog"][1].update(
            optionalParams=["content", "recipient"], authoringAliases={"destination": ["recipient"]})
        dialogue = catalog.StagedDialogue(data)
        review = BindingReview()
        source = Call("SAMPLE", "Sample specimen-11 from batch-09.", clause_id="c1")
        sink = Call("DELIVER", "Send the message to address-41 with content status-8.", clause_id="c2")

        def assign(value, *, producer="step-5", alias="destination", specimen="specimen-11"):
            return source_bindings(dialogue, [
                (source, {"id": producer, "params": {"resource": specimen}}),
                (sink, {"id": "copy", "params": {alias: "address-41", "content": value}})])

        review.check(assign("ref:step_5.content"))
        review.dispute({"c2": {"verdict": "wrong operand or result"}})
        with self.assertRaisesRegex(ValueError, "disputed"):
            review.check(assign("ref:other_2.content", producer="other-2", alias="recipient"))
        with self.assertRaisesRegex(ValueError, "own source"):
            review.check(assign("batch-09"))
        review.check(assign("ref:step_5.actual"))
        # A later clause verdict cannot revoke the first occurrence's verified value.
        review.dispute({"c1": {"verdict": "wrong operand or result"}, "c2": {"verdict": "wrong operand or result"}})
        with self.assertRaisesRegex(ValueError, "source-bound"):
            review.check(assign("status-8", specimen="batch-09"))
        with self.assertRaisesRegex(ValueError, "disputed"):
            review.check(assign("ref:step_5.content"))
        review.check(assign("status-8", alias="recipient"))

    def test_portable_and_installed_signatures_retain_each_typed_field(self):
        data = catalog.inputs()
        data["input"]["capabilityCatalog"][0].update(
            requiredParams=["left", "right"], optionalParams=["level", "active", "note"])
        fields = {"left": "text", "right": "text", "level": "number", "active": "boolean", "note": "text"}
        data["input"]["moduleBindings"] = [{
            "uses": "meter.splice", "capabilities": ["SAMPLE"], "inputs": fields,
            "requiredInputs": ["left", "right"], "outputs": {"state": "text"}, "requiredOutputs": [],
            "literalKinds": {kind: [kind] for kind in set(fields.values())},
            "requiredSystemConfig": {"meter": []}, "publicSystemInputs": {}, "sensitiveInputs": [],
            "additionalParams": False, "continuity": {"requires": [], "provides": []}}]
        dialogue = catalog.StagedDialogue(data)
        for label in ("SAMPLE", "meter.splice"):
            source = Call(label, "Splice left-1 with right-1 at level 1 active true note keep safe.", clause_id="c1")
            original = {"left": "left-1", "right": "right-1", "note": "keep safe", "active": True, "level": 1}

            def bindings(values, node_id="op1"):
                params = dict(values, system="generated_" + node_id) if label == "meter.splice" else values
                return source_bindings(dialogue, [(source, {"id": node_id, "params": params})])

            review = BindingReview()
            review.check(bindings(original))
            review.check(bindings(original, "reallocated"))
            for key in original:
                changed = dict(original)
                del changed[key]
                with self.subTest(label=label, key=key), self.assertRaisesRegex(ValueError, "source-bound"):
                    review.check(bindings(changed))
            for key, value in (("level", True), ("active", 1), ("note", "keep"), ("right", "left-1")):
                with self.subTest(label=label, key=key), self.assertRaisesRegex(ValueError, "source-bound"):
                    review.check(bindings({**original, key: value}))

    def test_prebound_records_and_aliases_preserve_nested_boolean_and_number_types(self):
        from operation_graph import check_program

        data = catalog.inputs()
        data["input"]["request"]["context"] = {"sensor": {"active": True, "limit": 1}}
        data["input"]["capabilityCatalog"][0].update(optionalParams=["alias"],
                                                      authoringAliases={"resource": ["alias"]})
        dialogue = catalog.StagedDialogue(data)
        call = Call("SAMPLE", arguments={"resource": {"context": "/sensor"}})
        source = Call("SAMPLE", "Sample the configured sensor.", clause_id="c1")
        original = {"limit": 1, "active": True}
        for candidate in (original, {"limit": True, "active": True}, {"limit": 1, "active": 1}):
            node = dict(kind="operation", capability="SAMPLE", id="read", params={"resource": candidate})
            if candidate is original:
                check_program([call], [{"body": [node]}], None, dialogue)
                node["params"]["alias"] = data["input"]["request"]["context"]["sensor"]
                source_bindings(dialogue, [(source, node)])
                continue
            with self.assertRaisesRegex(ValueError, "record"):
                check_program([call], [{"body": [node]}], None, dialogue)
            node["params"]["alias"] = original
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                source_bindings(dialogue, [(source, node)])
