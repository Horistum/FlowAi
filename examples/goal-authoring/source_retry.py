"""Recognize explicit total-attempt and interval quantities without guessing whether a retry is wanted."""
import re

from staged_profile import ATTEMPT_WORDS


NUMBERS = {**ATTEMPT_WORDS, "jednu": 1, "jedna": 1, "dva": 2, "dvě": 2, "tři": 3, "čtyři": 4,
           "pět": 5, "šest": 6, "sedm": 7, "osm": 8, "devět": 9, "deset": 10}
NUMBER = r"(?:[0-9]{1,4}|" + "|".join(NUMBERS) + ")"
TIMES = dict(zip("jednou dvakrát třikrát čtyřikrát pětkrát šestkrát sedmkrát osmkrát devětkrát desetkrát".split(), range(1, 11)))
BOUND = re.compile(r"\b(?:at most|up to|no more than|maximum of)\s+(" + NUMBER + r")\s+(?:attempts?|tries|times)\b"
                   r"|\b(?:nejvýš(?:e)?|maximálně)\s+(?:(" + "|".join(TIMES) + r")|(" + NUMBER +
                   r")\s*(?:krát|pokus(?:y|ů)?))\b", re.IGNORECASE)
UNIT = r"(?:seconds?|secs?|s|sekund(?:u|y)?|vteřin(?:u|y)?)"
INTERVAL = re.compile(r"\b(" + NUMBER + r")\s+" + UNIT + r"\s+(?:apart|between\s+(?:the\s+)?attempts)\b|"
                      r"\b(?:interval of|mezi pokusy(?:\s+počkej)?)\s+(" + NUMBER + r")\s+" + UNIT + r"\b",
                      re.IGNORECASE)


def number(value):
    value = value.casefold()
    return int(value) if value.isascii() and value.isdigit() else NUMBERS[value]


def only_retry_policy(text):
    """Identify a standalone bound and interval that cannot identify the work operand."""
    if not BOUND.search(text) or not INTERVAL.search(text):
        return False
    residual = INTERVAL.sub(" ", BOUND.sub(" ", text))
    words = re.findall(r"[\w-]+", residual.casefold())
    connectors = {"try", "retry", "repeat", "make", "allow", "with", "and", "it",
                  "zkus", "zkoušej", "opakuj", "to", "a", "s", "se"}
    return all(word in connectors for word in words)


def source_retries(clauses):
    policies = {}
    for key, text in clauses.items():
        bounds, intervals = list(BOUND.finditer(text)), list(INTERVAL.finditer(text))
        if len(bounds) != 1 or len(intervals) != 1:
            continue
        bound, interval = bounds[0], intervals[0]
        count = TIMES[bound[2].casefold()] if bound[2] else number(bound[1] or bound[3])
        delay = number(interval[1] or interval[2])
        if 1 <= count <= 100 and 0 <= delay <= 3600:
            policies["retry_" + key] = (count, delay)
    return policies
