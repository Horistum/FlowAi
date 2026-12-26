# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Review copied names and produced values assigned to competing operation inputs."""
import json

from operations_profile import record
from source_identity import field_options


def source_inputs(dialogue, prompt, focus, fields, ask, kind):
    names, hint = field_options(fields, 'unused', 'shared')
    options = [*names, 'unused', 'shared']
    answer = ask(dialogue.conversation(prompt + hint, goal=json.dumps(focus, ensure_ascii=False)),
                 record({'input': {'enum': options}}), 32, 'competing ' + kind + ' input roles')
    if (not isinstance(answer, dict) or answer.keys() != {'input'} or
            not isinstance(answer['input'], str) or answer['input'] not in options):
        raise ValueError('Invalid source decision about a repeated input.')
    if answer['input'] != 'shared':
        return [names[answer['input']]] if answer['input'] in names else []
    prompt = ('List only the distinct inputs that the original instruction explicitly fills with '
              'this same value. An available field alone does not request an argument.')
    schema = record({'inputs': {'type': 'array', 'minItems': 2, 'maxItems': len(fields),
                                'items': {'enum': fields}}})
    answer = ask(dialogue.conversation(prompt, goal=json.dumps(focus, ensure_ascii=False)),
                 schema, 32 + 8 * len(fields), 'shared ' + kind + ' input roles')
    if (not isinstance(answer, dict) or answer.keys() != {'inputs'} or
            not isinstance(answer['inputs'], list) or not 2 <= len(answer['inputs']) <= len(fields) or
            any(not isinstance(field, str) or field not in fields for field in answer['inputs']) or
            len(set(answer['inputs'])) != len(answer['inputs'])):
        raise ValueError('Invalid shared source inputs.')
    return answer['inputs']


def review_result_roles(dialogue, plan, slot, arguments, ask):
    groups = {}
    for field, value in arguments.items():
        if isinstance(value, dict) and value.keys() == {'from'}:
            groups.setdefault(value['from'], []).append(field)
    proposed = {field: dict(value) for field, value in arguments.items()}
    for reference, fields in groups.items():
        if len(fields) < 2:
            continue
        producer = plan.slots[reference.partition('.')[0]]
        focus = {'instruction': slot.evidence, 'operation': slot.choice.selector,
                 'definition': dialogue.capabilities[slot.choice.selector['capability']].get('description', ''),
                 'producer': {'operation': producer.choice.selector, 'instruction': producer.evidence},
                 'result': reference, 'competingInputs': fields}
        prompt = ('Which input does the original instruction fill with this produced value? The candidate '
                  'repeated one result in several fields; those assignments are untrusted. Choose the direct '
                  'receiving input, unused if the source does not request this value, or shared only when the '
                  'instruction explicitly passes this same value to several distinct inputs. An identity '
                  'names the object being checked; a state describes what should be true about it.')
        selected = source_inputs(dialogue, prompt, focus, fields, ask, 'result')
        removed = set(fields) - set(selected)
        if removed.intersection(slot.choice.required):
            raise ValueError('A required input has no source-supported result binding.')
        for field in removed:
            proposed.pop(field, None)
    arguments.clear()
    arguments.update(proposed)


def review_literal_roles(dialogue, slot, arguments, ask):
    """Resolve a copied name repeated in competing fields, including a misassigned result."""
    groups = {}
    for field, value in arguments.items():
        if isinstance(value, dict) and value.keys() == {'quote'}:
            groups.setdefault(value['quote'], []).append(field)
    proposed = {field: dict(value) for field, value in arguments.items()}
    for literal, assigned in groups.items():
        if len(assigned) < 2:
            continue
        fields = list(slot.choice.fields)
        prompt = ('Which input does the original instruction fill with the supplied literal? The candidate '
                  'repeated this name in several fields; those assignments are untrusted. A named object '
                  'remains that literal even if an earlier operation produced data. Choose the direct '
                  'receiving input, unused if this value is not requested here, or shared only when the '
                  'source explicitly assigns the same name to multiple distinct inputs.')
        focus = {'instruction': slot.evidence, 'operation': slot.choice.selector,
                 'definition': dialogue.capabilities[slot.choice.selector['capability']].get('description', ''),
                 'literal': literal, 'availableInputs': fields, 'untrustedAssignments': arguments}
        selected = source_inputs(dialogue, prompt, focus, fields, ask, 'literal')
        for field in set(assigned) - set(selected):
            proposed.pop(field, None)
        for field in selected:
            previous = proposed.get(field)
            if previous and previous != {'quote': literal} and previous.keys() != {'from'}:
                raise ValueError('Distinct supplied values compete for one input.')
            proposed[field] = {'quote': literal}
    if not set(slot.choice.required) <= proposed.keys():
        raise ValueError('A required input has no source-supported literal binding.')
    arguments.clear()
    arguments.update(proposed)
