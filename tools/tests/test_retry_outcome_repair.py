# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Resolve failure entry independently before discarding an otherwise complete source outline."""
import json
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import test_catalog_author as catalog
from catalog_author import catalog_completion
from catalog_diagnostics import Decision, observe_catalog


def source_case(*, omitted=False, suffix=""):
    data = catalog.inputs()
    data["input"]["request"]["userText"] = (
        "Manual workflow launch. Sample alpha-8 up to 3 attempts 7 seconds apart. "
        f"If every attempt fails then deliver to amber-6{suffix}.")
    choices = data["input"]["capabilityCatalog"]
    # Keep unrelated choices and a gate in the inventory. Neither the manual
    # trigger nor the handler authorizes an approval operation.
    choices.extend({**choices[0], "capability": f"ROUTE{i}", "description": f"Route a resource to queue {i}"}
                   for i in range(28))
    choices.append({**choices[0], "capability": "SIGN", "description": "Wait for operator approval",
                    "requiredParams": [], "optionalParams": ["message"], "loweringStrategy": "approval-gate"})
    scope = dict(catalog.SCOPE, **{"on-demand workflow start": "c1", "bounded retry": "c2",
                                  "failure-only work": "c3"})
    replies = [{"SIGN": "c1" if omitted else "none"}]
    if omitted:
        replies.append({"responsibility": "manual launch"})
    replies.extend([scope, {"launchMechanism": "Manual workflow launch"},
                    {"retry_c2": {"workClause": "c2", "work": "SAMPLE",
                                  "exhaustionClause": "c3", "onExhaustion": "DELIVER"}}])
    if omitted:
        replies.extend([{"handler": "deliver to amber-6"}, {"action": "DELIVER"}])
    return data, replies


def outcome_case(effect, clause, *, omitted):
    data, replies = source_case(omitted=omitted)
    replies.extend([{"handler1": {"effect": effect, "clause": clause}},
                    {"c1": "unrelated", "c2": "unrelated", "c3": "entry only"},
                    {"resource": "alpha-8"}, {"destination": "amber-6", "content": None},
                    dict.fromkeys(("c1", "c2", "c3"), "satisfied")])
    selected = ("SAMPLE",) if omitted else ("SAMPLE", "DELIVER")
    return data, catalog.Model(list(map(json.dumps, replies)), selected=selected)


def complete(data, model):
    turns = []
    grammar = SimpleNamespace(LlamaGrammar=catalog.grammar_stub())
    with patch.dict(sys.modules, {"llama_cpp": grammar}):
        proposal, _, _ = catalog_completion(model, data, 4096, observe=turns.append)
    return proposal, [turn.phase for turn in turns]


def sketch_and_review(effect, clause):
    sketch = ('with on_demand_start():\n    try:\n        with retry_c2():\n'
              '            SAMPLE(resource="alpha-8")\n    except Failure:\n'
              '        DELIVER(destination="amber-6")\n        raise')
    return [sketch, {"retry_c2": "region2"}, {"region1": {"effect": effect, "clause": clause}}]


class RetryOutcomeRepairTests(TestCase):
    def test_handler_entry_can_be_proved_before_drafting_or_binding(self):
        # A leading failure condition without a comma can be mistaken for a
        # second condition or a request to continue, with or without a citation.
        for effect, clause in (("conditional", "c3"), ("continue", "none"), ("continue", "c3")):
            for omitted in (False, True):
                with self.subTest(effect=effect, clause=clause, missing_handler=omitted):
                    with observe_catalog() as trace:
                        proposal, phases = complete(*outcome_case(effect, clause, omitted=omitted))
                    cause = (Decision.OUTCOME_CONDITIONAL if effect == "conditional" else
                             Decision.OUTCOME_UNCITED if clause == "none" else Decision.OUTCOME_QUALIFIED)
                    self.assertEqual({cause: 1, Decision.ACTIVATION_CONFIRMED: 1}, trace.events)
                    self.assertNotIn("workflow drafting", phases)
                    self.assertEqual(int(omitted), phases.count("failure-only action evidence"))
                    self.assertEqual(int(omitted), phases.count("source action evidence"))
                    self.assertEqual(["failure outcome alignment", "handler activation review",
                                      "source operation inputs", "source operation inputs", "source review"], phases[-5:])
                    intent = proposal["normalizedIntent"]
                    trigger, = intent["triggers"]
                    workflow, = intent["workflows"]
                    self.assertEqual(("MANUAL", [workflow["name"]]), (trigger["type"], trigger["workflows"]))
                    attempt, = workflow["body"]
                    self.assertEqual(("attempt", "propagate"), (attempt["kind"], attempt["disposition"]))
                    retry, = attempt["body"]
                    self.assertEqual(("retry", 3, 7), (retry["kind"], retry["maxAttempts"], retry["delaySeconds"]))
                    work, = retry["body"]
                    handler, = attempt["onFailure"]
                    self.assertEqual(("SAMPLE", {"resource": "alpha-8"}), (work["capability"], work["params"]))
                    self.assertEqual(("DELIVER", {"destination": "amber-6"}),
                                     (handler["capability"], handler["params"]))

    def test_a_second_condition_cannot_be_erased_by_a_later_unconditional_draft(self):
        condition = " and continue only if the release succeeds"
        satisfied = dict.fromkeys(("c1", "c2", "c3"), "satisfied")
        for suffix, effect, clause, activation in (
                (condition, "conditional", "c3", None),
                (condition, "unspecified", "none", None),
                ("", "conditional", "c3", {"c1": "unrelated", "c2": "unrelated", "c3": "conditional"}),
                ("", "conditional", "c3", {"c1": "unrelated", "c2": "conditional", "c3": "entry only"})):
            with self.subTest(suffix=suffix, effect=effect, activation=activation):
                data, replies = source_case(suffix=suffix)
                replies.append({"handler1": {"effect": effect, "clause": clause}})
                if activation:
                    replies.append(activation)
                # Supply complete, otherwise valid responses on both unsafe paths.
                # A refusal due to an exhausted fixture would conceal a bypass.
                if effect == "unspecified":
                    replies.extend([{"resource": "alpha-8"}, {"destination": "amber-6", "content": None}])
                else:
                    replies.extend(sketch_and_review("unspecified", "none"))
                replies.append(satisfied)
                model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
                proposal, phases = complete(data, model)
                self.assertNotIn("workflow drafting", phases)
                self.assertNotIn("source review", phases)
                if activation:
                    self.assertIn("handler activation review", phases)
                self.assertEqual("cannot-plan", proposal.get("kind"))
                self.assertIn("condition", proposal["reason"].casefold())

    def test_unresolved_outlines_cannot_hide_a_second_condition_from_free_sketch_review(self):
        for first, clause in (("conditional", "c3"), ("unspecified", "none")):
            with self.subTest(first=first):
                data, replies = source_case(suffix=" and continue only if the release succeeds")
                # Neither source projection succeeded. The first free sketch is
                # the earliest point at which the handler can be validated.
                replies[-1]["retry_c2"].update(workClause="unresolved", exhaustionClause="unresolved")
                unresolved = {"operation": "unresolved", "clause": "unresolved"}
                replies.append({"ordinary": [dict(unresolved, policy="once")], "onFailure": [unresolved]})
                replies.extend(sketch_and_review(first, clause))
                if first == "conditional":
                    replies.append("SAMPLE(resource) and DELIVER(destination, content)")
                    replies.extend(sketch_and_review("unspecified", "none"))
                replies.append(dict.fromkeys(("c1", "c2", "c3"), "satisfied"))
                model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
                proposal, phases = complete(data, model)
                self.assertIn("source sequence", phases)
                self.assertEqual(1, phases.count("workflow drafting"))
                self.assertEqual(1, phases.count("retry policy alignment"))
                self.assertNotIn("operation interpretation", phases)
                self.assertNotIn("source review", phases)
                self.assertEqual("cannot-plan", proposal.get("kind"))
                self.assertIn("condition", proposal["reason"].casefold())
