"""Runtime descriptions cannot erase quoted constants or invent out-of-scope producers."""
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'examples/goal-authoring'))
from anchored_arguments import bind_described_results
from operations_profile import GroundedArguments


class DescribedResultTests(unittest.TestCase):
    def fixture(self, text):
        source = GroundedArguments({'request': {'userText': text, 'context': {}}, 'userAnswers': []})
        choice = SimpleNamespace(selector={'capability': 'CONSUME'}, required=['destination'],
                                 fields=dict.fromkeys(['destination', 'content', 'label', 'environment', 'selector'], 'any'))
        slot = SimpleNamespace(choice=choice, evidence=text, sources={'s1': 'any'})
        plan = SimpleNamespace(sources=lambda *_: ['s1'], slots={'s1': SimpleNamespace(
            evidence='Collect the record.', choice=SimpleNamespace(selector={'capability': 'COLLECT'})), 's2': slot})
        dialogue = SimpleNamespace(arguments=source, capabilities={'CONSUME': {}},
                                   conversation=lambda prompt, goal: [{'role': 'user', 'content': goal}])
        return SimpleNamespace(dialogue=dialogue), plan, slot, source

    def test_only_described_values_are_rebound_and_fixed_identifiers_remain_unchanged(self):
        draft, plan, slot, source = self.fixture('Send the result from this run to queue-7 with label "night shift".')
        args = {'destination': {'quote': 'queue-7'}, 'content': {'quote': 'the result from this run'},
                'label': {'quote': 'night shift'}}
        ask = Mock(side_effect=[{'role': 'data', 'consumers': ['s2']}, {'field': 'content'}, {'content': {'kind': 'result', 'value': 's1'}}])
        bind_described_results(draft, plan, slot, args, source, ask, slot_key='s2')
        self.assertEqual({'from': 's1'}, args['content'])
        self.assertEqual({'quote': 'night shift'}, args['label'])
        self.assertEqual({'quote': 'queue-7'}, args['destination'])
        self.assertEqual({'content'}, ask.call_args.args[1]['properties'].keys())

    def test_fixed_multiword_values_can_stay_literal_and_invalid_references_are_atomic(self):
        draft, plan, slot, source = self.fixture('Send fresh data to night shift.')
        original = {'destination': {'quote': 'night shift'}, 'content': {'quote': 'fresh data'}}
        keep = {key: {'kind': 'literal', 'value': value['quote']} for key, value in original.items()}
        args = dict(original)
        bind_described_results(draft, plan, slot, args, source,
                               Mock(side_effect=[{'role': 'data', 'consumers': ['s2']}, {'field': 'destination'},
                                                 {'role': 'data', 'consumers': ['s2']}, {'field': 'content'}, keep]), slot_key='s2')
        self.assertEqual(original, args)
        for replies in ([{'role': 'control'}], [{'role': 'data', 'consumers': ['s2']}, {'field': 'unknown'}],
                        [{'role': 'data', 'consumers': ['s2']}, {'field': 'destination'},
                         {'role': 'data', 'consumers': ['s2']}, {'field': 'content'},
                         {**keep, 'content': {'kind': 'result', 'value': 'future'}}],
                        [{'role': 'data', 'consumers': ['s2']}, {'field': 'destination'},
                         {'role': 'data', 'consumers': ['s2']}, {'field': 'content'}, {'destination': keep['destination']}]):
            args = dict(original)
            with self.assertRaises(ValueError):
                bind_described_results(draft, plan, slot, args, source, Mock(side_effect=replies), slot_key='s2')
            self.assertEqual(original, args)

    def test_unrequested_roles_and_duplicate_descriptions_are_removed_without_losing_existing_data(self):
        draft, plan, slot, source = self.fixture('After approval send the collected record to queue-7.')
        args = {'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'},
                'environment': {'quote': 'After approval'}, 'selector': {'quote': 'the collected record'}}
        ask = Mock(side_effect=[{'role': 'control'}, {'role': 'data', 'consumers': ['s2']}, {'field': 'content'}])
        bind_described_results(draft, plan, slot, args, source, ask, slot_key='s2')
        self.assertEqual({'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'}}, args)
        self.assertIn('Already assigned', ask.call_args.args[0][-1]['content'])

    def test_compound_instruction_keeps_each_consumers_data_and_rejects_unknown_owners_atomically(self):
        text = 'After approval send the result from this run to queue-7 and inspect the same result.'
        draft, plan, slot, source = self.fixture(text)
        plan.slots['s0'] = SimpleNamespace(evidence=text, choice=SimpleNamespace(selector={'capability': 'INSPECT'}))
        original = {'destination': {'quote': 'queue-7'}, 'content': {'quote': 'the result from this run'},
                    'environment': {'quote': 'After approval'}}
        args = dict(original)
        answers = [{'consumer': 'shared'}, {'consumers': ['s0', 's2']}, {'field': 'content'}, {'consumer': 'control'},
                   {'content': {'kind': 'result', 'value': 's1'}}]
        bind_described_results(draft, plan, slot, args, source, Mock(side_effect=answers), slot_key='s2')
        self.assertEqual({'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'}}, args)
        args = dict(original)
        with self.assertRaises(ValueError):
            bind_described_results(draft, plan, slot, args, source,
                                   Mock(return_value={'consumer': 'future'}), slot_key='s2')
        self.assertEqual(original, args)
