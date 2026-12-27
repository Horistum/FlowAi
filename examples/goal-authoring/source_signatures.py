# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Match complete source operands against installed, public action signatures."""
from collections import Counter
import re

from operations_profile import quoted_ranges
from source_words import tokens
from staged_profile import SourceLiteral


_FIELD = re.compile(r"[A-Za-z_]\w*")
_LITERAL = re.compile(r"[\w./:@~-]+")


def signature_parts(text):
    """Split only at whitespace outside data. Preserve punctuation inside a single operand."""
    words = tokens(text, operands=True)
    if words and words[-1].key in {".", ";"}:
        words = words[:-1]
    if not words:
        return []
    start = words[0].start
    fields = []
    for left, right in zip(words, words[1:]):
        if left.end < right.start:
            fields.append(text[start:left.end])
            start = right.start
    fields.append(text[start:words[-1].end])
    return fields


def result_candidates(dialogue):
    """Offer a unique public result contract without requiring a tool name in a data value.

    An installed producer can refine the portable operation's output even when
    its inputs are identical. This supplies a candidate, never a selection.
    """
    available = Counter(choice.selector["capability"] for choice in dialogue.choices.values()
                        if choice.selector.get("uses"))
    for label, choice in dialogue.choices.items():
        capability = choice.selector["capability"]
        uses = choice.selector.get("uses")
        portable = dialogue.choices.get(capability)
        if (not uses or available[capability] != 1 or portable is None
                or set(choice.required) != set(portable.required) or choice.fields.keys() != portable.fields.keys()
                or dialogue.capabilities[capability].get("loweringStrategy") != "standard"):
            continue
        action = dialogue.actions[uses]
        public = set(action.get("requiredOutputs", ())) - set(action.get("sensitiveOutputs", ()))
        if public & action["outputs"].keys():
            yield label


def _literal(raw):
    if _LITERAL.fullmatch(raw):
        if raw.endswith(".") and raw.rsplit("/", 1)[-1] not in (".", ".."):
            # A trailing punctuation run on an ordinary name is ambiguous.
            # Quoting makes the exact value explicit.
            return None
        return raw
    if (1, len(raw) - 1) in quoted_ranges(raw) and "\\" not in raw:
        return raw[1:-1]
    return None


def signature_options(dialogue, verb, operands, *, protocol=None):
    """Only explicit names or a complete protocol signature can identify a verb."""
    if not operands or not re.fullmatch(r"[\w.-]+", verb):
        return {}
    named = {}
    for operand in operands:
        key, sep, raw = operand.partition("=")
        value = _literal(raw)
        if not (sep and _FIELD.fullmatch(key) and value is not None):
            break
        if key in named:
            raise ValueError("Repeated input in one instruction.")
        named[key] = value
    unary = _literal(operands[0]) if len(operands) == 1 else None
    options = {}
    for label, choice in dialogue.choices.items():
        uses = choice.selector.get("uses")
        if not uses or ("." in verb and uses != verb):
            continue
        matched = verb.casefold() in (uses.casefold(), uses.rpartition(".")[2].casefold())
        if matched and len(named) == len(operands):
            values = named
        elif unary is not None:
            values = protocol(verb, unary, choice.fields) if protocol else None
            if values is None and matched and len(choice.required) == 1:
                values = {choice.required[0]: unary}
        else:
            continue
        if not values or not set(choice.required) <= values.keys() <= choice.fields.keys():
            continue
        args = {k: SourceLiteral(v) for k, v in values.items()}
        try:
            for field, argument in args.items():
                dialogue.argument_value(choice, field, argument)
        except ValueError:
            continue
        options[label] = args
    return options


def declared_bindings(dialogue, clauses):
    """Corroborate an ordinary outline only when every clause declares all its inputs.

    An unlabelled word could be a condition or another command. Outside a
    delimited control arm require either explicit assignments or a quoted value.
    """
    # Context can describe an installation. It cannot change inputs the
    # author supplied inline. Corrections in follow-up answers still require
    # the conversation-aware binding path.
    if not dialogue.actions or dialogue.inputs["userAnswers"]:
        return {}
    owners = Counter(binding["uses"].casefold() for binding in dialogue.inputs["moduleBindings"])
    declarations = {}
    for key, text in clauses.items():
        parts = signature_parts(text)
        if len(parts) < 2:
            return {}
        verb, *operands = parts
        if verb not in dialogue.actions or "." not in verb:
            return {}
        if not all("=" in value or quoted_ranges(value) for value in operands):
            return {}
        options = signature_options(dialogue, verb, operands)
        if len(options) != 1 or owners[verb.casefold()] != 1:
            raise ValueError("A declared action needs one unambiguous installed signature.")
        (label, arguments), = options.items()
        capability = dialogue.choices[label].selector["capability"]
        if dialogue.capabilities[capability].get("loweringStrategy") != "standard":
            return {}
        declarations[key] = label, arguments
    return declarations
