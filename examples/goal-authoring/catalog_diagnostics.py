# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Fixed counters for a single observed catalog dispatch. Never collect model content."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from enum import IntEnum
import hashlib
import json
import os
import stat


class Decision(IntEnum):
    INPUT_INFEASIBLE = 0
    INPUT_AMBIGUOUS = 1
    INPUT_CONFLICT = 2
    INPUT_UNSUPPORTED = 3
    INPUT_RECOVERED = 4
    RETRY_INFEASIBLE = 5
    RETRY_AMBIGUOUS = 6  # Reserved for v1, which combined declaration and placement ambiguity.
    RETRY_CONFLICT = 7
    RETRY_LIMIT = 8
    RETRY_RESOLVED = 9
    RETRY_COUNT_UNCLEAR = 10
    RETRY_COUNT_CONFLICT = 11
    RETRY_PLACEMENT_AMBIGUOUS = 12
    OUTCOME_CONDITIONAL = 13
    OUTCOME_UNCITED = 14
    OUTCOME_QUALIFIED = 15
    ACTIVATION_UNBOUND = 16
    ACTIVATION_UNCERTAIN = 17
    ACTIVATION_CONFIRMED = 18


# Numeric codes and column positions are stable within the private frame version.
# Only these groups can leave the provider. Unknown phases share one bucket.
class Phase(IntEnum):
    OTHER = 0
    INVENTORY = 1
    CONTROL = 2
    BINDING = 3
    RETRY = 4
    REVIEW = 5
    INTERPRETATION = 6
    INITIAL_DRAFT = 7
    REPAIRED_DRAFT = 8
    FINAL_DRAFT = 9
    INPUT_RECOVERY = 10
    INPUT_DISPUTE = 11
    RECORDS = 12


_GROUPS = {
    Phase.INVENTORY: ("operation selection", "guarded operation selection", "operation count",
                      "source sequence", "operation occurrence inventory", "operation occurrence selection",
                      "operation source alignment", "instruction independence", "source instruction order",
                      "compound operation order", "source action evidence", "service route selection"),
    Phase.CONTROL: ("control selection", "failure outcome alignment", "failure-only action evidence",
                    "recovery evidence review", "approval evidence", "approval responsibility review",
                    "approval wording evidence", "branch condition evidence", "terminal action scope",
                    "workflow launch evidence", "failure boundary evidence", "handler activation review"),
    Phase.BINDING: ("source operation inputs", "source argument binding", "source data values",
                    "source object evidence", "occurrence object evidence", "explicit operand evidence",
                    "consumed output type", "optional input review", "result source alignment",
                    "shared result inputs", "producer input binding", "additional input evidence",
                    "named input role", "source input owner", "source input ownership", "source input role",
                    "shared source input owners", "described result bindings", "competing result and literal",
                    "fixed inputs alongside returned data", "conflicting operand review"),
    Phase.RETRY: ("policy anchors", "retry occurrence evidence", "independent retry declarations",
                  "retry policy alignment", "source declaration census"),
    Phase.REVIEW: ("source review", "compiler diagnostic review", "clarification review"),
    Phase.INTERPRETATION: ("operation interpretation",),
    Phase.INPUT_RECOVERY: ("omitted input evidence",),
    Phase.INPUT_DISPUTE: ("disputed input inventory",),
    Phase.RECORDS: ("common record input scope", "fixed record input", "per-record input evidence",
                    "record association review", "record expression order", "record expression shape",
                    "record expression operands", "record input presence", "record input value kind",
                    "relationship record scope", "service record table", "varying record input"),
}
_PHASE = {name: key for key, names in _GROUPS.items() for name in names}
_CURRENT = ContextVar("catalog_observations", default=None)


def record_decision(event):
    """Count a validator decision, including rejections recovered on later drafts."""
    current = _CURRENT.get()
    if current is not None:
        if not isinstance(event, Decision):
            raise TypeError("Expected a catalog decision code.")
        current.events[event] += 1


@contextmanager
def observe_catalog():
    """Scope counters to this dispatch, including early exits and nested checks."""
    counters = CatalogCounters()
    token = _CURRENT.set(counters)
    try:
        yield counters
    finally:
        _CURRENT.reset(token)


class CatalogCounters:
    def __init__(self):
        self.events = Counter()
        self.phases = {}
        self.drafts = 0

    def __call__(self, turn):
        phase = _PHASE.get(turn.phase, Phase.OTHER)
        if turn.phase == "workflow drafting":
            phase = (Phase.INITIAL_DRAFT, Phase.REPAIRED_DRAFT, Phase.FINAL_DRAFT)[self.drafts]
            self.drafts += 1
        row = self.phases.setdefault(phase, [0] * 8)
        delta = (1, turn.prompt_tokens, turn.completion_tokens, turn.limit, turn.hit_limit,
                 turn.truncated and not turn.hit_limit, turn.retry, turn.enlarged)
        for i, count in enumerate(delta):
            row[i] += count

    def publish(self, fd, effect, response):
        # The host provides a private descriptor. Only the aggregate passes through it.
        if fd <= 2 or not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise ValueError("Invalid measurement channel.")
        frame = dict(formatVersion=3, effect=effect, responseSha256=hashlib.sha256(response).hexdigest(),
                     phases=[[code, *counts] for code, counts in sorted(self.phases.items())],
                     events=[self.events[code] for code in Decision])
        data = (json.dumps(frame, separators=(",", ":")) + "\n").encode("ascii")
        with os.fdopen(fd, "wb") as channel:
            channel.write(data)
