# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Resolve the protected extent of a handler separately from its continuation."""
from dataclasses import replace
from itertools import groupby
import json

from control_evidence import Extent, action_prefix, failure_marker, postfix_kind, qualified
from operations_profile import record


def local_exhaustion(text):
    return postfix_kind(text) == "exhaustion"


def global_failure(text):
    event = failure_marker(text)
    if not event or event.extent != Extent.GLOBAL:
        return False
    instruction = text[event.end():]
    return action_prefix(instruction) and not qualified(instruction)


def _target(dialogue, block, clauses, policies, ask):
    evidence = {step.clause: clauses[step.clause] for step in block.handlers}
    if all(local_exhaustion(text) for text in evidence.values()):
        if len(policies) != 1:
            raise ValueError("A local exhaustion handler needs one identifiable retry region.")
        return policies[0]
    if all(global_failure(text) for text in evidence.values()):
        return "all"
    if any(local_exhaustion(text) or global_failure(text) for text in evidence.values()):
        raise ValueError("Separate handlers with different activation conditions.")
    # Keep every distinct instruction in the question. A scope vote authorizes
    # only a contiguous retry or the whole group, never an arbitrary subset.
    goal = {"source": clauses, "work": [{"clause": s.clause, "policy": s.policy} for s in block.ordinary],
            "failureInstructions": list(evidence)}
    prompt = ("Which failures activate ALL of the specified failure instructions? Choose a policy only for "
              "exhaustion of that policy alone. Choose all only if every ordinary step including the steps "
              "without retries is protected. Choose unclear for a subset, a condition or missing evidence. "
              "A consequence after handling does not specify which failures start the handler.")
    options = [*policies, "all", "unclear"]
    reply = ask(dialogue.conversation(prompt, goal=json.dumps(goal, ensure_ascii=False)),
                record({"protect": {"enum": options}}), 40, "failure boundary evidence")
    if (not isinstance(reply, dict) or reply.keys() != {"protect"}
            or reply["protect"] not in options[:-1]):
        raise ValueError("The handler needs an unambiguous protected region.")
    return reply["protect"]


def separate_regions(dialogue, blocks, clauses, ask):
    """Split only at policy boundaries. Preserve the source and order of each call."""
    result = []
    for block in blocks:
        groups = [(key, tuple(rows)) for key, rows in groupby(block.ordinary, key=lambda s: s.policy)]
        policies = [key for key, _ in groups if key != "once"]
        if not block.handlers or not policies or len(groups) == 1:
            result.append(block)
            continue
        target = _target(dialogue, block, clauses, policies, ask)
        if target == "all":
            result.append(block)
            continue
        if policies.count(target) != 1:
            raise ValueError("A handler cannot span disjoint runs of a policy.")
        for key, rows in groups:
            result.append(replace(block, ordinary=rows) if key == target else
                          replace(block, ordinary=rows, handlers=(), disposition=None))
    return result


def check_exhaustion_scope(clauses, retries, failures, failure_marker):
    """Reject a free sketch that widens or detaches a single explicit exhaustion handler."""
    if len(retries) != 1 or len(failures) != 1:
        return
    triggers = [text for text in clauses.values() if failure_marker(text) or local_exhaustion(text)]
    if triggers and all(local_exhaustion(text) for text in triggers):
        handler, = failures.values()
        retry, = retries.values()
        if len(handler["body"]) != 1 or handler["body"][0] is not retry:
            raise ValueError("Only the retry can activate the exhaustion handler.")
