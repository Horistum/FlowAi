# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bind counts and durations to their units and qualifiers, preserving raw character ranges."""
from dataclasses import dataclass
import re

from control_evidence import negated
from source_words import tokens

NUMBERS = {word: n for vocab in (
    "zero one two three four five six seven eight nine ten",
    "nula jedna dva tři čtyři pět šest sedm osm devět deset",
    "null eins zwei drei vier fünf sechs sieben acht neun zehn",
) for n, word in enumerate(vocab.split())}
NUMBERS.update(jednu=1, dvě=2, ein=1, eine=1)
_FREQUENCY = {word: n for n, word in enumerate(
    "jednou dvakrát třikrát čtyřikrát pětkrát šestkrát sedmkrát osmkrát devětkrát desetkrát".split(), 1)}
_FREQUENCY.update(once=1, twice=2, einmal=1, zweimal=2)
_ATTEMPT = frozenset("attempt attempts tries try times mal versuch versuche krát pokus pokusy pokusů".split())
_SECOND = frozenset("s sec secs second seconds sekund sekundu sekundy sekunden sekunde vteřin vteřinu vteřiny".split())
_MAXIMUM = frozenset("maximum höchstens nejvýš nejvýše maximálně celkem".split())
_GAP = frozenset("apart abstand interval odstupem".split())
_BETWEEN = frozenset("between mezi zwischen".split())
_LINK = frozenset("the den der".split())
_CONNECTORS = frozenset("try retry repeat make allow waiting with and it zkus zkoušej opakuj to a s se "
                        "versuche wiederhole es mit und jeweils".split())


def number(value):
    value = value.casefold()
    return int(value) if value.isascii() and value.isdigit() else NUMBERS[value]


@dataclass(frozen=True)
class Quantity:
    value: int
    start: int
    end: int

    @property
    def span(self):
        return self.start, self.end


def _limit(keys, i):
    """Locate a quantitative upper bound. Lower bounds and increments have different semantics."""
    if i and keys[i - 1] in _MAXIMUM:
        return i - 1
    if i >= 2:
        modifier, comparison = keys[i - 2:i]
        if ((modifier == "at" and comparison == "most") or
                (modifier == "up" and comparison == "to") or
                (modifier == "bis" and comparison == "zu") or
                (modifier == "maximum" and comparison == "of")):
            return i - 2
        if i >= 3 and keys[i - 3] == "no" and modifier == "more" and comparison == "than":
            return i - 3
    return None


def _spacing(keys, start, end):
    """A time amount alone might be a timeout. Require an explicit gap or attempt relation."""
    if end < len(keys) and keys[end] in _GAP:
        return start, end + 1
    if end < len(keys) and keys[end] in _BETWEEN:
        unit = end + 1
        if unit < len(keys) and keys[unit] in _LINK:
            unit += 1
        if unit < len(keys) and keys[unit] in _ATTEMPT:
            return start, unit + 1
    if start >= 2 and keys[start - 2] in _GAP and keys[start - 1] == "of":
        return start - 2, end
    if start and keys[start - 1] in _GAP:
        prefix = 2 if start >= 2 and keys[start - 2] == "s" else 1
        return start - prefix, end
    left = start - 1 if start and keys[start - 1] in {"wait", "počkej"} else start
    if left >= 2 and keys[left - 2] in _BETWEEN and keys[left - 1] in _ATTEMPT:
        return left - 2, end
    return None


@dataclass(frozen=True)
class Quantities:
    counts: tuple[Quantity, ...]
    delays: tuple[Quantity, ...]
    disputed: bool

    def pair(self):
        if not self.disputed and len(self.counts) == len(self.delays) == 1:
            count, delay = self.counts[0], self.delays[0]
            if (1 <= count.value <= 100 and 0 <= delay.value <= 3600 and
                    (count.end <= delay.start or delay.end <= count.start)):
                return count, delay
        return None


def quantities(text):
    words = tokens(text)
    keys = [w.key for w in words]
    counts, delays = [], []
    unbound = False
    for i, key in enumerate(keys):
        unit = keys[i + 1] if i + 1 < len(keys) else None
        if i and (keys[i - 1] in {"+", "-", "−"} or
                  words[i - 1].end == words[i].start and keys[i - 1] in {".", ","}):
            unbound |= unit in _ATTEMPT or unit in _SECOND
            continue
        compact = re.fullmatch(r"([0-9]{1,4})krát", key)
        if key in _FREQUENCY or compact:
            limit = _limit(keys, i)
            if limit is not None:
                value = int(compact[1]) if compact else _FREQUENCY[key]
                counts.append(Quantity(value, words[limit].start, words[i].end))
            elif i or key != "once":
                unbound = True
            continue
        if unit not in _ATTEMPT and unit not in _SECOND:
            continue
        if not (key in NUMBERS or key.isascii() and key.isdigit() and len(key) <= 4):
            unbound |= bool(re.match(r"[-+−.]?\d", words[i].text))
            continue
        value = number(key)
        if unit in _ATTEMPT:
            start, end = _limit(keys, i), i + 2
            if end + 1 < len(keys) and keys[end] == "in" and keys[end + 1] == "total":
                start, end = i if start is None else start, end + 2
            if start is not None:
                counts.append(Quantity(value, words[start].start, words[end - 1].end))
            else:
                unbound = True
        elif unit in _SECOND and (span := _spacing(keys, i, i + 2)):
            start, end = span
            delays.append(Quantity(value, words[start].start, words[end - 1].end))
    # A comparative can itself start with a negative particle. Only exempt
    # the exact span of a proved upper bound from the general polarity check.
    remainder = text
    if len(counts) == 1:
        count, = counts
        remainder = text[:count.start] + " " + text[count.end:]
    return Quantities(tuple(counts), tuple(delays), unbound or negated(remainder))


def only_retry_policy(text):
    pair = quantities(text).pair()
    return bool(pair and all(
        any(q.start <= word.start and word.end <= q.end for q in pair)
        or word.key in _CONNECTORS or word.key in {",", ".", ";", "!"}
        for word in tokens(text)
    ))


def local_retry_policy(sentence):
    """Check a model-selected retry against one local explicit total."""
    limits = quantities(sentence)
    if pair := limits.pair():
        count, delay = pair
        if only_retry_policy(sentence[min(count.start, delay.start):]):
            return count.value, delay.value
        return None
    if limits.delays or len(limits.counts) > 1 or limits.counts and limits.disputed or negated(sentence):
        return None
    words = list(tokens(sentence))
    if words and words[-1].key in {".", "!", "?", ";"}:
        words.pop()
    if (len(words) < 3 or not words[0].key or words[0].key in {"retry", "repeat", "redo", "rerun"}
            or words[1].key in {",", ";", ".", "!"}):
        return None
    # Without a delay, a count must modify a single action with one operand.
    if limits.counts:
        count, = limits.counts
        if count.start == words[2].start and count.end == words[-1].end and 1 <= count.value <= 100:
            return count.value, None
    elif len(words) == 3 and words[2].key in {"once", "twice"}:
        return _FREQUENCY[words[2].key], None
    elif len(words) == 4 and words[3].key == "times":
        amount = words[2].key
        if amount in NUMBERS or amount.isascii() and amount.isdigit() and len(amount) <= 3:
            value = number(amount)
            if 1 <= value <= 100:
                return value, None
    return None
