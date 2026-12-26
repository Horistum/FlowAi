# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Independent evidence for repeated portable declarations, before placement."""
from copy import deepcopy
from dataclasses import replace
import json
from random import Random
from unittest import TestCase
from unittest.mock import Mock

import test_catalog_author as catalog
from catalog_diagnostics import Decision, observe_catalog
from record_integrity import occurrences
from source_census import retry_declarations
from source_occurrences import reconcile_occurrences


def fixture(text, *, operation="SAMPLE", verb="Sample", fields=("resource",)):
    payload = catalog.inputs()
    payload["input"]["request"]["userText"] = text
    entry = payload["input"]["capabilityCatalog"][0]
    entry.update(capability=operation, description=verb, requiredParams=list(fields))
    return catalog.catalog_draft(catalog.StagedDialogue(payload))


def calls(draft, sketch):
    return list(occurrences(draft.read(sketch)["normalizedIntent"]))


def retry(statement):
    return "with retry(attempts=2, delay=1):\n    " + statement + "\n"


class SourceCensusTests(TestCase):
    def setUp(self):
        self.command = "Sample cell-41 at most 5 times, 7 seconds apart."
        self.statement = 'SAMPLE("cell-41")'
        self.draft = fixture(self.command)
        self.group = calls(self.draft, retry(self.statement) + self.statement)

    def test_inventory_is_independent_of_attempt_counts_copy_count_and_previous_draft(self):
        random = Random(489105)
        templates = (("Inspect", "at most {} times, {} seconds apart"),
                     ("Zkontroluj", "maximálně {} pokusů, s odstupem {} sekund"),
                     ("Prüfe", "höchstens {} Versuche, {} Sekunden Abstand"))
        for index in range(48):
            verb, template = templates[index % len(templates)]
            label = f"X{random.getrandbits(52):X}"
            resource = f"cell-{random.getrandbits(44):x}"
            statement = f'{label}("{resource}")'
            reader = Mock(return_value={"c2": "other", "c1": "declare"})
            for copies, bound in ((2, 4), (3, 10), (6, 90)):
                text = f"{verb} {resource} {template.format(bound, bound + 11)}. Deliver target-18."
                draft = fixture(text, operation=label, verb=verb)
                group = calls(draft, retry(statement) * copies)
                original = deepcopy(group)
                draft.dialogue.inputs.update(previousResponse={"draft": f"private-{index}"},
                                             compilerFeedback={"attempts": copies})
                with self.subTest(case=index, copies=copies):
                    self.assertEqual(("c1",), retry_declarations(draft.dialogue, group, reader))
                    self.assertEqual(original, group)
            self.assertEqual(3, reader.call_count)
            self.assertEqual(reader.call_args_list[0], reader.call_args_list[1])
            self.assertEqual(reader.call_args_list[0], reader.call_args_list[2])
            messages, schema, budget, phase = reader.call_args.args
            self.assertEqual("source declaration census", phase)
            self.assertEqual(["c1", "c2"], schema["required"])
            self.assertLessEqual(budget, 64)
            self.assertNotIn("private-", str(messages))
            focused = json.loads(messages[-1]["content"])
            self.assertEqual({"c1": {"instruction": f"{verb} {resource}", "retry": True},
                              "c2": {"instruction": "Deliver target-18.", "retry": False}}, focused["clauses"])

    def test_one_separate_policy_must_be_confirmed_and_cannot_bridge_other_work(self):
        draft = fixture("Sample cell-41. Try up to 5 attempts, 4 seconds apart. Deliver west-3.")
        votes = {"c1": "declare", "c2": "policy", "c3": "other"}
        self.assertEqual(("c1",), retry_declarations(draft.dialogue, self.group, Mock(return_value=votes)))
        for unsupported in (dict(votes, c2="declare"), dict(votes, c2="other"),
                            dict(votes, c3="policy"), dict(votes, c1="unclear")):
            self.assertIsNone(retry_declarations(draft.dialogue, self.group, Mock(return_value=unsupported)))
        for source in ("Sample cell-41. Deliver west-3. Try up to 5 attempts, 4 seconds apart.",
                       self.command + " Retry at most 3 attempts, 6 seconds apart.",
                       "Try up to 5 attempts, 4 seconds apart. Sample cell-41."):
            reader = Mock()
            self.assertIsNone(retry_declarations(fixture(source).dialogue, self.group, reader))
            reader.assert_not_called()

    def test_independent_declarations_require_complete_ordered_source_and_control_matches(self):
        draft = fixture(self.command + " Sample cell-41.")
        reader = Mock(return_value={"c1": "declare", "c2": "declare"})
        self.assertEqual(("c1", "c2"), retry_declarations(draft.dialogue, self.group, reader))
        under = Mock(return_value={"c1": "declare", "c2": "other"})
        self.assertIsNone(retry_declarations(draft.dialogue, self.group, under))
        for sketch in (self.statement + "\n" + retry(self.statement), retry(self.statement) * 2,
                       retry(self.statement) + self.statement + "\n" + self.statement):
            self.assertIsNone(retry_declarations(draft.dialogue, calls(draft, sketch), reader))
        reader.assert_called_once()
        extra = fixture(self.command + " Sample cell-41. Sample cell-41.")
        self.assertIsNone(retry_declarations(extra.dialogue, self.group, Mock(return_value={
            "c1": "declare", "c2": "declare", "c3": "declare"})))

    def test_implausible_declarations_cannot_be_authorized_by_the_model(self):
        for source in ("Never sample cell-41", "Don't sample cell-41", "Example: sample cell-41", "On failure sample cell-41",
                       "If needed sample cell-41", "Sample cell-41 and deliver cell-42",
                       "Sample cell-41 then sample it", "Sample cell-41 twice", "Sample each cell-41",
                       "Sample cell-41 & send it", "Sample cell-41 sample it", "Check then sample cell-41",
                       "The manual mentions sampling cell-41", "A background task sampled cell-41",
                       "Sample cell-41 on failure", "Sample cell-41 across records", "cell-41 sample",
                       "Sample cell-41 or cell-42", "Sample cell-41, cell-42", "Sample cell-41 cell-41",
                       "Sample cell-41 cell-42", 'Display "sample cell-41"', "Sample cell-410",
                       "Sample other/cell-41", "Sample cell-41/shard", "cell-41"):
            draft = fixture(source + " up to 3 attempts, 4 seconds apart.")
            reader = Mock(return_value={"c1": "declare"})
            with self.subTest(source=source):
                self.assertIsNone(retry_declarations(draft.dialogue, self.group, reader))
                reader.assert_not_called()
        for suffix in (" Repeat it.", " Run it again.", " Do not sample cell-41.",
                       " Try up to 4 attempts.", " On failure sample cell-41."):
            reader = Mock(return_value={"c1": "declare", "c2": "other"})
            self.assertIsNone(retry_declarations(fixture(self.command + suffix).dialogue, self.group, reader))
            reader.assert_not_called()

    def test_control_words_in_identifiers_are_data_but_never_hide_a_negation_in_prose(self):
        for name in ("repeat-7", "never-21", "release/when", "part-then-2"):
            text = self.command.replace("cell-41", name)
            draft = fixture(text)
            group = calls(draft, retry(f'SAMPLE("{name}")') * 2)
            reader = Mock(return_value={"c1": "declare"})
            with self.subTest(name=name):
                self.assertEqual(("c1",), retry_declarations(draft.dialogue, group, reader))
                self.assertIsNone(retry_declarations(fixture("Never " + text).dialogue, group, reader))
                reader.assert_called_once()

    def test_quoted_data_and_prose_have_different_boundaries(self):
        statement = 'SAMPLE("never repeat it")'
        quoted = fixture(self.command.replace("cell-41", '"never repeat it"'))
        group = calls(quoted, retry(statement) * 2)
        reader = Mock(return_value={"c1": "declare"})
        for request in ('Sample resource: "never repeat it"', 'Sample «never repeat it»'):
            draft = fixture(self.command.replace("Sample cell-41", request))
            self.assertEqual(("c1",), retry_declarations(draft.dialogue, group, reader))
        bare = fixture(self.command.replace("cell-41", "never repeat it"))
        self.assertIsNone(retry_declarations(bare.dialogue, group, reader))
        self.assertEqual(2, reader.call_count)

    def test_several_fields_need_explicit_labels_and_identity_without_swapping(self):
        def case(text):
            return fixture(text + " at most 4 times, 27 seconds apart.",
                           operation="TRANSFER", verb="Transfer", fields=("origin", "destination"))
        draft = case("Transfer origin site-5 destination site-7")
        group = calls(draft, retry('TRANSFER(origin="site-5", destination="site-7")') * 2)
        reader = Mock(return_value={"c1": "declare"})
        self.assertEqual(("c1",), retry_declarations(draft.dialogue, group, reader))
        for candidate in ("Transfer origin site-7 destination site-5", "Transfer site-5 site-7",
                          "Transfer origin site-5 destination site-70"):
            self.assertIsNone(retry_declarations(case(candidate).dialogue, group, reader))
        reader.assert_called_once()

    def test_census_cannot_cross_workflows_attempts_or_failure_arms(self):
        first, last = self.group
        reader = Mock(return_value={"c1": "declare"})
        for foreign in (replace(last, workflow=1), replace(last, attempts=((3,),)),
                        replace(last, scope=(("attempt", "onFailure"),)), replace(last, scope=(("branch", "then"),)),
                        replace(last, node=dict(last.node, capability="DELIVER")),
                        replace(last, node=dict(last.node, uses="operation.external")),
                        replace(last, node=dict(last.node, params={"resource": "cell-42"})), first):
            self.assertIsNone(retry_declarations(self.draft.dialogue, [first, foreign], reader))
        reader.assert_not_called()
        protected = ('try:\n    with retry(attempts=3, delay=1):\n        SAMPLE("cell-41")\n'
                     '    SAMPLE("cell-41")\nexcept Failure:\n    DELIVER("west-1")\n    raise')
        draft = fixture(self.command + " On failure deliver west-1.")
        ordinary = calls(draft, protected)[:2]
        self.assertEqual(("c1",), retry_declarations(draft.dialogue, ordinary,
                                                   Mock(return_value={"c1": "declare", "c2": "other"})))

    def test_incomplete_or_ambiguous_decisions_are_not_a_vote(self):
        for packet in (None, {}, {"c1": "unclear"}, {"c1": "other"}, {"c1": "policy"}, {"c1": True},
                       {"c1": "declare", "other": 1}, {"c1": ["declare"]}, [{"c1": "declare"}]):
            self.assertIsNone(retry_declarations(self.draft.dialogue, self.group, Mock(return_value=packet)))
        reader = Mock(side_effect=ValueError("inference unavailable"))
        with self.assertRaisesRegex(ValueError, "inference unavailable"):
            retry_declarations(self.draft.dialogue, self.group, reader)

    def test_unsupported_context_and_large_inventories_do_not_spend_a_turn(self):
        reader = Mock()
        self.assertIsNone(retry_declarations(fixture(self.command + " Deliver west-1." * 8).dialogue,
                                             self.group, reader))
        self.draft.dialogue.inputs["userAnswers"] = [{"answer": "different"}]
        self.assertIsNone(retry_declarations(self.draft.dialogue, self.group, reader))
        self.draft.dialogue.inputs["userAnswers"] = []
        self.draft.dialogue.arguments.context["/records"] = [{"item": "cell-41"}]
        self.assertIsNone(retry_declarations(self.draft.dialogue, self.group, reader))
        reader.assert_not_called()

    def test_complete_source_reading_corrects_uncertainty_before_final_alignment_and_review(self):
        # Exercise the real authoring path with a duplicate and two distinct
        # types of uncertainty. Every retained field and policy is reviewed.
        data = catalog.inputs()
        data["input"]["request"]["userText"] = self.command + " Deliver west-3."
        sketch = retry(self.statement) * 2 + 'DELIVER("west-3")'
        for votes, event in (([{"placement": "unclear"}], Decision.RETRY_COUNT_UNCLEAR),
                             ([{"placement": "independent operations"}, {"occurrences": "different or unclear"}],
                              Decision.RETRY_COUNT_CONFLICT),
                             ([{"placement": "independent operations"}, {"occurrences": "1"}],
                              Decision.RETRY_COUNT_CONFLICT)):
            replies = [dict(catalog.SCOPE, **{"bounded retry": "c1"}), {"ordinary": []}, sketch,
                       *votes, {"c1": "declare", "c2": "other"}, {"s1": "c1", "s3": "c2"},
                       {"resource": "cell-41"}, {"destination": "west-3", "content": None},
                       {"retry_c1": "region1"}, {"c1": "satisfied", "c2": "satisfied"}]
            model = catalog.Model([row if isinstance(row, str) else json.dumps(row) for row in replies])
            with self.subTest(votes=votes), observe_catalog() as trace:
                result, _, _ = catalog.CatalogAuthorTests().complete(model, 4096, data)
                repeated, delivery = result["normalizedIntent"]["workflows"][0]["body"]
                self.assertEqual((5, 7), (repeated["maxAttempts"], repeated["delaySeconds"]))
                self.assertEqual([{"resource": "cell-41"}], [item["params"] for item in repeated["body"]])
                self.assertEqual({"destination": "west-3"}, delivery["params"])
                self.assertEqual({event: 1, Decision.RETRY_RESOLVED: 1}, trace.events)
                self.assertIn("Candidate Intent:", model.calls[-1]["messages"][-1]["content"])

    def test_no_census_can_convert_an_explicit_multicall_conflict_into_a_singleton(self):
        independent = {"placement": "independent operations"}
        readers = []
        for frequency in ("2", "4", "0", "01", 1, True, None):
            proposal = self.draft.read(retry(self.statement) * 3)
            reader = Mock(side_effect=[independent, {"occurrences": frequency}])
            with self.subTest(count=frequency), self.assertRaisesRegex(ValueError, "independent source"):
                reconcile_occurrences(proposal, self.draft.dialogue, reader)
            self.assertEqual(2, reader.call_count)
            readers.append(reader.call_args.args)
        proposal = self.draft.read(retry(self.statement) * 5)
        reader = Mock(side_effect=[independent, {"occurrences": "5"}])
        self.assertIs(proposal, reconcile_occurrences(proposal, self.draft.dialogue, reader))
        self.assertTrue(all(request == reader.call_args.args for request in readers))

    def test_confirmed_census_never_licenses_a_change_to_placement_or_data_origin(self):
        draft = fixture(self.command + " Deliver west-3.")
        for sketch in (retry(self.statement) + 'DELIVER("west-3")\n' + retry(self.statement),
                       'v = ' + self.statement + '\n' + retry(self.statement) + 'DELIVER("west-3", content=v)'):
            proposal = draft.read(sketch)
            initial = deepcopy(proposal)
            reader = Mock(side_effect=[{"placement": "unclear"}, {"c1": "declare", "c2": "other"}])
            with self.subTest(sketch=sketch), self.assertRaisesRegex(ValueError, "retry placement"):
                reconcile_occurrences(proposal, draft.dialogue, reader)
            self.assertEqual(2, reader.call_count)
            self.assertEqual(initial, proposal)

    def test_positive_independent_declarations_can_only_retain_the_whole_group(self):
        draft = fixture(self.command + " Sample cell-41.")
        proposal = draft.read(retry(self.statement) + self.statement)
        reader = Mock(side_effect=[{"placement": "unclear"}, {"c1": "declare", "c2": "declare"}])
        self.assertIs(proposal, reconcile_occurrences(proposal, draft.dialogue, reader))
        reader = Mock(side_effect=[{"placement": "independent operations"}, {"occurrences": "1"},
                                   {"c1": "declare", "c2": "declare"}])
        with self.assertRaisesRegex(ValueError, "independent source"):
            reconcile_occurrences(proposal, draft.dialogue, reader)
