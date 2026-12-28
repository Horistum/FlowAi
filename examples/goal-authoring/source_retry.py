# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Represent explicit local retry evidence separately from proposed retry regions."""
from dataclasses import dataclass

from operations_profile import quoted_ranges
from source_identity import bare_identifier, object_roles
from source_quantities import NUMBERS, number, only_retry_policy, quantities


def policy_text(text):
    """Keep display data out of retry quantities while retaining source offsets."""
    ranges = quoted_ranges(text)
    if not ranges:
        return text
    masked = list(text)
    for start, stop in ranges:
        masked[start:stop] = "x" * (stop - start)
    return "".join(masked)


@dataclass(frozen=True)
class RetryPolicy:
    """Source identity and quantities. A direct suffix can also identify the retried object."""
    clause: str
    text: str
    bounds: tuple[int, int]
    spans: tuple[tuple[int, int], ...]
    operand: str | None

    def instruction(self):
        # Splice by offsets in the original text. A second regex pass can
        # accidentally delete an example quoted inside a message argument.
        first, second = self.spans
        if only_retry_policy(self.text[first[0]:]):
            return self.text[:first[0]].rstrip(" ,")
        return (self.text[:first[0]] + self.text[first[1]:second[0]] + self.text[second[1]:]).rstrip(" ,")

    def owner(self, dialogue, nodes):
        """Only one unambiguous primary role can constrain ownership without model alignment."""
        if not self.operand or dialogue.arguments.context or dialogue.inputs["userAnswers"]:
            return None
        owners = []
        for node in nodes:
            if node["kind"] != "operation" or node.get("uses"):
                continue
            name = node["capability"]
            if name not in dialogue.choices or name not in dialogue.capabilities:
                continue
            roles = object_roles(dialogue, name)
            if len(roles) == 1:
                field, = roles
                if any(node.get("params", {}).get(key) == self.operand for key in (field, *roles[field])):
                    owners.append(node)
        return owners[0] if len(owners) == 1 else None


def retry_policies(clauses):
    policies = {}
    for key, original in clauses.items():
        if pair := quantities(original).pair():
            bound, interval = pair
            count, delay = bound.value, interval.value
            spans = tuple(sorted((bound.span, interval.span)))
            offset = spans[0][0]
            operand = (bare_identifier(original[:offset].rstrip(" ,"))
                       if only_retry_policy(original[offset:]) else None)
            policies["retry_" + key] = RetryPolicy(key, original, (count, delay), spans, operand)
    return policies


def source_retries(clauses):
    return {name: policy.bounds for name, policy in retry_policies(clauses).items()}


def adjacent_attempt_count(block, clauses, policies):
    """Prove the local antecedent of a plural reference before scopes are renumbered."""
    if len(block.ordinary) != 1 or len(block.handlers) != 1:
        return None
    work, = block.ordinary
    handler, = block.handlers
    policy = policies.get(work.policy)
    if not policy or policy.bounds[0] < 2 or work.clause not in clauses:
        return None
    span = [work.clause]
    if policy.clause != work.clause:
        if not only_retry_policy(policy.text):
            return None
        span.append(policy.clause)
    span.append(handler.clause)
    source = list(clauses)
    start = source.index(work.clause)
    if source[start:start + len(span)] == span:
        return policy.bounds[0]
    return None
