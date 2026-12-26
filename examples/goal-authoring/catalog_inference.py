# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""One accounting boundary for every model turn within a catalog dispatch."""
from dataclasses import dataclass
import json
import math


class IncompleteCompletion(ValueError):
    """A partial free draft is unusable, but may be replaced by a semantic repair."""


class InferenceLimit(Exception):
    """A completed decision cannot be obtained. Do not repair an unrelated proposal."""


@dataclass(frozen=True)
class TurnUsage:
    phase: str
    limit: int
    prompt_tokens: int
    completion_tokens: int
    truncated: bool
    retry: bool
    enlarged: bool = False

    @property
    def hit_limit(self):
        return self.truncated and self.completion_tokens == self.limit


def compile_grammar(definition):
    from llama_cpp import LlamaGrammar
    try:
        if isinstance(definition, str):
            return LlamaGrammar.from_string(definition, verbose=False)
        return LlamaGrammar.from_json_schema(json.dumps(definition), verbose=False)
    except (ValueError, KeyError, TypeError, RuntimeError) as error:
        raise OSError("Local inference failed while compiling a grammar.") from error


def _decision_fields(pairs):
    # The default JSON reader silently replaces a field, including a nested
    # verdict or producer reference, if the model emits that field twice.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("A structured decision contains a duplicate field.")
    return result


def _finite_number(text):
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("A structured decision contains an invalid number.")
    return number


class CatalogInference:
    """Bounded decoding with a single optional restart across all structured decisions."""

    minimum = 24

    def __init__(self, llm, output_tokens, *, observe=None):
        self.llm = llm
        self.output_tokens = output_tokens
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0}
        self.request_id = "catalog-author"
        self.restarted = False
        self.draft_limited = False
        self.observe = observe

    @property
    def remaining(self):
        return self.output_tokens - self.usage["completion_tokens"]

    def finish(self, result):
        return result, self.usage.copy(), self.request_id

    def _turn(self, messages, limit, phase, *, retry=False, enlarged=False, **options):
        cap = min(limit, self.remaining)
        if cap < self.minimum:
            raise InferenceLimit(f"Insufficient remaining output budget for {phase}.")
        try:
            answer = self.llm.create_chat_completion(messages=messages, temperature=0, seed=42,
                                                     max_tokens=cap, **options)
            identifier = answer["id"]
            counts = {key: answer["usage"][key] for key in self.usage}
            choice = answer["choices"][0]
            finish = choice["finish_reason"]
            content = choice["message"]["content"]
            if (not isinstance(identifier, str) or not identifier or finish not in ("stop", "length")
                    or not isinstance(content, str) or any(type(n) is not int or n < 0 for n in counts.values())
                    or counts["completion_tokens"] > cap):
                raise ValueError("Invalid inference receipt")
        except (ValueError, KeyError, IndexError, TypeError, RuntimeError) as error:
            raise OSError("Local inference failed during completion.") from error
        self.request_id = identifier
        for key, count in counts.items():
            self.usage[key] += count
        turn = TurnUsage(phase, cap, **counts, truncated=finish == "length", retry=retry, enlarged=enlarged)
        if self.observe is not None:
            self.observe(turn)
        return turn, None if turn.truncated else content

    def draft(self, messages, limit, *, final, review_limit, **options):
        # A longer last sketch can use only the surplus beyond the ordinary
        # review allowance. Never take away an existing short-budget attempt.
        ordinary = limit
        if final and self.draft_limited:
            limit = max(limit, min(2 * limit, self.remaining - review_limit))
        turn, content = self._turn(messages, limit, "workflow drafting", enlarged=limit > ordinary, **options)
        if turn.truncated:
            self.draft_limited = turn.hit_limit
            raise IncompleteCompletion("The model reached its response limit during workflow drafting.")
        return content

    def structured(self, messages, schema, limit, phase):
        # A length stop below the requested cap may be a context limit. A larger
        # output allowance would not help. Never concatenate model prefixes.
        turn, content = self._turn(messages, limit, phase, grammar=compile_grammar(schema))
        if turn.hit_limit and not self.restarted and self.remaining > turn.limit:
            self.restarted = True
            turn, content = self._turn(messages, 2 * turn.limit, phase, retry=True,
                                       grammar=compile_grammar(schema))
        if turn.truncated:
            raise InferenceLimit(f"The model reached its response limit during {phase}.")
        return json.loads(content, object_pairs_hook=_decision_fields,
                          parse_float=_finite_number, parse_constant=_finite_number)

    def interpretation(self, messages, *, needs_scope):
        # Optional hints must leave room for the draft, its review, and any
        # missing control decision. Even a failed interpretation is charged.
        reserved = self.minimum * (2 + int(needs_scope))
        cap = min(360, self.remaining - reserved)
        if cap >= self.minimum:
            turn, content = self._turn(messages, cap, "operation interpretation")
            if not turn.truncated:
                return content
        return "Use the original request and the installed signatures."
