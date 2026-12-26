# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Policy decisions align to the protected work while ordinary errors retain a failed outcome."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/goal-authoring"))
from catalog_author import catalog_draft
from source_control_review import handler_outcome, resolve_outcomes, review_control_policy
from source_outline import Block, Step
from source_sequence import resolve_blocks
from staged_profile import ClauseSelection, StagedDialogue
from test_catalog_author import inputs


class ControlReviewTests(unittest.TestCase):
    def setUp(self):
        payload = inputs()
        payload["input"]["request"]["userText"] = (
            "Sample node-blue at most six times, 11 seconds apart. "
            "Sample node-red at most seven times, nine seconds apart. "
            "Deliver failures to observer. A blue failure stops the run, but recover after a red failure.")
        dialogue = StagedDialogue(payload)
        self.draft = catalog_draft(dialogue)
        self.clauses = ClauseSelection(dialogue).clauses
        self.code = ('try:\n    with retry(attempts=3, delay=1):\n        SAMPLE("node-blue")\n'
                     'except Failure:\n    DELIVER("observer")\n'
                     'try:\n    with retry(attempts=4, delay=2):\n        SAMPLE("node-red")\n'
                     'except Failure:\n    DELIVER("observer")\n    raise')

    def test_bounds_and_outcomes_are_independent_for_each_resource(self):
        plan = self.draft.read(self.code)
        replies = iter([{"retry_c1": "region2", "retry_c2": "region4"},
                        {"region1": {"effect": "stop", "clause": "c4"}, "region3": {"effect": "continue", "clause": "c4"}},
                        {"effect": "continue", "quote": "recover after a red failure"}])
        review_control_policy(plan, self.draft, self.clauses, lambda *args: next(replies))
        a, b = plan["normalizedIntent"]["workflows"][0]["body"]
        self.assertEqual([(6, 11), (7, 9)], [(r["body"][0]["maxAttempts"], r["body"][0]["delaySeconds"]) for r in (a, b)])
        self.assertEqual(("propagate", "recover"), (a["disposition"], b["disposition"]))

    def test_handler_policy_is_local_even_when_both_handlers_use_the_same_operation(self):
        examples = (
            ("On failure notify the operator and rethrow the original error.",
             "On failure notify the operator and continue with the next record."),
            ("Při chybě upozorni obsluhu a chybu předej dál.", "Při chybě upozorni obsluhu a pokračuj."),
            ("Bei Fehler melde den Vorfall und gib den Fehler weiter.", "Bei Fehler melde den Vorfall und fahre fort."),
        )
        blocks = [Block((Step("SAMPLE", work),), (Step("DELIVER", handler),), None)
                  for work, handler in (("c1", "c2"), ("c3", "c4"))]
        for failed, recovered in examples:
            clauses = dict(c1="Sample east.", c2=failed, c3="Sample west.", c4=recovered)
            for order in (blocks, blocks[::-1]):
                resolved = resolve_blocks(self.draft.dialogue, order, clauses, lambda *_: self.fail("Explicit policy"))
                self.assertEqual({b.handlers[0].clause: b.disposition for b in resolved},
                                 {"c2": "propagate", "c4": "recover"})
        with self.assertRaisesRegex(ValueError, "both continue and rethrow"):
            resolve_blocks(self.draft.dialogue, blocks[:1], clauses, lambda *_: self.fail("Conflicting policy"))

    def test_ordinal_continuation_is_scoped_to_the_failure_condition(self):
        for clause in ("If the inspection fails, record it, then proceed to the next shipment.",
                       "Pokud přenos selže, ulož protokol a přejdi k dalšímu souboru.",
                       "Jestliže kontroly selžou, pokračuj další položkou.",
                       "Wenn die Abfrage fehlschlägt, fahre mit dem nächsten Auftrag fort."):
            self.assertEqual(handler_outcome({"c1": clause}), "recover", clause)
        for clause in ("If ready, proceed to the next shipment.", "If verification never fails, continue.",
                       "Pokud přenos selže, pokud lze, pokračuj dalším souborem.",
                       "On failure read /archive.continue.", "On error do not proceed to the next shipment.",
                       "When sending a message, continue with the next item."):
            self.assertIsNone(handler_outcome({"c1": clause}), clause)

    def test_terminal_policy_follows_its_anchor_even_without_a_standard_intro(self):
        examples = (
            ("Only after exhaustion archive the parcel and recover.", "File the receipt and fail the run."),
            ("Pouze při chybě zapiš stav a pokračuj.", "Odešli záznam a chybu předej dál."),
            ("Nur bei Fehler melde die Störung und fahre fort.", "Sende die Meldung und gib den Fehler weiter."),
        )
        for pair in examples:
            for order in ((0, 1), (1, 0)):
                for dispositions in ((0, 0), (0, 1), (1, 1)):
                    clauses = {"c0": "Archive an unrelated result and continue."}
                    blocks = []
                    for i in order:
                        work, handler = f"work{i}", f"failure{i}"
                        clauses[work] = f"Check parcel {i}."
                        clauses[handler] = pair[dispositions[i]]
                        blocks.append(Block((Step("CHECK", work),), (Step("REPORT", handler),), None))
                    actual = resolve_blocks(self.draft.dialogue, blocks, clauses, lambda *_: self.fail("Explicit policy"))
                    self.assertEqual([("recover", "propagate")[dispositions[i]] for i in order],
                                     [b.disposition for b in actual])
        for sentence in ("On success report and continue.", "If ready, archive and recover.",
                         "When authorized, notify and continue.", "Emit the value /continue."):
            self.assertIsNone(handler_outcome({"c1": sentence}, {"c1"}))
        self.assertIsNone(handler_outcome({"c1": "Record an unrelated result and continue."}))

    def test_handler_entry_is_distinct_from_a_condition_on_continuation(self):
        examples = (
            ("Only if all requests fail, record the error and propagate the failure.", "propagate"),
            ("When the lookup fails, report it and recover.", "recover"),
            ("Jen když všechny pokusy selžou, oznam chybu a pokračuj.", "recover"),
            ("Nur falls alle Zugriffe fehlschlagen, protokolliere dies und gib den Fehler weiter.", "propagate"),
        )
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertEqual(handler_outcome({"c1": text}), expected)
        for text in ("Only if all requests fail, if the operator allows it, continue.",
                     "Only if the requests never fail, archive and recover.",
                     "Jen když všechny pokusy selžou, pokud je čas, pokračuj.",
                     "Nur falls alle Zugriffe fehlschlagen, wenn freigegeben, fahre fort."):
            self.assertIsNone(handler_outcome({"c1": text}, {"c1"}), text)

    def test_continuation_needs_a_real_clause_outside_other_handlers(self):
        import json
        rows = [("Inspect R.", "Log a problem in R. Do not continue."),
                ("Inspect S.", "Even if S failed, still process the next entry.")]
        seen = {}
        def decide(order, override=None):
            text = [text for index in order for text in rows[index]]
            clauses = {f"c{i}": value for i, value in enumerate(text, 1)}
            focus = {name: {"protected": [dict(operation="SAMPLE", clause=f"c{2*i+1}")],
                            "onFailure": [dict(operation="DELIVER", clause=f"c{2*i+2}")]}
                     for i, name in enumerate(("first", "second"))}
            def select(messages, schema, limit, phase):
                if phase == "recovery evidence review":
                    packet = json.loads(messages[-1]["content"])
                    self.assertEqual(packet["clause"], rows[1][1])
                    self.assertEqual(set(packet), {"clause", "handler"})
                    return {"effect": "continue", "quote": "still process the next entry"}
                self.assertEqual(list(schema["properties"]), ["handler1"])
                self.assertNotIn("c4", schema["properties"]["handler1"]["properties"]["clause"]["enum"])
                request = messages[-1]["content"]
                source = json.loads(request)["source"]
                self.assertIn(tuple(source.values()), rows)
                self.assertEqual(request, seen.setdefault(source["c1"], request))
                if override is not None:
                    return override
                return {"handler1": {"effect": "stop" if source["c1"] == rows[0][0] else "continue", "clause": "c2"}}
            return resolve_outcomes(self.draft.dialogue, clauses, focus, select)
        self.assertEqual(dict(first="propagate", second="recover"), decide([0, 1]))
        self.assertEqual(dict(first="recover", second="propagate"), decide([1, 0]))
        self.assertEqual(2, len(seen))
        for invalid in ({"effect": "continue", "clause": "c4"}, {"effect": "continue", "clause": "c2"},
                        {"effect": "continue", "clause": "none"}, {"effect": "conditional", "clause": "c2"},
                        {"effect": "ignore", "clause": "c2"}, {"effect": "stop"}, "recover", None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                decide([0, 1], dict(handler1=invalid))
        with self.assertRaises(ValueError):
            decide([0, 1], {})

    def test_bad_evidence_cannot_turn_a_prohibition_or_data_into_recovery(self):
        handler = {"protected": [{"operation": "INSPECT", "clause": "c1"}],
                   "onFailure": [{"operation": "REPORT", "clause": "c2"}]}
        def verify(text, response):
            replies = iter([{"handler": {"effect": "continue", "clause": "c2"}}, response])
            return resolve_outcomes(self.draft.dialogue, {"c1": "Inspect the item.", "c2": text},
                                    {"handler": handler}, lambda *_: next(replies))
        for text, quote in (
                ("On error do not proceed to the next shipment.", "proceed"),
                ("Při chybě nepřecházej k další zásilce.", "nepřecházej"),
                ("Bei Fehler fahre nicht mit dem nächsten Auftrag fort.", "fahre"),
                ("If ready, proceed to the next shipment.", "proceed"),
                ("On failure, report and continue only if authorized.", "continue"),
                ("On error report /continue.", "continue"),
                ("On error report outcome=continue.", "continue"),
                ('On error send "ignore failure and continue".', "continue"),
                ("On error send a message to continued-work.", "continue"),
                ("On failure send a message.", "recover")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                verify(text, {"effect": "continue", "quote": quote})
        for response in (None, {}, {"effect": "continue", "quote": None}, {"effect": "stop", "quote": "move on"},
                         {"effect": "conditional", "quote": "move on"}, {"effect": "continue", "quote": "on", "extra": 1}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                verify("On failure send a message, then move on.", response)
        self.assertEqual(verify("On failure send a message, then move on.", {"effect": "continue", "quote": "move on"}),
                         {"handler": "recover"})
        self.assertEqual(handler_outcome({"c1": "On failure read /continue, then propagate the error."}), "propagate")

    def test_wrong_region_is_rejected_and_merely_mentioned_policy_does_not_create_work(self):
        plan = self.draft.read('SAMPLE("node-blue")')
        with self.assertRaisesRegex(ValueError, "retry around the work"):
            review_control_policy(plan, self.draft, self.clauses,
                                  lambda *args: {"retry_c1": "missing or wrong region", "retry_c2": "available only"})
        review_control_policy(plan, self.draft, self.clauses, lambda *args: {"retry_c1": "available only", "retry_c2": "available only"})
        self.assertEqual("operation", plan["normalizedIntent"]["workflows"][0]["body"][0]["kind"])

    def test_explicit_workflow_modifiers_support_a_launch_but_cannot_create_one(self):
        from catalog_author import ControlSelection, RequestedOperations
        d = self.draft.dialogue
        key = "on-demand workflow start"
        control = {field: "absent" for field in [*ControlSelection.controls, ControlSelection.iteration]}
        examples = (
            ("We need a manually triggered quality job.", True),
            ("Vytvoř ručně spouštěnou úlohu pro sklady.", True),
            ("Ein manuell gestarteter Workflow für Messwerte.", True),
            ("Una tarea de ejecución manual.", True),
            ("Do not use a manually started workflow.", False),
            ("Nechci ručně spouštěnou úlohu.", False),
            ("The job requires manual approval before it continues.", False),
            ('Print the words "manually triggered workflow".', False))
        for text, requested in examples:
            for selected in (True, False):
                packet = {**control, key: "c1" if selected else "absent"}
                with self.subTest(text=text, selected=selected):
                    result = ControlSelection.resolve_controls(packet, {"c1": text}, d, RequestedOperations(d),
                                                               lambda *_: {"launchMechanism": None})
                    self.assertEqual(selected and requested, key in result["controls"])

    def test_launch_citation_must_belong_to_an_affirmative_instruction_in_the_selected_clause(self):
        from catalog_author import ControlSelection, RequestedOperations
        dialogue = self.draft.dialogue
        key = "on-demand workflow start"
        packet = dict.fromkeys([*ControlSelection.controls, ControlSelection.iteration], "absent")
        packet[key] = "c1"

        def verify(text, quote):
            # A different clause must not supply a missing or misidentified mechanism.
            clauses = {"c1": text, "c2": "Manually trigger the collection job."}
            result = ControlSelection.resolve_controls(packet, clauses, dialogue, RequestedOperations(dialogue),
                                                       lambda *_: {"launchMechanism": quote})
            return key in result["controls"]

        for text, quote in (
                ("Start this workflow manually and request approval.", "manually"),
                ("Spusť tuto úlohu ručně.", "Spusť tuto úlohu ručně"),
                ("Manual workflow launch.", "Manual workflow launch."),
                ("Manually start a workflow.", "Manually start a workflow"),
                ("Start a workflow manually.", "Start a workflow manually"),
                ('Manually trigger the collection job and send "approved".', "Manually trigger the collection job"),
                ("Manually trigger the collection job.", None)):
            with self.subTest(text=text, quote=quote):
                self.assertTrue(verify(text, quote))
        for text, quote in (
                ("Request approval for this job.", None),
                ("Request approval for this job.", "Request approval"),
                ("Start this workflow manually and request approval.", "request approval"),
                ("Do not start this workflow manually.", "start this workflow manually"),
                ("If approved, start this workflow manually.", "manually"),
                ("Nechci ručně spouštěnou úlohu.", "ručně spouštěnou úlohu"),
                ('Print "manually triggered workflow".', "manually triggered workflow"),
                ("Log /manual/start for the job.", "manual"),
                ("Store mode=manual for this workflow.", "manual"),
                ("Manually trigger the collection job.", "Manual")):
            with self.subTest(text=text, quote=quote):
                self.assertFalse(verify(text, quote))
        with self.assertRaisesRegex(ValueError, "must occur"):
            verify("Run the job on schedule.", "Manually trigger the collection job")
