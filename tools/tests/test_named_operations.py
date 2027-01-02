# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""An installed action name and output reference are source facts, independent of placement."""
import copy
from pathlib import Path
from random import Random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "examples/goal-authoring"))
from authoring_host import infrastructure
from authoring_host.contracts import HostError
from local_gguf import operation_forms
from operations_profile import OperationDialogue, SourceOperationDialogue, bound_choices
from staged_profile import StagedDialogue
from source_signatures import installed_instruction


class NamedOperationTests(unittest.TestCase):
    def setUp(self):
        def action(name, capability, inputs):
            return dict(uses="beacon." + name, capabilities=[capability], requiredSystemConfig={"sensor": []},
                        inputs=inputs, requiredInputs=list(inputs), sensitiveInputs=[], additionalParams=False,
                        continuity={"requires": [], "provides": []}, outputs={"initial": "boolean", "final": "boolean"},
                        requiredOutputs=["initial", "final"], sensitiveOutputs=[],
                        literalKinds={"text": ["text"], "boolean": ["boolean"], "any": ["boolean", "text"]})
        self.actions = [action("measure", "SAMPLE", {}), action("other", "SAMPLE", {}),
                        action("store", "RECORD", {"topic": "text", "signal": "any", "active": "boolean"})]
        self.contracts = dict(moduleBindings=self.actions, capabilityCatalog=[
            dict(capability=name, description=name, requiredParams=[], optionalParams=[], bindingOnlyParams=[])
            for name in ("SAMPLE", "RECORD")])
        self.rules = [
            dict(check=dict(kind="operation-at", implementation="beacon", action="measure", capability="SAMPLE",
                            inputs={}, position=n)) for n in (1, 2)]
        self.rules.append(dict(check=dict(kind="operation-at", implementation="beacon", action="store",
                                          capability="RECORD", inputs={"topic": "Město", "active": False}, position=3,
                                          valueFrom={"signal": {"step": 1, "output": "final"}})))
        self.rules.append(dict(check=dict(kind="forbid-capability", capability="CLEANUP")))

    def test_exact_owner_and_nonadjacent_output_survive_a_provider_choice(self):
        operations = infrastructure.named_sequence(self.rules)
        infrastructure.validate_named_sequence(operations, self.contracts)
        self.assertEqual(len(operations), 3)
        self.assertEqual(set(operations[0]), {"uses", "capability", "parameters", "valueFrom"})
        payload = dict(input=dict(self.contracts, sourceSequence=operations,
                                  request=dict(mode="DRAFT", userText="Use the captured selection.", context={}),
                                  userAnswers=[], compilerFeedback=None, previousResponse=None),
                       output_schema={"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]})
        dialogue = SourceOperationDialogue(payload)
        choices = {f"step{n}": dict(uses=item["uses"], systemType="sensor") for n, item in enumerate(operations, 1)}
        first, second, sink = dialogue.reply(choices)["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(set(sink["requires"]), {first["id"], second["id"]})
        self.assertEqual(sink["params"]["signal"], "ref:step_1.final")
        self.assertIs(sink["params"]["active"], False)
        self.assertEqual(sink["params"]["topic"], "Město")
        choices["step1"]["uses"] = "beacon.other"
        with self.assertRaises(ValueError):
            dialogue.reply(choices)

    def test_invalid_owners_roles_and_edges_stop_before_dispatch(self):
        for mutation in (
                lambda a, r: a.append(a[0]),
                lambda a, r: a.append(dict(a[0], uses="Beacon.rival")),
                lambda a, r: a[0].update(sensitiveOutputs=["final"]),
                lambda a, r: a[0].update(requiredOutputs=["initial"]),
                lambda a, r: a[0].update(outputs={"final": "any"}),
                lambda a, r: a[2].update(sensitiveInputs=["signal"]),
                lambda a, r: a[2].update(requiredSystemConfig={"sensor": ["url"]}),
                lambda a, r: a[2].update(requiredInputs=["topic", "signal", "active", "other"]),
                lambda a, r: r[1]["check"].update(position=1),
                lambda a, r: r[1]["check"].update(action=None),
                lambda a, r: r[1]["check"].update(action="Measure"),
                lambda a, r: r[1]["check"].update(implementation="Beacon"),
                lambda a, r: r[2]["check"]["inputs"].update(workloadEnvironment="Lab"),
                lambda a, r: r[2]["check"]["inputs"].update(signal=True),
                lambda a, r: r[2]["check"]["valueFrom"]["signal"].update(step=3)):
            with self.subTest(line=mutation.__code__.co_firstlineno):
                actions, rules = copy.deepcopy((self.actions, self.rules))
                mutation(actions, rules)
                with self.assertRaises(HostError):
                    infrastructure.validate_named_sequence(infrastructure.named_sequence(rules),
                                                           dict(self.contracts, moduleBindings=actions))

    def test_a_named_action_cannot_stand_in_for_an_approval(self):
        self.contracts["capabilityCatalog"][0]["loweringStrategy"] = "approval-gate"
        with self.assertRaises(HostError):
            infrastructure.validate_named_sequence(infrastructure.named_sequence(self.rules), self.contracts)


class ModuleOperationTests(unittest.TestCase):
    @staticmethod
    def binding(module, action, local, field, output):
        name = module + ":" + local
        entry = dict(capability=name, description="Resolve a measurement", requiredParams=[field],
                     optionalParams=[], bindingOnlyParams=[], loweringStrategy="module-action")
        return dict(uses=module + "." + action, capabilities=[name], operations=[entry],
                    inputs={field: "boolean"}, outputs={output: "boolean"}, requiredOutputs=[output],
                    requiredInputs=[field], requiredSystemConfig={"meter": []}, sensitiveInputs=[],
                    additionalParams=False, continuity={"requires": [], "provides": []},
                    literalKinds={"boolean": ["boolean"]})

    @staticmethod
    def payload(bindings, steps):
        inventory = dict(moduleBindings=bindings, capabilityCatalog=[])
        infrastructure.validate_named_sequence(steps, inventory)
        inventory["capabilityCatalog"] = infrastructure.installed_catalog([], bindings)
        return dict(input=dict(inventory, sourceSequence=steps,
                               request=dict(mode="DRAFT", userText="Use the captured selection.", context={}),
                               userAnswers=[], compilerFeedback=None, previousResponse=None),
                    output_schema={"oneOf": [{"properties": {"kind": {"const": "clarify"}}}]})

    def _resource_action(self):
        row = self.binding("rail", "run", "PROJECT", "origin", "ok")
        fields = {"origin": "map", "entry": "text", "zone": "text", "alternate": "text"}
        row.update(inputs=fields, requiredInputs=list(fields))
        row["operations"][0]["requiredParams"] = list(fields)
        row["resourceEffects"] = [
            dict(operation="READ", resource="measurement", resourceBinding=dict(parameter="origin")),
            dict(operation="CREATE", resource="measurement", resourceBinding=dict(parameter="entry", scopeParameter="zone"))]
        row["literalKinds"] = {"text": ["text"], "map": ["map"]}
        return row

    def _allocation(self):
        create = self.binding("shelf", "assign", "ISSUE", "request", "assigned")
        consume = self.binding("relay", "sample", "INSPECT", "subject", "checked")
        create.update(outputs={"assigned": "map", "sibling": "map"}, requiredOutputs=["assigned", "sibling"])
        for action, operation, role in [(create, "CREATE", dict(parameter="request", output="assigned")),
                                        (consume, "READ", dict(parameter="subject"))]:
            action.update(inputs={role["parameter"]: "map"}, literalKinds={"map": ["map"]},
                          resourceEffects=[dict(operation=operation, resource="specimen", resourceBinding=role)])
        request = dict(scope="south", type="specimen")
        steps = [dict(uses=create["uses"], capability=create["capabilities"][0],
                      parameters=dict(request=request), valueFrom={}),
                 dict(uses=consume["uses"], capability=consume["capabilities"][0],
                      parameters={}, valueFrom=dict(subject=dict(step=1, output="assigned")))]
        return [create, consume], steps

    def test_allocation_field_survives_authoring_and_is_pinned_on_replay(self):
        from authoring_host.session import _selected_bindings_match
        actions, steps = self._allocation()
        dialogue = SourceOperationDialogue(self.payload(actions, steps))
        guide = next(choice.guide for choice in dialogue.catalog.values()
                     if choice.selector["uses"] == actions[0]["uses"])
        self.assertIn("request {scope, type} returns assigned {scope, type, key}", guide)
        reply = dialogue.reply({f"step{i}": dict(uses=action["uses"], systemType="meter")
                                for i, action in enumerate(actions, 1)})
        first, second = reply["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(first["params"]["request"], steps[0]["parameters"]["request"])
        self.assertEqual(second["params"]["subject"], "ref:step_1.assigned")
        changed = copy.deepcopy(actions)
        changed[0]["resourceEffects"][0]["resourceBinding"]["output"] = "sibling"
        infrastructure.installed_catalog([], changed)
        self.assertFalse(_selected_bindings_match({"selectedBinding": actions[0]["uses"]}, actions, changed))

    def test_allocation_needs_one_exact_public_guaranteed_output(self):
        (create, _), _ = self._allocation()
        effect, = create["resourceEffects"]
        for bad in (dict(create, requiredOutputs=[]), dict(create, outputs={"assigned": "text"}),
                    dict(create, sensitiveOutputs=["assigned"]), dict(create, requiredOutputs="assigned"),
                    dict(create, resourceEffects=[dict(effect, operation="UPSERT")]),
                    dict(create, resourceEffects=[dict(effect, resourceBinding=dict(effect["resourceBinding"],
                                                                                   scopeParameter="zone"))])):
            with self.subTest(bad=bad), self.assertRaises(HostError):
                infrastructure.installed_catalog([], [bad])
        for output in (None, "nested.name", "noField", "x-y", "a" * 129, []):
            bad = copy.deepcopy(create)
            bad["resourceEffects"][0]["resourceBinding"]["output"] = output
            with self.subTest(output=output), self.assertRaises(HostError):
                infrastructure.installed_catalog([], [bad])
        duplicate = copy.deepcopy(create)
        duplicate["inputs"]["another"] = "map"
        duplicate["requiredInputs"].append("another")
        duplicate["operations"][0]["requiredParams"].append("another")
        duplicate["resourceEffects"].append(dict(effect, resourceBinding=dict(parameter="another", output="assigned")))
        with self.assertRaises(HostError):
            infrastructure.installed_catalog([], [duplicate])

    def test_allocation_accepts_only_literal_requests_and_type_preserving_consumers(self):
        actions, steps = self._allocation()
        request = steps[0]["parameters"]["request"]
        for value in (dict(request, key="guessed"), dict(request, type="other"), dict(request, scope=" "),
                      dict(request, scope="ref:later"), dict(request, scope=0), {"scope": "south"}):
            with self.subTest(value=value), self.assertRaises(HostError):
                self.payload(actions, [dict(steps[0], parameters=dict(request=value)), steps[1]])
        repeated = dict(steps[0], parameters={}, valueFrom=dict(request=dict(step=1, output="assigned")))
        with self.assertRaises(HostError):
            self.payload(actions, [steps[0], repeated])
        actions[1]["resourceEffects"][0]["resource"] = "different"
        with self.assertRaises(HostError):
            self.payload(actions, steps)

    def _preserving_action(self):
        action = self.binding("image", "revise", "CHANGE", "pointer", "carried")
        action.update(inputs={"pointer": "map"}, outputs={"carried": "map", "sibling": "map"},
                      requiredOutputs=["carried", "sibling"], literalKinds={"map": ["map"]},
                      resourceEffects=[dict(operation="UPDATE", resource="specimen",
                                            resourceBinding=dict(parameter="pointer", preservesAs="carried"))])
        return action

    def test_preserved_identity_is_declared_on_the_exact_output_and_pinned_on_replay(self):
        from authoring_host.session import _selected_bindings_match
        actions, steps = self._allocation()
        bridge = self._preserving_action()
        actions.insert(1, bridge)
        steps.insert(1, dict(uses=bridge["uses"], capability=bridge["capabilities"][0],
                             parameters={}, valueFrom=dict(pointer=dict(step=1, output="assigned"))))
        steps[-1]["valueFrom"]["subject"] = dict(step=2, output="carried")
        payload = self.payload(actions, steps)
        dialogue = SourceOperationDialogue(payload)
        guide = next(choice.guide for choice in dialogue.catalog.values()
                     if choice.selector["uses"] == bridge["uses"])
        self.assertIn("pointer {scope, type, key} preserves identity in carried", guide)
        selection = {f"step{i}": dict(uses=action["uses"], systemType="meter")
                     for i, action in enumerate(actions, 1)}
        reply = dialogue.reply(selection)
        _, middle, final = reply["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(middle["params"]["pointer"], "ref:step_1.assigned")
        self.assertEqual(final["params"]["subject"], "ref:step_2.carried")
        changed = copy.deepcopy(actions)
        changed[1]["resourceEffects"][0]["resourceBinding"]["preservesAs"] = "sibling"
        infrastructure.installed_catalog([], changed)
        self.assertFalse(_selected_bindings_match({"selectedBinding": bridge["uses"]}, actions, changed))
        # A preservation input cannot be replaced with just an allocation request.
        malformed = copy.deepcopy(payload)
        middle_input = malformed["input"]["sourceSequence"][1]
        middle_input.update(parameters={"pointer": dict(type="specimen", scope="south")}, valueFrom={})
        self.assertEqual(SourceOperationDialogue(malformed).reply(selection)["kind"], "cannot-plan")
        actions[-1]["resourceEffects"][0]["resource"] = "another"
        with self.assertRaises(HostError):
            self.payload(actions, steps)
        with self.assertRaises(ValueError):
            SourceOperationDialogue(payload).reply(selection)

    def test_preservation_is_restricted_to_a_whole_public_address_and_one_output_owner(self):
        action = self._preserving_action()
        effect, = action["resourceEffects"]
        role = effect["resourceBinding"]
        combined = [dict(effect, operation=op) for op in ("READ", "UPDATE", "UPSERT")]
        infrastructure.installed_catalog([], [dict(action, resourceEffects=combined)])
        for bad in (dict(action, requiredOutputs=[]), dict(action, outputs={"carried": "text"}),
                    dict(action, sensitiveOutputs=["carried"]), dict(action, inputs={"pointer": "text"})):
            with self.subTest(bad=bad), self.assertRaises(HostError):
                infrastructure.installed_catalog([], [bad])
        for bad in (dict(effect, operation="CREATE"), dict(effect, operation="DELETE"),
                    dict(effect, operation="UPSERT", external=False),
                    dict(effect, resourceBinding=dict(role, scopeParameter="zone")),
                    dict(effect, resourceBinding=dict(role, output="carried")),
                    dict(effect, resourceBinding=dict(role, preservesAs=None)),
                    dict(effect, resourceBinding=dict(role, preservesAs="nested.field"))):
            with self.subTest(bad=bad), self.assertRaises(HostError):
                infrastructure.installed_catalog([], [dict(action, resourceEffects=[bad])])
        action["inputs"]["another"] = "map"
        action["requiredInputs"].append("another")
        action["operations"][0]["requiredParams"].append("another")
        action["resourceEffects"].append(dict(effect, resourceBinding=dict(role, parameter="another")))
        with self.assertRaises(HostError):
            infrastructure.installed_catalog([], [action])

    def test_resource_roles_follow_the_selected_signature_and_are_visible_to_the_author(self):
        from authoring_host.session import _selected_bindings_match
        row = self._resource_action()
        old = copy.deepcopy(row)
        del old["resourceEffects"]
        catalog = {item["capability"]: item for item in infrastructure.installed_catalog([], [row])}
        choice, = bound_choices(catalog, [row])
        self.assertIn("READ measurement via origin", choice.guide)
        self.assertIn("CREATE measurement via entry in zone", choice.guide)
        scope = {"selectedBinding": row["uses"]}
        self.assertTrue(_selected_bindings_match(scope, [row], [row]))
        self.assertFalse(_selected_bindings_match(scope, [old], [row]))
        changed = copy.deepcopy(row)
        changed["resourceEffects"][1]["resourceBinding"]["scopeParameter"] = "alternate"
        self.assertFalse(_selected_bindings_match(scope, [row], [changed]))
        for parameter in ("origin", "entry", "hidden"):
            changed["resourceEffects"][1]["resourceBinding"]["scopeParameter"] = parameter
            with self.assertRaises(HostError):
                infrastructure.installed_catalog([], [changed])

    def test_a_scope_needs_one_exact_current_and_captured_definition_per_selected_action(self):
        from authoring_host.session import _selected_bindings_match
        row = self._resource_action()
        scope = {"operations": [{"selectedBinding": row["uses"]}] * 2}
        changed = copy.deepcopy(row)
        changed["resourceEffects"][1]["operation"] = "READ"
        removed = copy.deepcopy(row)
        del removed["resourceEffects"]
        other = self.binding("rill", "run", "PROJECT", "opaque", "ok")
        self.assertTrue(_selected_bindings_match(scope, [row], [other, row]))
        for candidate in ([changed], [removed], [row, changed], [changed, row], [row, row], []):
            self.assertFalse(_selected_bindings_match(scope, [row], candidate))
            self.assertFalse(_selected_bindings_match(scope, candidate, [row]))
        portable = dict(uses="sample.read", capabilities=["VERIFY"], inputs={"topic": "text"})
        self.assertTrue(_selected_bindings_match({"selectedBinding": portable["uses"]}, [portable],
                                                 [dict(portable, outputs={"index": "number"})]))

    def test_resource_roles_are_checked_as_a_whole_before_authoring(self):
        row = self._resource_action()
        read, create = row["resourceEffects"]
        extra = dict(create, operation="READ")
        scope_is_key = dict(extra, resourceBinding=dict(parameter="zone", scopeParameter="alternate"))
        switched = dict(extra, resourceBinding=dict(parameter="entry", scopeParameter="alternate"))
        infrastructure.installed_catalog([], [dict(row, resourceEffects=[read, create, extra])])
        for bad in (read, dict(extra, resource="other"), switched, scope_is_key,
                    dict(extra, resource=" "), dict(extra, operation="UNKNOWN"), dict(extra, external=0)):
            for position in (0, 2):
                effects = [read, create]
                effects.insert(position, bad)
                with self.subTest(bad=bad, position=position), self.assertRaises(HostError):
                    infrastructure.installed_catalog([], [dict(row, resourceEffects=effects)])
        with self.assertRaises(HostError):
            infrastructure.installed_catalog([], [dict(row, publicSystemInputs={"meter": {"zone": "text"}})])
        with self.assertRaises(HostError):
            infrastructure.installed_catalog([], [row, dict(row, capabilities=["VERIFY"], operations=[])])

    def test_module_address_literals_and_metadata_like_fields_reach_the_exact_input(self):
        row = self._resource_action()
        fields = {"uses": "map", "capability": "text", "target": "text"}
        row.update(inputs=fields, requiredInputs=list(fields))
        row["operations"][0]["requiredParams"] = list(fields)
        row["resourceEffects"][0]["resourceBinding"] = dict(parameter="uses")
        row["resourceEffects"][1]["resourceBinding"] = dict(parameter="capability", scopeParameter="target")
        address = dict(scope="south", type="measurement", key="item")
        params = dict(uses=address, capability="external", target="north")
        step = dict(uses=row["uses"], capability=row["capabilities"][0], parameters=params, valueFrom={})
        payload = self.payload([row], [step])
        result = SourceOperationDialogue(payload).reply({"step1": dict(uses=row["uses"], systemType="meter")})
        call, = result["normalizedIntent"]["workflows"][0]["steps"]
        self.assertEqual(call["uses"], row["uses"])
        self.assertEqual(call["capability"], step["capability"])
        self.assertEqual(call["params"], dict(params, system="binding-1"))
        for changes in (dict(uses=dict(address, type="other")), dict(uses=dict(address, key=1)),
                        dict(uses=dict(address, sibling="unbound")), dict(uses={"key": "item"}),
                        dict(capability=" "), dict(target="t" * 1001)):
            with self.subTest(changes=changes), self.assertRaises(HostError):
                self.payload([row], [dict(step, parameters={**params, **changes})])

    def test_independent_modules_can_share_a_local_meaning_and_keep_the_exact_owner(self):
        random = Random(9348)
        for _ in range(8):
            token = str(random.getrandbits(30))
            key, field, output = "K" + token, "i" + token, "o" + token
            owners = [self.binding(prefix + token, "next" + token, key, field, output) for prefix in ("x-", "y")]
            steps = [dict(uses=row["uses"], capability=row["capabilities"][0], parameters={field: False}, valueFrom={})
                     for row in (owners[0], owners[0], owners[1])]
            steps[-1].update(parameters={}, valueFrom={field: dict(step=1, output=output)})
            for bindings in (owners, owners[::-1]):
                payload = self.payload(bindings, steps)
                self.assertFalse(OperationDialogue(payload).catalog)
                reply = SourceOperationDialogue(payload).reply({
                    "step" + str(i): dict(uses=row["uses"], systemType="meter") for i, row in enumerate(steps, 1)})
                calls = reply["normalizedIntent"]["workflows"][0]["steps"]
                self.assertEqual([(row["capability"], row["uses"]) for row in steps],
                                 [(call["capability"], call["uses"]) for call in calls])
                self.assertEqual("ref:step_1." + output, calls[-1]["params"][field])
                self.assertEqual({calls[0]["id"], calls[1]["id"]}, set(calls[-1]["requires"]))
                self.assertIs(calls[0]["params"][field], False)
            steps[0]["uses"] = owners[1]["uses"]
            with self.assertRaises(HostError):
                self.payload(owners, steps)

    def test_bound_meaning_cannot_escape_into_a_portable_or_reassigned_choice(self):
        action = self.binding("shore", "emit", "RELAY", "signal", "sent")
        operation, = action["operations"]
        name = operation["capability"]
        step = dict(uses=action["uses"], capability=name, parameters={"signal": True}, valueFrom={})
        payload = self.payload([action], [step])
        staged = StagedDialogue(payload)
        self.assertEqual(set(staged.choices), {"shore.emit"})
        self.assertIsNone(installed_instruction(staged, "emit signal=true"))
        self.assertEqual(installed_instruction(staged, "shore.emit signal=true")[0], "shore.emit")
        form = dict(required=["id", "capability"], properties=dict(uses={}, params={"additionalProperties": {}}))
        bound, = operation_forms(form, [operation], [action])["oneOf"]
        self.assertIn("uses", bound["required"])
        self.assertEqual(bound["properties"]["uses"], {"const": "shore.emit"})
        self.assertFalse(list(bound_choices({name: operation}, [dict(action, uses="other.emit")])))
        del step["uses"]
        with self.assertRaises(ValueError):
            SourceOperationDialogue(payload)

    def test_external_catalog_author_keeps_bound_meanings_through_source_review(self):
        from test_installed_signatures import complete, fixture
        payload = fixture("tide", "mark", "AB123")
        inputs = payload["input"]
        first, second = inputs["moduleBindings"][-2:]
        for index, row in enumerate((first, second)):
            name = "tide:FIELD_" + str(index)
            operation = dict(capability=name, description="Resolve a field", requiredParams=row["requiredInputs"],
                             optionalParams=sorted(row["inputs"].keys() - set(row["requiredInputs"])),
                             bindingOnlyParams=[], loweringStrategy="module-action")
            row.update(capabilities=[name], operations=[operation])
        inputs["capabilityCatalog"] = infrastructure.installed_catalog(inputs["capabilityCatalog"], inputs["moduleBindings"])
        reply, phases = complete(payload)
        self.assertIn("source review", phases)
        calls = reply["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([(row["capabilities"][0], row["uses"]) for row in (first, second, first)],
                         [(call["capability"], call["uses"]) for call in calls])
        self.assertEqual([7, 2], [calls[i]["params"]["count"] for i in (0, 2)])

    def test_missing_ambiguous_or_inconsistent_meanings_block_dispatch(self):
        action = self.binding("shore", "emit", "RELAY", "signal", "sent")
        for mutate in (lambda row: row.pop("operations"),
                       lambda row: row["operations"].append(row["operations"][0]),
                       lambda row: row["operations"][0].update(description=" "),
                       lambda row: row["operations"][0].update(loweringStrategy="approval-gate"),
                       lambda row: row["operations"][0].update(requiredParams=[]),
                       lambda row: row.update(uses="Shore.emit"),
                       lambda row: row.update(capabilities=["VERIFY"]),
                       lambda row: row.update(additionalParams=True),
                       lambda row: row.update(sensitiveInputs=["signal"])):
            with self.subTest(line=mutate.__code__.co_firstlineno), self.assertRaises(HostError):
                changed = copy.deepcopy(action)
                mutate(changed)
                infrastructure.installed_catalog([], [changed])
        with self.assertRaises(HostError):
            infrastructure.installed_catalog([], [action, dict(action, uses="shore.reserve")])
        with self.assertRaises(HostError):
            infrastructure.installed_catalog(action["operations"], [])

    def test_unknown_module_operation_is_not_an_approval_diagnostic(self):
        action = self.binding("shore", "emit", "RELAY", "signal", "sent")
        step = dict(uses=action["uses"], capability="shore:MISSING", parameters={"signal": True}, valueFrom={})
        with self.assertRaisesRegex(HostError, "not present in the installed catalog") as missing:
            self.payload([action], [step])
        self.assertNotIn("approval", str(missing.exception))
