# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Bind source-backed per-record arguments without confusing constants and row fields."""
import json

from anchored_arguments import clause_literal_schema
from operations_profile import GroundedArguments, record
from source_value_facts import source_clauses


def field_expression(dialogue, field, instruction, columns, source, arm, ask):
    """Bind one input's value kind before exposing constants or record columns."""
    if arm not in {'normal', 'failure'}:
        raise ValueError('Unknown record execution path.')
    outcome = 'The operation for this record succeeded.' if arm == 'normal' else 'The operation for this record failed.'
    kinds = ['constant', 'record field', 'composition', 'unresolved']
    prompt = ("Classify the value requested for the input '" + field + "': constant, record field, or composition. "
              "Classify only this input, not the entire operation. Performing work for each record does not "
              "make every input vary. Choose unresolved if the instruction does not identify its value.")
    reply = ask(dialogue.conversation(prompt, goal=instruction), record({'kind': {'enum': kinds}}),
                32, 'record input value kind')
    if (not isinstance(reply, dict) or reply.keys() != {'kind'} or
            not isinstance(reply['kind'], str) or reply['kind'] not in kinds[:-1]):
        raise ValueError('The source does not resolve a record input value.')
    kind = reply['kind']
    literal = clause_literal_schema(source)
    if kind == 'constant':
        prompt = ('Copy only the exact fixed value prescribed for the ' + field + ' input. Exclude instruction wording. '
                  'Use the value required for the actual execution path.')
        answer = ask(dialogue.conversation(prompt, goal=instruction + '\nExecution path: ' + outcome), record({'value': literal}),
                     100, 'fixed record input')
        if not isinstance(answer, dict) or answer.keys() != {'value'} or not isinstance(answer['value'], str):
            raise ValueError('Invalid fixed record input.')
        source.resolve({'quote': answer['value']})
        return [{'quote': answer['value']}]
    if kind == 'record field':
        prompt = ('Which current-record column supplies the ' + field + ' input? Available columns: ' + json.dumps(columns))
        answer = ask(dialogue.conversation(prompt, goal=instruction), record({'column': {'enum': columns}}),
                     32, 'varying record input')
        if (not isinstance(answer, dict) or answer.keys() != {'column'} or
                not isinstance(answer['column'], str) or answer['column'] not in columns):
            raise ValueError('Invalid record input column.')
        return [{'column': answer['column']}]
    prompt = ('Count the operands of the input emitted on the given execution path. Count only requested record-column values '
              'and literal words separately, excluding instruction wording and column labels. '
              'Alternative outcomes provide one selected fragment, not one per alternative. Count a '
              'quoted string as one fragment; count unquoted literal words individually. Available columns are choices, '
              'not all requested values. Exclude operands belonging only to another execution path. Return counts only.')
    focus = ('Instruction: ' + instruction + '\nExecution path: ' + outcome + '\nInput: ' + field +
             '\nAvailable columns: ' + ', '.join(columns))
    counts = ask(dialogue.conversation(prompt, goal=focus),
                 record({key: {'enum': list(range(9))} for key in ('columns', 'literals')}),
                 40, 'record expression shape')
    if (not isinstance(counts, dict) or counts.keys() != {'columns', 'literals'} or
            any(type(value) is not int or not 0 <= value <= 8 for value in counts.values()) or
            not 2 <= sum(counts.values()) <= 8):
        raise ValueError('A composed input requires two to eight source operands.')
    kinds = {**{('column' if counts['columns'] == 1 else f'column{i}'): 'column'
                for i in range(1, counts['columns'] + 1)},
             **{('literal' if counts['literals'] == 1 else f'literal{i}'): 'quote'
                for i in range(1, counts['literals'] + 1)}}
    schema = record({key: {'enum': columns if kind == 'column' else sorted(source.atoms)} for key, kind in kinds.items()})
    prompt = ('Complete the requested input value for the given execution path. Choose only text '
              'explicitly prescribed by the instruction.')
    focus = ('Instruction: ' + instruction + '\nExecution path: ' + outcome +
             '\nWhich record ' + ('column' if counts['columns'] == 1 else 'columns') + ' and literal ' +
             ('word' if counts['literals'] == 1 else 'words') + ' form the ' + field + '?'
             '\nAvailable columns: ' + ', '.join(columns))
    answer = ask(dialogue.conversation(prompt, goal=focus), schema, 32 + 24 * len(kinds), 'record expression operands')
    if (not isinstance(answer, dict) or answer.keys() != kinds.keys() or
            any(not isinstance(value, str) for value in answer.values())):
        raise ValueError('Invalid record expression operands.')
    parts = []
    for key, kind in kinds.items():
        value = answer[key]
        if kind == 'column':
            if value not in columns:
                raise ValueError('Unknown record expression column.')
        else:
            if value not in source.atoms:
                raise ValueError('Unknown literal operand for a record expression.')
            source.resolve({'quote': value})
        parts.append({kind: value})
    items = {f'part{i}': part for i, part in enumerate(parts, 1)}
    positions = list(range(1, len(parts) + 1))
    prompt = ('Number these input parts in the order required by the original instruction, starting at 1. '
              'Use each position exactly once. Input: ' + field + '; parts: ' + json.dumps(items, ensure_ascii=False))
    order = ask(dialogue.conversation(prompt, goal=instruction), record({key: {'enum': positions} for key in items}),
                32 + 12 * len(items), 'record expression order')
    if (not isinstance(order, dict) or order.keys() != items.keys() or
            any(type(position) is not int for position in order.values()) or set(order.values()) != set(positions)):
        raise ValueError('Invalid ordering of record expression parts.')
    return [items[key] for key in sorted(items, key=order.__getitem__)]


def retain_common_sources(dialogue, clauses, anchors, previous, ask):
    """Recover an omitted common input only after checking its source's outcome scope."""
    recovered = dict(anchors)
    for field, clause in anchors.items():
        if clause != 'absent' or field not in previous:
            continue
        prior_clause = previous[field]
        if prior_clause not in clauses:
            raise ValueError('A previous input source is no longer available.')
        focus = ('Instruction: ' + clauses[prior_clause] + '\nQuestion: Does this instruction supply the ' +
                 field + ' input on BOTH successful and failed outcomes? A text value indicating an outcome '
                 'does not itself restrict when the input is supplied.')
        reply = ask(dialogue.conversation('Answer the question using only the supplied instruction.', goal=focus),
                    record({'shared': {'type': 'boolean'}}), 24, 'common record input scope')
        if not isinstance(reply, dict) or reply.keys() != {'shared'} or type(reply['shared']) is not bool:
            raise ValueError('Invalid source decision about shared input scope.')
        if reply['shared']:
            recovered[field] = prior_clause
    return recovered


def portable_arguments(draft, action, arm, columns, ask, *, evidence_cache=None):
    choice = draft.choices[action]
    if not choice.fields:
        return {}
    clauses = source_clauses(draft.dialogue)
    cache = evidence_cache if evidence_cache is not None else {}
    if action not in cache:
        questions = {}
        category = draft.dialogue.capabilities[choice.selector['capability']].get('category')
        for field in choice.fields:
            if field in choice.required:
                continue
            role = draft.display_roles.get((action, field))
            if role == 'notificationBody':
                questions[field] = ('Does this instruction prescribe any text or data values for the notification BODY? '
                                    'The subject and recipient are separate inputs.')
            elif role == 'notificationSubject':
                questions[field] = 'Does this instruction prescribe notification SUBJECT content?'
            elif role == 'approvalWording':
                questions[field] = ('Does this instruction prescribe custom approval wording? Asking for approval '
                                    'does not itself prescribe display text.')
            elif category == 'communication' and field == 'channel' and 'to' in choice.fields:
                questions[field] = ('Does the instruction explicitly tell us HOW TO SEND the notification (such as email, chat or webhook)? '
                                    'The receiver and the interfaces used for other work do not specify how to deliver the notification.')
            elif category == 'communication' and field == 'target' and 'to' in choice.fields:
                questions[field] = 'Does this instruction specify a distinct notification TARGET beyond the recipient?'
        fields = set(choice.fields)
        for field, question in questions.items():
            focus = 'Instruction: ' + ' '.join(clauses.values()) + '\nQuestion: ' + question
            reply = ask(draft.dialogue.conversation('Answer the question using only the supplied instruction.', goal=focus),
                        record({'specified': {'type': 'boolean'}}), 24, 'record input presence')
            if not isinstance(reply, dict) or reply.keys() != {'specified'} or type(reply['specified']) is not bool:
                raise ValueError('Invalid source decision about a record input.')
            if not reply['specified']:
                fields.remove(field)
        cache[action] = {'fields': fields, 'clauses': {}}
    evidence = cache[action]
    fields = [field for field in choice.fields if field in evidence['fields']]
    if not fields:
        return {}
    prompt = ("Identify the exact clause that supplies EACH input of this operation on its " +
              ("success" if arm == "normal" else "failure") + " path. Use absent for every unrequested field. "
              "Common settings and per-record reporting apply on both paths unless the source restricts them. "
              "Prefer a path-specific instruction when supplied; otherwise use the common instruction. "
              "Operation: " + choice.row())
    anchors = ask(draft.dialogue.conversation(prompt, goal=json.dumps(clauses, ensure_ascii=False)),
                  record({field: {'enum': [*clauses, 'absent']} for field in fields}),
                  32 + 12 * len(fields), 'per-record input evidence')
    if (not isinstance(anchors, dict) or anchors.keys() != set(fields) or
            any(not isinstance(value, str) or value not in {*clauses, 'absent'} for value in anchors.values())):
        raise ValueError('Invalid source evidence for record operation inputs.')
    anchors = retain_common_sources(draft.dialogue, clauses, anchors, evidence['clauses'], ask)
    if any(anchors[field] == 'absent' for field in choice.required):
        raise ValueError('The record operation is missing source evidence for a required input.')
    values = {}
    for field, clause in anchors.items():
        if clause == 'absent':
            continue
        source = GroundedArguments({'request': {'userText': clauses[clause], 'context':
            draft.dialogue.inputs['request']['context']}, 'userAnswers': draft.dialogue.inputs['userAnswers']})
        values[field] = field_expression(draft.dialogue, field, clauses[clause], columns, source, arm, ask)
    if not set(choice.required) <= values.keys():
        raise ValueError("The record operation is missing a required argument.")
    evidence['clauses'].update({field: clause for field, clause in anchors.items() if clause != 'absent'})
    return values
