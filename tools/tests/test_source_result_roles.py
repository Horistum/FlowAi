# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Result role review removes unsolicited duplicates and preserves explicitly shared data."""
from copy import deepcopy
import unittest
from unittest.mock import Mock

import test_described_result_bindings as fixtures
from source_result_roles import review_literal_roles, review_result_roles


class ResultRoleTests(unittest.TestCase):
    def fixture(self):
        return fixtures.DescribedResultTests().fixture('Send the collected value to queue-7 as content and label.')

    def test_single_consumer_and_explicit_shared_inputs(self):
        draft, plan, slot, _ = self.fixture()
        original = {'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'}, 'label': {'from': 's1'},
                    'environment': {'from': 's1'}}
        for answers, expected in (([{'input': 'content'}], {'content'}),
                                  ([{'input': 'shared'}, {'inputs': ['content', 'label']}], {'content', 'label'}),
                                  ([{'input': 'unused'}], set())):
            args = deepcopy(original)
            review_result_roles(draft.dialogue, plan, slot, args, Mock(side_effect=answers))
            self.assertEqual({'destination', *expected}, args.keys())
            self.assertEqual(original['destination'], args['destination'])

    def test_invalid_or_required_role_removal_is_atomic(self):
        draft, plan, slot, _ = self.fixture()
        original = {'destination': {'from': 's1'}, 'content': {'from': 's1'}}
        for answers in ([{'input': 'content'}], [{'input': 'unknown'}], [{'input': []}],
                        [{'input': 'shared'}, {'inputs': ['destination', 'destination']}],
                        [{'input': 'shared'}, {'inputs': ['destination', 'future']}]):
            args = deepcopy(original)
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                review_result_roles(draft.dialogue, plan, slot, args, Mock(side_effect=answers))
            self.assertEqual(original, args)

    def test_distinct_references_do_not_trigger_a_duplicate_review(self):
        draft, plan, slot, _ = self.fixture()
        args = {'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'}, 'label': {'from': 's0'}}
        ask = Mock()
        review_result_roles(draft.dialogue, plan, slot, args, ask)
        ask.assert_not_called()

    def test_repeated_names_keep_their_actual_input_instead_of_a_result_or_optional_filters(self):
        draft, _, slot, _ = self.fixture()
        original = {'destination': {'quote': 'queue-7'}, 'content': {'from': 's1'},
                    'selector': {'quote': 'named-record'}, 'environment': {'quote': 'named-record'}}
        args = deepcopy(original)
        review_literal_roles(draft.dialogue, slot, args, Mock(return_value={'input': 'content'}))
        self.assertEqual({'destination': {'quote': 'queue-7'}, 'content': {'quote': 'named-record'}}, args)
        args = deepcopy(original)
        with self.assertRaises(ValueError):
            review_literal_roles(draft.dialogue, slot, args, Mock(return_value={'input': 'destination'}))
        self.assertEqual(original, args)

    def test_shared_literal_roles_and_required_fields_remain_source_bound(self):
        draft, _, slot, _ = self.fixture()
        original = {'destination': {'quote': 'same-name'}, 'content': {'quote': 'same-name'},
                    'selector': {'quote': 'same-name'}}
        args = deepcopy(original)
        review_literal_roles(draft.dialogue, slot, args,
                             Mock(side_effect=[{'input': 'shared'}, {'inputs': ['destination', 'content']}]))
        self.assertEqual({'destination': {'quote': 'same-name'}, 'content': {'quote': 'same-name'}}, args)
        args = deepcopy(original)
        with self.assertRaises(ValueError):
            review_literal_roles(draft.dialogue, slot, args, Mock(return_value={'input': 'content'}))
        self.assertEqual(original, args)
