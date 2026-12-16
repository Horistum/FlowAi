# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bind omitted failure work to an exact source phrase and an installed action."""
from operations_profile import GroundedArguments, clause_literal_schema, record


def failure_action_phrase(dialogue, source, ask):
    prompt = ('What extra action or recovery does this sentence direct AFTER an operation fails? '
              'Copy its exact wording. A mere instruction to stop, propagate the failure, or skip later tasks '
              'needs no handler; return null in that case. The failed operation already ran.')
    words = GroundedArguments({'request': {'userText': source, 'context': {}}, 'userAnswers': []})
    schema = record({'handler': {'oneOf': [{'type': 'null'}, clause_literal_schema(words)]}})
    answer = ask(dialogue.conversation(prompt, goal=source), schema, 80, 'failure-only action evidence')
    if not isinstance(answer, dict) or answer.keys() != {'handler'}:
        raise ValueError('Invalid source action evidence.')
    phrase = answer['handler']
    if phrase is not None:
        validate_phrase(source, phrase)
    return phrase


def validate_phrase(source, phrase):
    if not isinstance(phrase, str) or not 1 <= len(phrase) <= 2048:
        raise ValueError('Invalid source action evidence.')
    words = GroundedArguments({'request': {'userText': source, 'context': {}}, 'userAnswers': []})
    words.resolve({'quote': phrase})


def requested_actions(dialogue, source, ask, *, evidence=None):
    phrase = failure_action_phrase(dialogue, source, ask) if evidence is None else evidence
    if phrase is None:
        return set()
    validate_phrase(source, phrase)
    catalog = {name: entry['description'] for name, entry in dialogue.capabilities.items()}
    prompt = ('Select the single executable action explicitly requested by this sentence. Ignore conditions, '
              'prohibitions, background and the final workflow outcome. Choose none when no action is requested, '
              'and compound when it requests several different actions.')
    focus = ('Sentence: ' + phrase + '\nCatalog:\n' +
             '\n'.join(name + ': ' + description for name, description in catalog.items()))
    options = [*catalog, 'none', 'compound']
    answer = ask(dialogue.conversation(prompt, goal=focus), record({'action': {'enum': options}}),
                 32, 'source action evidence')
    if (not isinstance(answer, dict) or answer.keys() != {'action'} or
            not isinstance(answer['action'], str) or answer['action'] not in options):
        raise ValueError('Invalid source action inventory.')
    return {answer['action']} if answer['action'] in catalog else set()
