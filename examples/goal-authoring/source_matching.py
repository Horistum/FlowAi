# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bounded feasibility for distinct source-to-obligation assignments."""

MAX_SOURCES = 8


def covers_required(options):
    """Prove coverage without choosing a binding on the user's behalf.

    Map each obligation to its eligible sources. An augmenting path can move
    an earlier match when several obligations depend on the same small pool.
    The match itself is deliberately private. Feasibility is not evidence.
    """
    if len(options) > MAX_SOURCES:
        return False
    graph = {}
    seen = set()
    for item, candidates in options.items():
        graph[item] = set()
        for candidate in candidates:
            seen.add(candidate)
            if len(seen) > MAX_SOURCES:
                return False
            graph[item].add(candidate)
        if not graph[item]:
            return False

    owners = {}

    def cover(item, visited):
        for source in graph[item]:
            if source in visited:
                continue
            visited.add(source)
            if source not in owners or cover(owners[source], visited):
                owners[source] = item
                return True
        return False

    return all(cover(item, set()) for item in graph)
