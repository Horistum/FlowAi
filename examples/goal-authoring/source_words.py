# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Lexical positions for source evidence. No interpretation or model decisions here."""
from dataclasses import dataclass
import re

from operations_profile import quoted_spans


@dataclass(frozen=True)
class Word:
    text: str
    start: int
    end: int
    opaque: bool = False

    @property
    def key(self):
        return "" if self.opaque else self.text.casefold()


_TOKEN = re.compile(r"[\w]+(?:[-'’][\w]+)*|[^\s]")
_CHUNK = re.compile(r"\S+")


def tokens(text, *, operands=False):
    """Preserve raw offsets and keep data (including quoted spaces) indivisible."""
    spans = [(a, b) for a, b, _ in quoted_spans(text)]
    for match in _CHUNK.finditer(text):
        chunk = match[0]
        raw = chunk.rstrip(".,;:!?")
        opaque = any(c in raw for c in "/@") or "=" in raw and raw != "=" or "." in raw and not raw.startswith(".")
        if operands:
            # A dot component is part of the operand, even at the end of a
            # sentence. Keep the whole run so ambiguity can be rejected without
            # ever rewriting a parent reference into the current directory.
            punctuation = chunk[len(raw):]
            dots = len(punctuation) - len(punctuation.lstrip("."))
            if dots > 1 or (dots and raw.endswith(("=", "/"))):
                raw = chunk[:len(raw) + dots]
                opaque = True
        if opaque:
            spans.append((match.start(), match.start() + len(raw)))
    result = []
    pos = 0
    for start, end in sorted(spans):
        if start < pos:
            if end > pos:
                left = result[-1].start
                result[-1] = Word(text[left:end], left, end, True)
                pos = end
            continue
        result.extend(Word(m[0], *m.span()) for m in _TOKEN.finditer(text, pos, start))
        result.append(Word(text[start:end], start, end, True))
        pos = end
    result.extend(Word(m[0], *m.span()) for m in _TOKEN.finditer(text, pos))
    return tuple(result)
