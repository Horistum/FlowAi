# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""The goal authoring protocol supports a decision before a compilable proposal exists."""
import re

from .contracts import keys, require

LEGACY_VERSION = "goal-dialogue/1"
VERSION = "goal-dialogue/2"
INSTRUCTIONS = """Draft the whole workflow from the original request, supplied context and user answers.
Represent a future approval, failure, output or retry in the plan. Its runtime outcome is not a missing authoring input.
Preserve resource names, produced values, dependency order, failure behavior and exclusions.
If a necessary design decision is genuinely missing, ask a specific question in the user's language
with {"kind":"clarify","questions":[{"question":"..."}]}. Ask each unanswered decision once.
If the available contracts cannot express the goal, return {"kind":"cannot-plan","reason":"..."}.
Explain the concrete missing capability or conflicting constraint in the user's language.
When all decisions are known, return the complete proposal described below.
Previously answered questions and the original request are authoritative inputs to that proposal."""
IDENTIFIER = r"[a-z][a-z0-9-]{0,63}"
MAX_QUESTIONS = 32


def output_schema(proposal, version):
    def record(fields):
        return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
    text = {"type": "string", "pattern": r"\S", "maxLength": 1000}
    if version == LEGACY_VERSION:
        question = record({"id": {"type": "string", "pattern": "^" + IDENTIFIER + "$"}, "question": text})
    else:
        question = record({"question": text})
        # Old providers may still attach a local label. Only the host assigns answer keys.
        question["properties"]["id"] = {"type": "string", "maxLength": 64}
    return {"$defs": proposal["$defs"], "oneOf": [
        {k: v for k, v in proposal.items() if k != "$defs"},
        record({"kind": {"const": "clarify"}, "questions": {"type": "array", "items": question,
                                                             "minItems": 1, "maxItems": MAX_QUESTIONS}}),
        record({"kind": {"const": "cannot-plan"}, "reason": text})]}


def read_questions(reply, version, answers):
    keys(reply, ("kind", "questions"))
    questions = reply["questions"]
    require(reply["kind"] == "clarify" and isinstance(questions, list) and 0 < len(questions) <= MAX_QUESTIONS,
            "Invalid clarification request")
    outstanding = []
    answered = {a["question"].strip() for a in answers if "question" in a}
    seen = set()
    for index, question in enumerate(questions, 1):
        keys(question, ("question",), ("id",))
        text = question["question"]
        require(isinstance(text, str) and text.strip() and len(text) <= 1000,
                "Clarification question must contain 1 to 1000 characters and include non-whitespace text")
        if version == LEGACY_VERSION:
            label = question.get("id")
            require(isinstance(label, str) and re.fullmatch(IDENTIFIER, label) and label not in seen,
                    "Invalid or duplicate clarification ID")
            seen.add(label)
            outstanding.append(question)
        else:
            require("id" not in question or isinstance(question["id"], str) and len(question["id"]) <= 64,
                    "Invalid optional clarification label")
            # Exact wording preserves distinctions between case-sensitive resources and branches.
            if text.strip() not in answered:
                outstanding.append({"id": f"decision-{index}", "question": text})
                answered.add(text.strip())
    return outstanding


def read_limitation(reply):
    keys(reply, ("kind", "reason"))
    require(reply["kind"] == "cannot-plan", "Unknown goal dialogue reply")
    reason = reply["reason"]
    require(isinstance(reason, str) and reason.strip() and len(reason) <= 1000,
            "Cannot-plan reason must contain 1 to 1000 characters and include non-whitespace text")
    return reply["reason"]


def without_request_echo(questions, user_text):
    goal = " ".join(user_text.split())
    return [item for item in questions if " ".join(item["question"].split()) != goal]


def scope_questions(questions, turn):
    # A stale answer cannot satisfy a later question with the same provider ID.
    return [{**item, "id": f"{turn}:{item['id']}"} for item in questions]


def answered_questions(pending, answers):
    by_id = {item["id"]: item["question"] for item in pending}
    return [{**item, "question": by_id[item["id"]]} for item in answers]
