# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Recognize explicit total-attempt and interval quantities without guessing whether a retry is wanted."""
import re

from staged_profile import ATTEMPT_WORDS
from source_control_review import mask_data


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


def operand_text(text):
    """Exclude policy quantities from literal evidence while retaining quoted data verbatim."""
    masked = mask_data(text, keep_offsets=True)
    for pattern in (BOUND, INTERVAL):
        for match in pattern.finditer(masked):
            text = text[:match.start()] + " " * len(match[0]) + text[match.end():]
    return text


def only_retry_policy(text):
    """Identify a standalone bound and interval that cannot identify the work operand."""
    masked = mask_data(text)
    if not BOUND.search(masked) or not INTERVAL.search(masked):
        return False
    residual = INTERVAL.sub(" ", BOUND.sub(" ", text))
    words = re.findall(r"[\w-]+", residual.casefold())
    connectors = {"try", "retry", "repeat", "make", "allow", "waiting", "with", "and", "it",
                  "zkus", "zkoušej", "opakuj", "to", "a", "s", "se",
                  "versuche", "wiederhole", "es", "mit", "und", "jeweils"}
    return all(word in connectors for word in words)


def source_retries(clauses):
    policies = {}
    for key, text in clauses.items():
        text = mask_data(text)
        bounds, intervals = list(BOUND.finditer(text)), list(INTERVAL.finditer(text))
        if len(bounds) != 1 or len(intervals) != 1:
            continue
        bound, interval = bounds[0], intervals[0]
        count = TIMES[bound[2].casefold()] if bound[2] else number(bound[1] or bound[3] or bound[4])
        delay = number(interval[1] or interval[2])
        if 1 <= count <= 100 and 0 <= delay <= 3600:
            policies["retry_" + key] = (count, delay)
    return policies
