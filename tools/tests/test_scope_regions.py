# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

import copy
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from authoring_host.contracts import HostError
from authoring_host.scope_regions import match_tasks, validate_path


class ScopeRegionTests(unittest.TestCase):
    def test_large_node_and_arm_indices_and_deep_paths(self):
        outer = {"kind": "parallel", "arm": "branches", "node": 300, "index": 299, "name": "release", "failFast": False}
        inner = {"kind": "condition", "arm": "then", "node": 1, "condition": "window"}
        validate_path([outer] + [inner] * 16)

    def test_control_parameters_paths_and_propagation_are_observed(self):
        task = {"kind": "task", "module": "kubernetes", "action": "get"}
        notice = {"kind": "notification", "module": "mail", "action": "send"}
        retry = {"kind": "retry", "max": 3, "delay": "5s", "backoff": "fixed", "body": [task]}
        node = {"kind": "try", "requiredCapabilities": ["errorHandlers.finally"], "body": [retry], "errorHandler": [notice, {"kind": "rethrow-caught-failure"}]}
        body = {"node": 1, "kind": "try", "arm": "body", "propagate": True}
        nested = {"node": 1, "kind": "retry", "arm": "body", "max": 3, "delay": "5s", "backoff": "fixed"}
        scope = [{"regionPath": [body, nested]}, {"regionPath": [dict(body, arm="errorHandler")]}]
        for step in scope:
            validate_path(step["regionPath"])
        self.assertEqual(match_tasks([node], scope), ([task, notice], None))
        for field, value in (("max", 2), ("backoff", "exponential"), ("delay", "2s")):
            mutant = copy.deepcopy(node)
            mutant["body"][0][field] = value
            self.assertIsNotNone(match_tasks([mutant], scope)[1])
        self.assertIsNotNone(match_tasks([dict(node, body=[])], scope)[1])
        self.assertIsNotNone(match_tasks([dict(node, errorHandler=[notice])], scope)[1])
        self.assertIsNotNone(match_tasks([dict(node, body=[retry, notice])], scope)[1])
        self.assertIsNotNone(match_tasks([node, {"kind": "approval"}], scope)[1])

    def test_parallel_arms_keep_identity_and_shared_control_settings(self):
        task = {"kind": "task", "module": "git", "action": "checkout"}
        branches = [{"name": name, "steps": [task]} for name in ("atlas", "boreal")]
        node = {"kind": "parallel", "failFast": False, "branches": branches}
        scope = [{"regionPath": [{"node": 1, "kind": "parallel", "arm": "branches", "failFast": False,
                                  "index": i, "name": branch["name"]}]} for i, branch in enumerate(branches, 1)]
        for step in scope:
            validate_path(step["regionPath"])
        self.assertIsNone(match_tasks([node], scope)[1])
        self.assertIsNotNone(match_tasks([dict(node, branches=list(reversed(branches)))], scope)[1])
        self.assertIsNotNone(match_tasks([dict(node, failFast=True)], scope)[1])

    def test_unreviewed_controls_and_incomplete_paths_are_rejected(self):
        branch = {"node": 1, "kind": "condition", "arm": "then", "condition": "window"}
        validate_path([branch])
        for path in ([dict(branch, kind="unknown")], [dict(branch, arm="body")], [dict(branch, node=True)],
                     [{"kind": "condition", "node": 1, "arm": "then"}]):
            with self.assertRaises(HostError):
                validate_path(path)
        task = {"kind": "task", "module": "rest", "action": "call"}
        self.assertIsNotNone(match_tasks([{"kind": "condition", "condition": "other", "then": [task]}],
                                         [{"regionPath": [branch]}])[1])
