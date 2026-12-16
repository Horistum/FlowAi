# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Copy source data and resolve directional roles before repairing a confused record table."""
import json

from operations_profile import GroundedArguments, record
from staged_profile import ClauseSelection


def source_clauses(dialogue):
    return {**ClauseSelection(dialogue).clauses,
            **{f'answer{i}': row['answer'] for i, row in enumerate(dialogue.inputs['userAnswers'], 1)}}


def source_value_facts(dialogue, ask, *, keys=None):
    clauses = source_clauses(dialogue)
    if keys is not None:
        clauses = {k: v for k, v in clauses.items() if k in keys}
    sources = {key: GroundedArguments({'request': {'userText': text, 'context': {}}, 'userAnswers': []})
               for key, text in clauses.items()}
    schema = record({key: {'type': 'array', 'maxItems': 16, 'items': {'enum': sorted(source.atoms)}}
                     for key, source in sources.items()})
    prompt = ('For each source clause copy only its literal DATA VALUES: object identifiers, names, addresses, '
              'quantities or prescribed display text. Omit control words, action names, field labels, HTTP '
              'methods and conditions. Return an empty array when the clause has no literal data arguments. '
              'Never infer values not written in that clause.')
    reply = ask(dialogue.conversation(prompt, goal=json.dumps(clauses, ensure_ascii=False)), schema,
                min(800, 32 + 60 * len(clauses)), 'source data values')
    if not isinstance(reply, dict) or reply.keys() != clauses.keys():
        raise ValueError('Incomplete source value inventory.')
    for key, values in reply.items():
        if not isinstance(values, list) or len(values) > 16:
            raise ValueError('Invalid source value inventory.')
        for value in values:
            if not isinstance(value, str) or not 1 <= len(value) <= 256:
                raise ValueError('Invalid copied source value.')
            sources[key].resolve({'quote': value})
    return reply


def review_relationships(dialogue, facts, record_values, ask):
    """Resolve directional roles in isolated clauses, without treating their wording as new data."""
    clauses = source_clauses(dialogue)
    relationships = {}
    for key, values in facts.items():
        candidates = sorted(set(values) - set(record_values))
        if len(candidates) < 2:
            continue
        endpoint = {'enum': candidates}
        schema = record({'source': endpoint, 'destination': endpoint, 'stated': {'type': 'boolean'}})
        prompt = ('Identify the direction of the relationship stated in this sentence. Copy the exact source '
                  'and destination identifiers. Then state whether the sentence actually asserts this '
                  'direction. Do not infer any additional entity.')
        reply = ask(dialogue.conversation(prompt, goal=clauses[key]), schema, 72, 'source relationship')
        if (not isinstance(reply, dict) or reply.keys() != {'source', 'destination', 'stated'} or
                type(reply['stated']) is not bool or
                any(not isinstance(reply[field], str) or reply[field] not in candidates
                    for field in ('source', 'destination'))):
            raise ValueError('Invalid source relationship evidence.')
        if reply['stated'] and reply['source'] != reply['destination']:
            relationships[key] = {role: reply[role] for role in ('source', 'destination')}
    return relationships


def review_common_endpoints(dialogue, routes, rows, fields, ask):
    """A repeated, correctly spelled destination can still be the wrong operand for an action on the source."""
    common = {k: rows[0][k] for k in fields if all(row[k] == rows[0][k] for row in rows)}
    if not common:
        return {}
    clauses = {key: text for key, text in source_clauses(dialogue).items()
               if not any(route.path in text for route in routes.values())}
    atoms = {key: GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []}).atoms
             for key, text in clauses.items()}
    named = {w.casefold() for words in atoms.values() for w in words}
    common = {k: v for k, v in common.items() if k.casefold() in named}
    relevant = {key for key, words in atoms.items() if words.intersection(common.values())}
    if not relevant:
        return {}
    facts = source_value_facts(dialogue, ask, keys=relevant)
    # A proposed endpoint is also evidence for the direction check if the literal occurs
    # in the same clause. It cannot supply the other endpoint or establish a relationship.
    for key in facts:
        facts[key] = sorted(set(facts[key]) | atoms[key].intersection(common.values()))
    # Do not let a proposed common value hide one endpoint or bias the question about record ownership.
    records = [{k: v for k, v in row.items() if k not in common} for row in rows]
    relationships = review_relationships(dialogue, facts, {v for row in records for v in row.values()}, ask)
    reviewed = {}
    for field, literal in common.items():
        candidates = {key: pair for key, pair in relationships.items() if literal in pair.values()}
        if not candidates:
            continue
        if len({(pair["source"], pair["destination"]) for pair in candidates.values()}) > 1:
            raise ValueError("Multiple source relationships compete for a shared input.")
        reviewed.update(bind_relationship_fields(dialogue, routes, [field], candidates, ask, records=records))
    return reviewed


def bind_relationship_fields(dialogue, routes, fields, relationships, ask, *, records):
    """Select an input's role separately from dereferencing its copied literal value."""
    if not relationships:
        return {}
    clauses = source_clauses(dialogue)
    instructions = {key: text for key, text in clauses.items()
                    if not any(route.path in text for route in routes.values())}
    # A directional relationship cannot replace an unrelated record identity.
    # Only source clauses naming the declared field can establish this bounded role binding.
    mentions = {key: {word.casefold() for word in GroundedArguments({
        'request': {'userText': text, 'context': {}}, 'userAnswers': []}).atoms}
        for key, text in instructions.items()}
    field_instructions = {field: {key: text for key, text in instructions.items() if field.casefold() in mentions[key]}
                          for field in fields}
    field_instructions = {field: sources for field, sources in field_instructions.items() if sources}
    if not field_instructions:
        return {}
    common = {}
    record_ids = {f'record{i}': row for i, row in enumerate(records, 1)}
    for key, values in relationships.items():
        prompt = ('Which source records does the statement govern? Resolve its subject using the original '
                  'request. List every applicable record once. Use an empty list when the scope is unclear. '
                  'A statement about one record does not apply to its neighbours.')
        focus = ('Original request: ' + dialogue.inputs['request']['userText'] +
                 '\nStatement: ' + clauses[key] + '\nSource records: ' + json.dumps(record_ids, ensure_ascii=False))
        schema = record({'records': {'type': 'array', 'maxItems': len(record_ids), 'items': {'enum': list(record_ids)}}})
        answer = ask(dialogue.conversation(prompt, goal=focus), schema, 24 + 12 * len(record_ids),
                     'relationship record scope')
        if (not isinstance(answer, dict) or answer.keys() != {'records'} or
                not isinstance(answer['records'], list) or len(answer['records']) > len(record_ids) or
                any(not isinstance(item, str) or item not in record_ids for item in answer['records']) or
                len(set(answer['records'])) != len(answer['records'])):
            raise ValueError('Invalid record scope for a source relationship.')
        if set(answer['records']) == record_ids.keys():
            common[key] = values
    if not common:
        return {}
    resolved = {}
    for field, instructions in field_instructions.items():
        source = ' '.join(instructions.values())
        prompt = ('Identify the role of the object affected by the requested action: source or destination '
                  "of the stated relationship. Choose unrelated if the relationship describes a different object.")
        if len(common) == 1:
            relation, = common
            focus = ('Relationship: ' + clauses[relation] + '\nRequested action: ' +
                     source + '\nObject: ' + field)
            schema = record({'role': {'enum': ['source', 'destination', 'unrelated']}})
        else:
            relation = None
            focus = json.dumps({'relationships': {key: clauses[key] for key in common},
                                'requestedAction': source, 'object': field}, ensure_ascii=False)
            schema = record({'relationship': {'enum': list(common)}, 'role': {'enum': ['source', 'destination', 'unrelated']}})
        answer = ask(dialogue.conversation(prompt, goal=focus), schema, 64, 'path input relationship role')
        if (not isinstance(answer, dict) or answer.keys() != schema['properties'].keys() or
                not isinstance(answer.get('role'), str) or answer['role'] not in ('source', 'destination', 'unrelated')):
            raise ValueError('Invalid source relationship role for a path field.')
        if relation is None:
            relation = answer['relationship']
            if not isinstance(relation, str) or relation not in common:
                raise ValueError('Unknown source relationship for a path field.')
        if answer['role'] != 'unrelated':
            resolved[field] = common[relation][answer['role']]
    return resolved
