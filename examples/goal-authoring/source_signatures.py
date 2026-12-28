# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Match complete source operands against installed, public action signatures."""
from collections import Counter

from control_evidence import qualified
from operations_profile import public_outputs, quoted_ranges
from source_words import tokens, unassigned, word_form
from staged_profile import SourceLiteral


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


def installed_mentions(dialogue):
    """Hints can expose a candidate, never create work or supply any of its inputs."""
    request = dialogue.inputs["request"]
    # A system description can mention a module. Local aliases and arbitrary
    # context values are data, just like paths, quoted operands and assignments.
    systems = request.get("context", {}).get("knownSystems", {})
    descriptions = (v for v in systems.values() if isinstance(v, str)) if isinstance(systems, dict) else ()
    words, actions = set(), set()
    for text in [request["userText"], *(answer["answer"] for answer in dialogue.inputs["userAnswers"]),
                 *descriptions]:
        for _, word in unassigned(tokens(text)):
            if not word.opaque:
                words.add(word.key)
            elif (selector := word.text.partition("(")[0]) in dialogue.actions:
                actions.add(selector)
    semantic_names = {name.casefold() for name in dialogue.capabilities}
    for name, choice in dialogue.choices.items():
        uses = choice.selector.get("uses")
        if uses:
            terms = {uses.partition(".")[0].casefold(), choice.selector["systemType"].casefold()} - semantic_names
            if uses in actions or not terms.isdisjoint(words):
                yield name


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
                or dialogue.capabilities[capability].get("loweringStrategy") == "approval-gate"):
            continue
        if public_outputs(dialogue.actions[uses], required=True):
            yield label


def _literal(raw):
    if word_form(raw, separators="_./:@~-", digits=True):
        if raw.endswith(".") and raw.rsplit("/", 1)[-1] not in (".", ".."):
            # A trailing punctuation run on an ordinary name is ambiguous.
            # Quoting makes the exact value explicit.
            return None
        return raw
    if (1, len(raw) - 1) in quoted_ranges(raw) and "\\" not in raw:
        return raw[1:-1]
    return None


def _installed(dialogue, verb):
    """An unqualified name belongs to the installed inventory, never to a resource."""
    if not word_form(verb, separators="_.-", digits=True) or "." not in verb and qualified(verb):
        return []
    if "." in verb:
        return [verb] if verb in dialogue.actions else []
    return [uses for uses in dialogue.actions if uses.rpartition(".")[2].casefold() == verb.casefold()]


def _arguments(operands):
    """A complete set of assignments or a single literal, without guessing positions."""
    named = {}
    for operand in operands:
        key, sep, raw = operand.partition("=")
        value = _literal(raw)
        if not (sep and key.isidentifier() and value is not None):
            return {}, _literal(operand) if len(operands) == 1 else None
        if key in named:
            raise ValueError("Repeated input in one instruction.")
        named[key] = value
    return named, None


def installed_instruction(dialogue, text, *, protocol=None):
    """Return one corroborated binding for a complete command, or defer to prose review.

    Ordinary prose requires an explicit assignment or a quoted operand. A
    delimited control arm may also contain a bare operand or protocol call.
    No model may resolve competing owners by catalog order or field type.
    """
    parts = signature_parts(text)
    if len(parts) < 2:
        return None
    verb, *operands = parts
    names = _installed(dialogue, verb)
    if protocol is None and (not names or not all("=" in v or quoted_ranges(v) for v in operands)):
        return None
    if len(names) > 1:
        raise ValueError("Qualify the action with its installed module.")
    named, unary = _arguments(operands)
    if names and "." not in verb:
        # A portable name with the same operands is not a request for a
        # particular implementation. Leave this choice to the general reader.
        for capability in dialogue.capabilities:
            portable = dialogue.choices.get(capability)
            if portable is None or capability.casefold() != verb.casefold():
                continue
            if ((unary is not None and len(portable.required) == 1) or
                    (named and set(portable.required) <= named.keys() <= portable.fields.keys())):
                return None
    options = {}
    for label, choice in dialogue.choices.items():
        uses = choice.selector.get("uses")
        if not uses or ("." in verb and uses != verb):
            continue
        values = named if uses in names else None
        if unary is not None:
            if uses in names and len(choice.required) == 1:
                values = {choice.required[0]: unary}
            alternate = protocol(verb, unary, choice.fields) if protocol else None
            if alternate and ((names and uses not in names) or (values and values != alternate)):
                raise ValueError("The operation conflicts with a protocol command. Qualify its name.")
            values = values or alternate
        if not values or not set(choice.required) <= values.keys() <= choice.fields.keys():
            continue
        args = {k: SourceLiteral(v) for k, v in values.items()}
        try:
            for field, argument in args.items():
                dialogue.argument_value(choice, field, argument)
        except ValueError:
            continue
        options[label] = args
    if len(options) != 1:
        raise ValueError("A declared action needs one unambiguous installed signature.")
    (label, arguments), = options.items()
    selector = dialogue.choices[label].selector
    owners = Counter(binding["uses"].casefold() for binding in dialogue.inputs["moduleBindings"])
    if owners[selector["uses"].casefold()] != 1:
        raise ValueError("A declared action needs one unambiguous installed owner.")
    # The installed signature owns the binding. A separate human decision
    # cannot be replaced by an action, even when its operands happen to fit.
    if dialogue.capabilities[selector["capability"]].get("loweringStrategy") == "approval-gate":
        return None
    return label, arguments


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
    declarations = {}
    for key, text in clauses.items():
        instruction = installed_instruction(dialogue, text)
        if instruction is None:
            return {}
        declarations[key] = instruction
    return declarations
