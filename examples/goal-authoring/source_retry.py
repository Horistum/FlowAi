# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Represent explicit local retry evidence separately from proposed retry regions."""
from dataclasses import dataclass
import re

from operations_profile import quoted_ranges
from source_identity import bare_identifier, object_roles
from staged_profile import ATTEMPT_WORDS


NUMBERS = {**ATTEMPT_WORDS, "jednu": 1, "jedna": 1, "dva": 2, "dvě": 2, "tři": 3, "čtyři": 4,
           "pět": 5, "šest": 6, "sedm": 7, "osm": 8, "devět": 9, "deset": 10,
           "ein": 1, "eine": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6,
           "sieben": 7, "acht": 8, "neun": 9, "zehn": 10}
NUMBER = r"(?:[0-9]{1,4}|" + "|".join(NUMBERS) + ")"
TIMES = dict(zip("jednou dvakrát třikrát čtyřikrát pětkrát šestkrát sedmkrát osmkrát devětkrát desetkrát".split(), range(1, 11)))
BOUND = re.compile(r"\b(?:at most|up to|no more than|maximum of|höchstens|bis zu)\s+(" + NUMBER + r")\s+(?:attempts?|tries|times|mal|versuche?)\b"
                   r"|\b(?:nejvýš(?:e)?|maximálně|celkem)\s+(?:(" + "|".join(TIMES) + r")|(" + NUMBER +
                   r")\s*(?:krát|pokus(?:y|ů)?))\b"
                   r"|(?<![\w.,+-])(" + NUMBER + r")\s+(?:times|attempts|tries)\s+in total\b", re.IGNORECASE)
UNIT = r"(?:seconds?|secs?|s|sekund(?:u|y|en|e)?|vteřin(?:u|y)?)"
INTERVAL = re.compile(r"(?<![\w.,+-])(" + NUMBER + r")\s+" + UNIT + r"\s+(?:apart|between\s+(?:the\s+)?attempts|abstand)\b|"
                      r"\b(?:interval of|s odstupem|mezi pokusy(?:\s+počkej)?)\s+(" + NUMBER + r")\s+" + UNIT + r"\b",
                      re.IGNORECASE)


def number(value):
    value = value.casefold()
    return int(value) if value.isascii() and value.isdigit() else NUMBERS[value]


def policy_text(text):
    """Keep display data out of retry quantities while retaining source offsets."""
    ranges = quoted_ranges(text)
    if not ranges:
        return text
    masked = list(text)
    for start, stop in ranges:
        masked[start:stop] = "x" * (stop - start)
    return "".join(masked)


def only_retry_policy(text):
    """Identify a standalone bound and interval that cannot identify the work operand."""
    if not BOUND.search(text) or not INTERVAL.search(text) or quoted_ranges(text):
        return False
    residual = INTERVAL.sub(" ", BOUND.sub(" ", text))
    words = re.findall(r"[\w-]+", residual.casefold())
    connectors = {"try", "retry", "repeat", "make", "allow", "waiting", "with", "and", "it",
                  "zkus", "zkoušej", "opakuj", "to", "a", "s", "se",
                  "versuche", "wiederhole", "es", "mit", "und", "jeweils"}
    return all(word in connectors for word in words)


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
        if not BOUND.search(original) or not INTERVAL.search(original):
            continue
        text = policy_text(original)
        bounds, intervals = list(BOUND.finditer(text)), list(INTERVAL.finditer(text))
        if len(bounds) != 1 or len(intervals) != 1:
            continue
        bound, interval = bounds[0], intervals[0]
        count = TIMES[bound[2].casefold()] if bound[2] else number(bound[1] or bound[3] or bound[4])
        delay = number(interval[1] or interval[2])
        if 1 <= count <= 100 and 0 <= delay <= 3600:
            spans = tuple(sorted((bound.span(), interval.span())))
            offset = spans[0][0]
            operand = (bare_identifier(original[:offset].rstrip(" ,"))
                       if only_retry_policy(original[offset:]) else None)
            policies["retry_" + key] = RetryPolicy(key, original, (count, delay), spans, operand)
    return policies


def source_retries(clauses):
    return {name: policy.bounds for name, policy in retry_policies(clauses).items()}
