"""Ground copied values before using model-generated role descriptions as fallible extraction context."""
import json

from operations_profile import GroundedArguments, record
from staged_profile import ClauseSelection


def source_value_facts(dialogue, ask):
    clauses = {**ClauseSelection(dialogue).clauses,
               **{f'answer{i}': row['answer'] for i, row in enumerate(dialogue.inputs['userAnswers'], 1)}}
    sources = {key: GroundedArguments({'request': {'userText': text, 'context': {}}, 'userAnswers': []})
               for key, text in clauses.items()}
    schema = record({key: {'type': 'array', 'maxItems': 16, 'items': record({
        'value': {'enum': sorted(source.atoms)}, 'role': {'type': 'string'}})} for key, source in sources.items()})
    prompt = ('For EACH source clause identify its concrete data values. Copy each exact value first, then '
              'describe its role in that statement in at most eight words. Distinguish sources from '
              'destinations and common settings from individual record identities. Return an empty array '
              'for a clause without concrete values. Never infer new identifiers or treat a field label as '
              'an object name. The original clauses are the only evidence.')
    reply = ask(dialogue.conversation(prompt, goal=json.dumps(clauses, ensure_ascii=False)), schema,
                min(1000, 32 + 90 * len(clauses)), 'source value roles')
    if not isinstance(reply, dict) or reply.keys() != clauses.keys():
        raise ValueError('Incomplete source value inventory.')
    for key, values in reply.items():
        if not isinstance(values, list) or len(values) > 16:
            raise ValueError('Invalid source value inventory.')
        source = sources[key]
        for value in values:
            if (not isinstance(value, dict) or value.keys() != {'value', 'role'} or
                    any(not isinstance(value[field], str) or not 1 <= len(value[field]) <= 256 for field in value)):
                raise ValueError('Invalid source value description.')
            source.resolve({'quote': value['value']})
    return reply


def review_relationships(dialogue, facts, record_values, ask):
    """Resolve directional roles in isolated clauses before retrying a confused record table."""
    clauses = {**ClauseSelection(dialogue).clauses,
               **{f'answer{i}': row['answer'] for i, row in enumerate(dialogue.inputs['userAnswers'], 1)}}
    reviewed = {key: [dict(item) for item in values] for key, values in facts.items()}
    for key, values in reviewed.items():
        candidates = sorted({item['value'] for item in values} - set(record_values))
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
        if not reply['stated'] or reply['source'] == reply['destination']:
            continue
        for item in values:
            for role in ('source', 'destination'):
                if item['value'] == reply[role]:
                    item['role'] = role + ' of the relationship explicitly stated in this clause'
    return reviewed
