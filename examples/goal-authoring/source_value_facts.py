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
