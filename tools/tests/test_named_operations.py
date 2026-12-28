# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""An installed action name and output reference are source facts, independent of placement."""
import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "examples/goal-authoring"))
from authoring_host import infrastructure
from authoring_host.contracts import HostError
from operations_profile import SourceOperationDialogue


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
