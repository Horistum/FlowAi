# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Private numeric turn counters for paired measurements, outside the provider protocol."""
from typing import NamedTuple

from .contracts import HostError, integer, keys, loads, require
from .transport import MAX_FRAME

MAX_TURNS = 4096
PHASE_COUNT = 13
# Each revision appends slots. A short frame is valid only for its original version.
EVENT_COUNTS = {1: 10, 2: 13, 3: 19}
LEGACY_EVENT_COUNT = EVENT_COUNTS[1]
EVENT_COUNT = EVENT_COUNTS[max(EVENT_COUNTS)]
INVALID = "Invalid turn observations"


class TurnCounts(NamedTuple):
    turns: int
    inputTokens: int
    outputTokens: int
    allowance: int
    capStops: int
    earlyStops: int
    structuredRestarts: int
    enlargedDrafts: int


def validated(raw, attempt, budget):
    """Reject duplicate keys, strings in counters and metrics detached from the dispatch."""
    try:
        require(0 < len(raw) <= MAX_FRAME, INVALID)
        frame = loads(raw)
        keys(frame, ("formatVersion", "effect", "responseSha256", "phases", "events"))
        integer(frame["formatVersion"], 1, max(EVENT_COUNTS))
        require(frame["effect"] == attempt["id"] and frame["responseSha256"] == attempt["responseSha256"], INVALID)
        phases, events = frame["phases"], frame["events"]
        count_expected = EVENT_COUNTS[frame["formatVersion"]]
        require(isinstance(events, list) and len(events) == count_expected, INVALID)
        # v1 combined two meanings at index 6. Keep the old signal distinct
        # rather than attributing old observations to either new category.
        require(frame["formatVersion"] == 1 or events[6] == 0, INVALID)
        for count in events:
            integer(count, maximum=65_536)
        require(isinstance(phases, list) and len(phases) <= PHASE_COUNT, INVALID)
        previous = -1
        turns = inputs = outputs = restarts = extensions = 0
        for row in phases:
            require(isinstance(row, list) and len(row) == len(TurnCounts._fields) + 1, INVALID)
            code = row[0]
            integer(code, previous + 1, PHASE_COUNT - 1)
            previous = code
            counts = TurnCounts(*row[1:])
            for counter in counts:
                integer(counter, maximum=1_000_000_000)
            require(1 <= counts.turns <= MAX_TURNS
                    and counts.capStops + counts.earlyStops <= counts.turns
                    and counts.structuredRestarts <= min(counts.capStops, counts.turns - 1)
                    and counts.outputTokens <= counts.allowance <= counts.turns * budget["maxOutputTokensPerCall"]
                    and counts.capStops <= counts.outputTokens
                    and counts.earlyStops <= counts.allowance - counts.outputTokens, INVALID)
            turns += counts.turns
            inputs += counts.inputTokens
            outputs += counts.outputTokens
            restarts += counts.structuredRestarts
            extensions += counts.enlargedDrafts
        require(turns <= MAX_TURNS and restarts <= 1 and extensions <= 1
                and inputs == attempt["usage"]["input_tokens"] and outputs == attempt["usage"]["output_tokens"],
                INVALID)
        return frame
    except (HostError, KeyError, TypeError, ValueError):
        raise HostError(INVALID) from None
