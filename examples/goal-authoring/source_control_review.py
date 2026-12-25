# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Align existing retry and failure regions with the original requested policy."""
import json
import re

from operations_profile import record
from source_identity import object_roles
from source_retry import inline_retry_operand


# A launch mechanism can be an adjective on the whole workflow, with no
# standalone command to extract. These phrases only corroborate a control
# already selected by the source reader. They never add a trigger on their own.
MANUAL_FORM = re.compile(
    r"\b(?:manual(?:ly)? (?:launch\w*|start\w*|trigger\w*|workflow|pipeline|run)|"
    r"on[- ]demand (?:workflow|pipeline|execution)|"
    r"(?:ručně|manuálně) (?:spoušt\w*|spušt\w*|startov\w*)|(?:ruční|manuální)\w* spuštění|"
    r"manuell\w* (?:gestartet\w*|ausgelöst\w*|start)|(?:ejecución|inicio|lanzamiento) manual)\b", re.I)
RUN_OBJECT = re.compile(r"\b(?:workflow\w*|pipeline\w*|job\w*|run|task|úloh\w*|běh\w*|tarea)\b", re.I)
QUALIFIER = re.compile(
    r"\b(?:not|no|never|without|avoid|except|unless|if|instead|disable\w*|"
    r"ne|nikdy|bez|nechci|nepouží\w*|nepovol\w*|zakáz\w*|zakaž\w*|pokud|místo|"
    r"nicht|kein\w*|ohne|statt|sin|nunca)\b", re.I)


def explicit_launch(sentence):
    if not RUN_OBJECT.search(sentence) or QUALIFIER.search(sentence):
        return False
    if any(char in sentence for char in '"“”„«»‘’' + "'" + chr(96)):
        return False
    return bool(MANUAL_FORM.search(sentence))


def walk(groups):
    for node in groups:
        yield node
        for field in ("body", "then", "otherwise", "onFailure"):
            yield from walk(node.get(field, ()))


def operations(group):
    return [{"capability": item["capability"], "inputs": item.get("params", {})}
            for item in walk(group) if item["kind"] == "operation"]


# Only an explicit, affirmative terminal instruction can settle a failure outcome.
OUTCOME = re.compile(
    r"(?:^|[.,;]\s+|\s+(?:and|a|und)\s+)(?:then |pak |potom |dann )?"
    r"(?:(?P<propagate>(?:propagate|rethrow) (?:(?:the|this) )?(?:original )?(?:failure|error)|"
    r"(?:keep|leave|mark) (?:the )?(?:overall )?(?:run|workflow|job|result) (?:as )?failed|"
    r"fail (?:the )?(?:run|workflow|job)|"
    r"(?:chybu předej dál|předej chybu dál|ukonči běh chybou|skonči chybou)|"
    r"(?:gib den fehler weiter|wirf den fehler erneut|brich mit fehler ab))|"
    r"(?P<recover>recover|continue(?: after handling)?|"
    r"(?:continue with|continue to|move on to|go on to|proceed to) the next [\w-]+|"
    r"pokračuj(?: (?:s )?další(?:m|mi)? [\w-]+)?|přejdi (?:k|na) další(?:mu|m)? [\w-]+|"
    r"fahre(?: mit (?:der|dem) nächsten [\w-]+)? fort))\s*\.?\s*$", re.I)


_DATA = re.compile(
    r'''(?<!\w)(?:"[^"\n]*"|'[^'\n]*'|\x60[^\x60\n]*\x60|«[^»\n]*»|„[^“\n]*“|“[^”\n]*”|‘[^’\n]*’)'''
    r"|(?<!\S)\S*[/=@]\S*?(?=[.,;]?(?:\s|$))")


def explicit_outcome(text):
    text = _DATA.sub("…", text)
    match = OUTCOME.search(text)
    if match and not re.search(r"\b(?:if|when|unless|except|pokud|jestliže|když|wenn|falls|nebo|or|oder|not|never|ne|nicht|kein\w*)\b",
                               text[:match.start()], re.I):
        return match.lastgroup
    return None


FAILURE = re.compile(r"\s*(?:(?:only|pouze|jen|nur)\s+)?"
                     r"(?:on (?:error|failure|exhaustion)|after exhaustion|při chybě|po vyčerpání pokusů|"
                     r"bei fehler(?:n)?)\b[,:]?\s*", re.I)
FAILED_CONDITION = re.compile(
    r"\s*(?:(?:only|pouze|jen|nur)\s+)?(?:if|when|pokud|jestliže|když|wenn|falls)\s+"
    r"(?P<subject>(?:[\w-]+\s+){1,5})(?:fails?|selž(?:e|ou)|fehlschl(?:ägt|agen)|scheiter(?:t|n))\s*,\s*", re.I)


def failure_marker(text):
    marker = FAILURE.match(text)
    if not marker and (conditional := FAILED_CONDITION.match(text)):
        subject = conditional["subject"]
        if not QUALIFIER.search(subject) and not re.search(r"\b(?:or|oder|nebo|when|když|wenn|falls|niemals)\b", subject, re.I):
            marker = conditional
    return marker


def handler_outcome(clauses, owned=()):
    """Read affirmative outcomes only from the clauses owned by this handler."""
    outcomes = set()
    for key, text in clauses.items():
        # A leading failure condition identifies the handler. Any further condition still qualifies the outcome.
        marker = failure_marker(text)
        # A handler action may already be bound to a source clause without a leading failure marker.
        # Never infer ownership for an unmarked clause from its position relative to an operation.
        if marker:
            text = text[marker.end():]
        elif key not in owned or re.search(r"\b(?:success\w*|úspě\w*|erfolg\w*)\b", text, re.I):
            continue
        if value := explicit_outcome(text):
            outcomes.add(value)
    if len(outcomes) > 1:
        raise ValueError("A single handler cannot both continue and rethrow its failure.")
    return next(iter(outcomes), None)


def resolve_outcomes(dialogue, clauses, focus, ask):
    """Keep independent procedures out of each other's decision, including their ordinal labels."""
    anchors = {key: {step["clause"] for arm in handler.values() for step in arm if step.get("clause")}
               for key, handler in focus.items()}
    if len(focus) <= 1 or not all(anchors.values()):
        return _outcomes(dialogue, clauses, focus, ask)
    claimed = set().union(*anchors.values())
    cache, results = {}, {}
    for key, handler in focus.items():
        # Retain shared instructions alongside this procedure's work and failure clauses.
        local = [name for name in clauses if name not in claimed or name in anchors[key]]
        aliases = {name: f"c{i}" for i, name in enumerate(local, 1)}
        source = {aliases[name]: clauses[name] for name in local}
        refs = {role: [dict(step, clause=aliases.get(step.get("clause"))) for step in steps]
                for role, steps in handler.items()}
        signature = json.dumps([source, refs], sort_keys=True)
        if signature not in cache:
            cache[signature] = _outcomes(dialogue, source, {"handler1": refs}, ask)["handler1"]
        results[key] = cache[signature]
    return results


def _outcomes(dialogue, clauses, focus, ask):
    if len(focus) == 1:
        key, handler = next(iter(focus.items()))
        owned = {step.get("clause") for step in handler["onFailure"]}
        if fixed := handler_outcome(clauses, owned):
            return {key: fixed}

    # Classify the consequence before locating it. Encoding each source ID as another
    # alternative to stopping makes the decision depend on the number of unrelated clauses.
    effects = ["continue", "stop", "unspecified", "conditional"]
    decision = record({"effect": {"enum": effects}, "clause": {"enum": [*clauses, "none"]}})
    fields = dict.fromkeys(focus, decision)
    prompt = ("The protected operation has failed and its failure handler has finished successfully. "
              "What must happen next according to the original request? For each handler, first classify the "
              "effect, then identify the clause stating it. Continue means recover from this failure, keep going "
              "or process other items independently even if this one failed. Stop means the failure must propagate "
              "or prevent subsequent work. Conditional means a further decision is needed. If no outcome is "
              "specified use unspecified and none. Alerts or retries alone do not specify an outcome. "
              "Ignore quoted messages, parameter values and success-only instructions.")
    goal = json.dumps({"source": clauses, "handlers": focus}, ensure_ascii=False)
    answer = ask(dialogue.conversation(prompt, goal=goal), record(fields), 32 + 32 * len(fields), "failure outcome alignment")
    if not isinstance(answer, dict) or answer.keys() != fields.keys():
        raise ValueError("Missing or additional failure outcome.")
    result = {}
    for key, decision in answer.items():
        if (not isinstance(decision, dict) or decision.keys() != {"effect", "clause"}
                or decision["effect"] not in effects or not isinstance(decision["clause"], str)
                or decision["clause"] not in (*clauses, "none")):
            raise ValueError("Invalid source evidence for recovery.")
        if decision["effect"] == "conditional":
            raise ValueError("A conditional continuation needs an explicit control region.")
        if decision["effect"] in ("stop", "unspecified"):
            result[key] = "propagate"
            continue
        if decision["clause"] not in clauses:
            raise ValueError("A recovery instruction needs a source clause.")
        evidence = clauses[decision["clause"]]
        confirm_recovery(dialogue, evidence, focus[key], ask)
        result[key] = "recover"
    return result


FORBID_RESUME = re.compile(
    r"\b(?:(?:never|not|don['’]t|mustn['’]t)\s+(?:continue|recover|resume|proceed|move on|go on)|"
    r"ne(?:pokračuj|přejdi|přecházej)\w*|nicht (?:fortfahren|weitermachen)|fahre\b[^.!?;]*\bnicht\b[^.!?;]*\bfort)\b", re.I)
CONDITIONAL_RESUME = re.compile(
    r"\b(?:unless|only if|except when|pouze pokud|jen když|nur wenn)\b|"
    r"^\s*(?:if|pokud|jestliže|wenn|falls)\b", re.I)


def confirm_recovery(dialogue, evidence, handler, ask):
    """A selected clause names a candidate. Verify its effect without disclosing the first decision."""
    masked = _DATA.sub("…", evidence)
    marker = failure_marker(masked)
    instruction = masked[marker.end():] if marker else masked
    if (explicit_outcome(instruction) == "propagate" or FORBID_RESUME.search(instruction)
            or CONDITIONAL_RESUME.search(instruction)):
        raise ValueError("A stop or conditional instruction cannot authorize unconditional recovery.")
    schema = record({"effect": {"enum": ["unspecified", "stop", "conditional", "continue", "independent items"]},
                     "quote": {"oneOf": [{"type": "null"}, {"type": "string", "minLength": 1}]}})
    prompt = ("Interpret only the supplied source clause in its own language. What must happen after the protected "
              "work fails and its handler succeeds? For an explicit instruction to proceed, or a requirement to "
              "process items independently even after one fails, copy the shortest exact phrase expressing that "
              "policy. For a stop, a further condition, or unspecified behavior use a null quote. Reporting, "
              "retrying or naming an operation conveys no permission to proceed. Ellipses stand for data.")
    goal = json.dumps({"clause": masked, "handler": handler}, ensure_ascii=False)
    reply = ask(dialogue.conversation(prompt, goal=goal), schema, 100, "recovery evidence review")
    if (not isinstance(reply, dict) or reply.keys() != {"effect", "quote"}
            or reply["effect"] not in ("continue", "independent items")):
        raise ValueError("The cited clause does not confirm unconditional recovery.")
    quote = reply["quote"]
    if (not isinstance(quote, str) or not re.search(r"\w", quote) or "…" in quote
            or not re.search(r"(?<!\w)" + re.escape(quote) + r"(?!\w)", instruction)):
        raise ValueError("Recovery requires an exact instruction outside parameter values.")


def check_retry_owner(dialogue, nodes, region, text):
    """A uniquely named object of a direct command cannot be retried on a different operation."""
    operand = inline_retry_operand(text)
    if not operand or dialogue.arguments.context or dialogue.inputs["userAnswers"]:
        return
    owners = []
    for node in nodes:
        if (node["kind"] != "operation" or node.get("uses")
                or node["capability"] not in dialogue.choices or node["capability"] not in dialogue.capabilities):
            continue
        roles = object_roles(dialogue, node["capability"])
        if len(roles) == 1:
            field, = roles
            if any(node.get("params", {}).get(key) == operand for key in (field, *roles[field])):
                owners.append(node)
    work = [node for node in walk(region["body"]) if node["kind"] == "operation"]
    if len(owners) == 1 and (len(work) != 1 or work[0] is not owners[0]):
        raise ValueError("The workflow needs the retry around the work requested in: " + text)


def review_control_policy(proposal, draft, clauses, ask, *, record_count=1):
    nodes = [node for flow in proposal["normalizedIntent"]["workflows"] for node in walk(flow["body"])]
    retries = {node["id"]: node for node in nodes if node["kind"] == "retry"}
    failures = {node["id"]: node for node in nodes if node["kind"] == "attempt"}
    if draft.source_retries:
        policies = {name: clauses[name.removeprefix("retry_")] for name in draft.source_retries}
        choices = [*retries, "missing or wrong region", "available only"]
        schema = record({key: {"enum": choices} for key in policies})
        regions = {key: operations(node["body"]) for key, node in retries.items()}
        prompt = ("Match each numbered source policy to the identifier of the candidate retry that repeats its work. "
                  "If the operation is not repeated or the wrong operation is repeated, choose missing or wrong region. "
                  "Choose available only for background policy that does not request repetition. An optional service "
                  "timeout is distinct from the interval between attempts. Use the other source clauses to resolve pronouns.")
        goal = json.dumps({"source": clauses, "policies": policies, "candidateRetries": regions}, ensure_ascii=False)
        answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 32 + 14 * len(policies), "retry policy alignment")
        if not isinstance(answer, dict) or answer.keys() != policies.keys() or any(v not in choices for v in answer.values()):
            raise ValueError("Invalid source alignment for a retry policy.")
        assigned = {}
        for policy, region in answer.items():
            if region == "missing or wrong region":
                raise ValueError("The workflow needs the retry around the work requested in: " + policies[policy])
            if region == "available only":
                continue
            bounds = draft.source_retries[policy]
            if region in assigned:
                raise ValueError("Two active source policies cannot claim the same retry region.")
            check_retry_owner(draft.dialogue, nodes, retries[region], policies[policy])
            assigned[region] = bounds
        # A pinned record procedure expands once per row. Its entire repeated
        # layout and each row's bounds are checked against the source program.
        if (len(retries) != record_count * len(assigned)
                or record_count > 1 and len(assigned) != len(policies)):
            raise ValueError("Every retry region must be backed by an active source policy.")
        for key, (attempts, delay) in assigned.items():
            retries[key].update(maxAttempts=attempts, delaySeconds=delay)
    if failures:
        focus = {key: {"protected": operations(node["body"]), "onFailure": operations(node["onFailure"])}
                 for key, node in failures.items()}
        for key, outcome in resolve_outcomes(draft.dialogue, clauses, focus, ask).items():
            failures[key]["disposition"] = outcome
