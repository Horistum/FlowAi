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
        choice = SimpleNamespace(selector={'capability': 'CONSUME'}, required=['destination'])
        slot = SimpleNamespace(choice=choice, evidence=text)
        plan = SimpleNamespace(sources=lambda *_: ['s1'], slots={'s1': SimpleNamespace(
            choice=SimpleNamespace(selector={'capability': 'COLLECT'}))})
        dialogue = SimpleNamespace(arguments=source, conversation=lambda prompt, goal: [{'role': 'user', 'content': goal}])
        return SimpleNamespace(dialogue=dialogue), plan, slot, source

    def test_only_described_values_are_rebound_and_fixed_identifiers_remain_unchanged(self):
        draft, plan, slot, source = self.fixture('Send the result from this run to queue-7 with label "night shift".')
        args = {'destination': {'quote': 'queue-7'}, 'content': {'quote': 'the result from this run'},
                'label': {'quote': 'night shift'}}
        ask = Mock(return_value={'content': {'kind': 'result', 'value': 's1'}})
        bind_described_results(draft, plan, slot, args, source, ask)
        self.assertEqual({'from': 's1'}, args['content'])
        self.assertEqual({'quote': 'night shift'}, args['label'])
        self.assertEqual({'quote': 'queue-7'}, args['destination'])
        self.assertEqual({'content'}, set(ask.call_args.args[1]['properties']))

    def test_fixed_multiword_values_can_stay_literal_and_invalid_references_are_atomic(self):
        draft, plan, slot, source = self.fixture('Send fresh data to night shift.')
        original = {'destination': {'quote': 'night shift'}, 'content': {'quote': 'fresh data'}}
        keep = {key: {'kind': 'literal', 'value': value['quote']} for key, value in original.items()}
        args = dict(original)
        bind_described_results(draft, plan, slot, args, source, Mock(return_value=keep))
        self.assertEqual(original, args)
        for invalid in ({'kind': 'result', 'value': 'future'}, {'kind': 'absent', 'value': ''}):
            args = dict(original)
            with self.assertRaises(ValueError):
                bind_described_results(draft, plan, slot, args, source, Mock(return_value={**keep, 'destination': invalid}))
            self.assertEqual(original, args)
