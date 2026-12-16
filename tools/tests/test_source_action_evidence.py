# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""An omitted failure action needs source evidence from the installed catalog."""
from unittest.mock import Mock
import unittest
import os
import json

from test_catalog_author import inputs
from staged_profile import StagedDialogue
from source_actions import requested_actions


class SourceActionEvidenceTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('FLOW_TEST_GGUF'), 'Native grammar check needs a local GGUF vocabulary')
    def test_source_decision_schemas_compile_with_the_native_decoder(self):
        from llama_cpp import Llama, LlamaGrammar, llama_cpp as native
        source = 'Deliver the result to observer.'
        ask = Mock(side_effect=[{'handler': source}, {'action': 'DELIVER'}])
        requested_actions(StagedDialogue(inputs()), source, ask)
        model = Llama(model_path=os.environ['FLOW_TEST_GGUF'], vocab_only=True, n_ctx=128, verbose=False)
        self.addCleanup(model.close)
        for call in ask.call_args_list:
            grammar = LlamaGrammar.from_json_schema(json.dumps(call.args[1]), verbose=False)
            sampler = native.llama_sampler_init_grammar(model._model.vocab, grammar._grammar.encode(), b'root')
            self.assertTrue(sampler)
            native.llama_sampler_free(sampler)

    def test_inventory_uses_original_source_and_defers_compound_work(self):
        dialogue = StagedDialogue(inputs())
        source = 'On failure deliver to amber.'
        ask = Mock(side_effect=[{'handler': source}, {'action': 'DELIVER'}])
        self.assertEqual({'DELIVER'}, requested_actions(dialogue, source, ask))
        self.assertEqual(set(), requested_actions(dialogue, 'Deliver and sample.', Mock(side_effect=[{'handler': 'Deliver and sample.'}, {'action': 'compound'}])))
        self.assertTrue(ask.call_args_list[0].args[0][-1]['content'] == source)

    def test_no_requested_work_and_malformed_or_out_of_catalog_replies(self):
        dialogue = StagedDialogue(inputs())
        self.assertEqual(set(), requested_actions(dialogue, 'Keep the run failed.', Mock(return_value={'handler': None})))
        for answer in ({'action': 'UNKNOWN'}, {'action': ['DELIVER']}, {'action': True},
                       {'action': 'none', 'extra': True}, {'actions': ['SAMPLE']}):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                requested_actions(dialogue, 'Keep the run failed.', Mock(side_effect=[{'handler': 'Keep the run failed.'}, answer]))

    def test_action_witness_must_be_copied_from_the_sentence_not_the_catalog(self):
        dialogue = StagedDialogue(inputs())
        source = 'Stop on failure.'
        with self.assertRaises(ValueError):
            requested_actions(dialogue, source, Mock(return_value={'handler': 'Deliver to someone'}))
        self.assertEqual(set(), requested_actions(dialogue, source, Mock(return_value={'handler': None})))

    def test_reused_action_evidence_is_revalidated_against_the_original_clause(self):
        dialogue = StagedDialogue(inputs())
        ask = Mock(return_value={'action': 'DELIVER'})
        self.assertEqual({'DELIVER'}, requested_actions(dialogue, 'On failure deliver to amber.', ask,
                                                        evidence='deliver to amber'))
        self.assertEqual(1, ask.call_count)
        ask.reset_mock()
        with self.assertRaises(ValueError):
            requested_actions(dialogue, 'Stop on failure.', ask, evidence='deliver to amber')
        ask.assert_not_called()
