# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Public, hand-written canonical witnesses for the scoped join reviewer."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from authoring_host.contracts import HostError
from authoring_host.infrastructure import match_candidate
from authoring_host.join_review import review_joins
from authoring_host.scope_regions import control_layout, match_tasks


def _data(source, target, binding, merge=None, *, task=False):
    edge = dict(sourceNodeId=source, targetNodeId=target, resolution="RESOLVED",
                evidence="DATA_REFERENCE", path=[source, target])
    if merge:
        edge["evidenceReference"] = f"flow.merge:{merge}:{binding}"
    value = dict(edge, kind="VALUE", channel=binding)
    if task:
        value["evidenceReference"] = f"sample.read.params.{binding}"
    return [dict(edge, kind="ORDERING"), value]


def _read(node, result, **kwargs):
    return dict(id=node, kind="call-api", module="sample", action="read", resultName=result,
                semanticCapability="CALL_API", inputs=kwargs.pop("inputs", {}), **kwargs)


def _set(node, detail):
    return dict(id=node, kind="set", detail=detail)


def _witness():
    region = dict(node=1, kind="condition", condition="window", arm="then")
    follow = dict(region, node=3, condition="repeat")
    label = {"join": {"then": {"step": 2, "output": "text"}, "otherwise": {"step": 3, "output": "label"}}}
    key = {"join": {"then": {"step": 2, "output": "id"}, "otherwise": {"step": 3, "output": "key"}}}
    operations = [
        dict(regionPath=[region]),
        dict(regionPath=[region], valueFrom={"previous": {"step": 1, "output": "id"}}),
        dict(regionPath=[dict(region, arm="otherwise")]),
        dict(valueFrom={"message": label, "subject": label, "resource": key}),
        dict(regionPath=[follow], valueFrom={"name": label}),
    ]
    branch = dict(id="decision", kind="condition", condition="window", then=[
        _read("first", "earlier"),
        _read("second", "fresh", inputs={"previous": "earlier.id"}, dependencies=["first"]),
        _set("a", "primary = fresh.id"),
        _set("b", "title = fresh.text"),
    ], otherwise=[
        _read("third", "fallback"),
        _set("c", "secondary = fallback.key"),
        _set("d", "caption = fallback.label"),
    ])
    nodes = [
        branch,
        _set("m1", "identity = merge(primary, secondary)"),
        _set("m2", "description = merge(title, caption)"),
        _read("fourth", "saved", inputs={"message": "description", "subject": "description", "resource": "identity"},
              dependencies=["m1", "m2"]),
        dict(id="later", kind="condition", condition="repeat",
             then=[_read("fifth", "reported", inputs={"name": "description"}, dependencies=["m2"])]),
    ]
    edges = [
        *_data("first", "second", "earlier", task=True),
        *_data("second", "a", "fresh"), *_data("second", "b", "fresh"),
        *_data("third", "c", "fallback"), *_data("third", "d", "fallback"),
        *_data("a", "m1", "primary", "identity"), *_data("c", "m1", "secondary", "identity"),
        *_data("b", "m2", "title", "description"), *_data("d", "m2", "caption", "description"),
        *_data("m1", "fourth", "identity", task=True), *_data("m2", "fourth", "description", task=True),
        *_data("m2", "fifth", "description", task=True),
    ]
    return operations, dict(nodes=nodes, dependencyRelations=edges)


class JoinReviewTest(unittest.TestCase):
    def test_local_names_and_edge_order_do_not_choose_a_producer(self):
        operations, plan = _witness()
        wire = json.dumps(plan)
        for old, new in (("primary", "z_key"), ("secondary", "a_key"), ("fresh", "source_two"),
                         ("identity", "selected_key"), ("description", "selected_label")):
            wire = wire.replace(old, new)
        renamed = json.loads(wire)
        renamed["dependencyRelations"].reverse()
        cleaned = review_joins(renamed, control_layout(operations), operations)
        self.assertIsNone(match_tasks(cleaned, operations)[1])

    def test_shared_fields_cannot_confuse_a_literal_with_a_result_name(self):
        operations, plan = _witness()
        for word in ("true", "false", "null", "not"):
            ambiguous = json.loads(json.dumps(plan).replace("description", word))
            with self.subTest(word=word), self.assertRaisesRegex(HostError, "ambiguous"):
                review_joins(ambiguous, control_layout(operations), operations)

    def test_candidate_checks_direct_reads_and_prerequisites_alongside_joins(self):
        operations, plan = _witness()
        for op in operations:
            op.update(selectedBinding="sample.read", requiredCapability="CALL_API", parameters={})
        plan["inputs"] = control_layout(operations)["inputs"]
        scope, plans = {"operations": operations}, {"workflows": [{"canonicalPlan": plan}]}
        tasks, error = match_candidate(scope, plans)
        self.assertIsNone(error)
        self.assertEqual(5, len(tasks))
        tasks[1]["inputs"]["previous"] = "earlier.text"
        self.assertIsNotNone(match_candidate(scope, plans)[1])
        tasks[1]["inputs"]["previous"] = "earlier.id"
        tasks[3]["dependencies"].append("second")
        self.assertIsNotNone(match_candidate(scope, plans)[1])

    def test_multiple_pairs_shared_inputs_and_later_branch_preserve_occurrences(self):
        operations, plan = _witness()
        before = deepcopy(plan)
        cleaned = review_joins(plan, control_layout(operations), operations)
        tasks, error = match_tasks(cleaned, operations)
        self.assertIsNone(error)
        self.assertEqual(["first", "second", "third", "fourth", "fifth"], [task["id"] for task in tasks])
        self.assertIs(tasks[1], plan["nodes"][0]["then"][1])
        self.assertIsNot(cleaned[0], plan["nodes"][0])
        self.assertEqual(before, plan)

    def test_nested_join_preserves_failure_disposition_and_retry_scope(self):
        operations, plan = _witness()
        enclosing = dict(node=1, kind="try", arm="body", propagate=True)
        retry = dict(node=1, kind="retry", arm="body", max=2, delay="1s", backoff="fixed")
        for op in operations:
            op["regionPath"] = [enclosing, retry, *op.get("regionPath", [])]
        operations.append(dict(regionPath=[dict(enclosing, arm="errorHandler")]))
        plan["nodes"] = [dict(id="guard", kind="try",
                              body=[dict(id="poll", kind="retry", max=2, delay="1s", backoff="fixed", body=plan["nodes"])],
                              errorHandler=[_read("audit", "notice"), dict(id="failed", kind="rethrow-caught-failure")])]
        cleaned = review_joins(plan, control_layout(operations), operations)
        self.assertIsNone(match_tasks(cleaned, operations)[1])
        self.assertEqual("rethrow-caught-failure", cleaned[0]["errorHandler"][-1]["kind"])

    def test_rejects_moved_hidden_and_misbound_statements(self):
        for mutation in (
            lambda n: n[0]["then"][2].update(detail="primary = earlier.id"),
            lambda n: n[0]["otherwise"][1].update(detail="secondary = fallback.label"),
            lambda n: n[0]["then"][2].update(detail="primary = fresh?.id"),
            lambda n: n[0]["then"][2].update(detail="window = fresh.id"),
            lambda n: n[0]["then"][2].update(module="sample", action="read"),
            lambda n: n[0]["then"][2].update(id="first"),
            lambda n: n[0]["then"][2].update(dependencies=["second"]),
            lambda n: n[0]["then"].pop(2),
            lambda n: n[0]["then"].insert(1, n[0]["then"].pop()),
            lambda n: n[0]["otherwise"].append(n.pop(1)),
            lambda n: n.insert(3, _set("extra", "hidden = description")),
            lambda n: n[1].update(detail="identity = merge(secondary, primary)"),
            lambda n: n[1].update(detail="identity = merge(primary, caption)"),
            lambda n: n[1].update(detail="identity = merge(primary, secondary, title)"),
            lambda n: n[2].update(body=[_set("extra", "hidden = description")]),
            lambda n: n[3]["inputs"].update(message="identity"),
            lambda n: n[3]["inputs"].update(subject="fresh.text"),
            lambda n: n[3].update(dependencies=["m2"]),
            lambda n: n[3]["dependencies"].append("b"),
            lambda n: n[4]["then"][0]["inputs"].clear(),
        ):
            operations, plan = _witness()
            mutation(plan["nodes"])
            with self.subTest(line=mutation.__code__.co_firstlineno), self.assertRaises(HostError):
                review_joins(plan, control_layout(operations), operations)

    def test_every_alias_merge_and_consumer_needs_its_own_resolved_value(self):
        operations, plan = _witness()
        layout = control_layout(operations)
        for index, edge in enumerate(plan["dependencyRelations"]):
            if edge["kind"] != "VALUE" or edge["sourceNodeId"] == "first":
                continue
            for change in (None, dict(resolution="AMBIGUOUS"), dict(channel="other"),
                           dict(evidence="DECLARED_ORDERING"), dict(path=[]), dict(evidenceReference="flow.merge:wrong")):
                forged = deepcopy(plan)
                if change is None:
                    forged["dependencyRelations"].pop(index)
                else:
                    forged["dependencyRelations"][index].update(change)
                with self.subTest(edge=index, change=change), self.assertRaises(HostError):
                    review_joins(forged, layout, operations)

    def test_unowned_edges_and_branch_local_prerequisites_are_rejected(self):
        for edge in (_data("second", "fourth", "fresh")[0], _data("a", "fourth", "primary")[1],
                     _data("m1", "fifth", "identity")[1], _data("m2", "fifth", "description")[1]):
            operations, plan = _witness()
            plan["dependencyRelations"].append(edge)
            with self.subTest(edge=edge), self.assertRaises(HostError):
                review_joins(plan, control_layout(operations), operations)
