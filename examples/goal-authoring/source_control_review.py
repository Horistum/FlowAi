# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Align existing retry and failure regions with the original requested policy."""
import json
import re

from catalog_diagnostics import Decision, record_decision
from handler_activation import activation_review, check_continuation, check_effect, check_quote
from operations_profile import record
from source_matching import MAX_SOURCES, covers_required
from source_retry import retry_policies
from source_regions import check_exhaustion_scope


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


class DisputedOutcome(ValueError):
    """A well-formed decision conflicts with the identified handler or lacks a citation."""
    def __init__(self, message, clause):
        super().__init__(message)
        self.clause = clause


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
    if retry_policies(clauses):
        check_continuation(clauses)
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
    if retry_policies(clauses):
        prompt += (" Assume all attempts have already failed. The condition that STARTED this handler "
                   "is already true. Conditional requires ANOTHER unresolved condition governing what "
                   "happens AFTER the handler. For failure-only work with no separate instruction about "
                   "the final outcome choose unspecified and none.")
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
            record_decision(Decision.OUTCOME_CONDITIONAL)
            raise DisputedOutcome("A conditional continuation needs an explicit control region.", decision["clause"])
        if decision["effect"] in ("stop", "unspecified"):
            result[key] = "propagate"
            continue
        if decision["clause"] not in clauses:
            record_decision(Decision.OUTCOME_UNCITED)
            raise DisputedOutcome("A recovery instruction needs a source clause.", decision["clause"])
        evidence = clauses[decision["clause"]]
        if not failure_marker(evidence) and CONDITIONAL_RESUME.search(evidence):
            record_decision(Decision.OUTCOME_QUALIFIED)
            raise DisputedOutcome("A stop or conditional instruction cannot authorize unconditional recovery.",
                                  decision["clause"])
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
    return quote


def resolve_activation(dialogue, clauses, handler, cited, ask):
    action, role = activation_review(dialogue, clauses, handler, cited, ask)
    check_effect(action, role, explicit_outcome(action), FORBID_RESUME.search(action))
    if role == "recover":
        check_quote(confirm_recovery(dialogue, action, handler, ask))
    record_decision(Decision.ACTIVATION_CONFIRMED)
    return "recover" if role == "recover" else "propagate"


def retry_options(dialogue, policies, nodes, retries):
    """Use the same eligibility relation in duplicate selection and final alignment.

    A detached or compound policy still needs independent alignment. A direct
    command with one known owner can govern only a region with that one call.
    """
    owners = {key: policy.owner(dialogue, nodes) for key, policy in policies.items()}
    options = {}
    for key, region in retries.items():
        work = [step for step in walk(region["body"]) if step["kind"] == "operation"]
        if not work:
            raise ValueError("Changed the source retry boundary or policy.")
        options[key] = {name for name, owner in owners.items()
                        if owner is None or len(work) == 1 and work[0] is owner}
    return options, {key for key, owner in owners.items() if owner is not None}


def constrain_retry_candidate(dialogue, policies, body):
    """Check a private candidate copy before comparing alternative placements.

    A matching only proves feasibility. Canonicalize bounds for equivalence
    only if the graph cannot be covered without that direct ownership edge.
    The winning sketch still goes through independent alignment and review.
    """
    if not policies:
        return
    nodes = list(walk(body))
    retries = {node["id"]: node for node in nodes if node["kind"] == "retry"}
    options, direct = retry_options(dialogue, policies, nodes, retries)
    if len(policies) > MAX_SOURCES:
        return  # Keep distinct bounds. The bounded proof cannot establish equivalence.
    if not covers_required(options):
        raise ValueError("Every retry region must be backed by an active source policy.")
    for region, choices in options.items():
        for key in choices & direct:
            if not covers_required({**options, region: choices - {key}}):
                count, delay = policies[key].bounds
                retries[region].update(maxAttempts=count, delaySeconds=delay)
                break


def retry_columns(retries, policy_count, record_count):
    """A pinned record procedure expands the same ordered retry columns once per row."""
    keys = list(retries)
    width = len(keys) if record_count == 1 else policy_count
    if type(record_count) is not int or not 1 <= record_count <= 16 or len(keys) != record_count * width:
        raise ValueError("Every retry region must be backed by an active source policy.")
    columns = [tuple(keys[i::width]) for i in range(width)]
    if record_count > 1:
        for column in columns:
            # A record outline repeats a flat group of calls, with different
            # row values. The enclosing program still validates all row data.
            shapes = {tuple((node["kind"], node.get("capability"), node.get("uses")) for node in retries[key]["body"])
                      for key in column}
            if len(shapes) != 1 or any(kind != "operation" for kind, _, _ in next(iter(shapes))):
                raise ValueError("Changed the source retry boundary or policy.")
    return columns


def aligned_retries(draft, clauses, nodes, retries, record_count, ask):
    policies = retry_policies(clauses)
    if {key: source.bounds for key, source in policies.items()} != draft.source_retries:
        raise ValueError("Changed the source retry boundary or policy.")
    options, direct = retry_options(draft.dialogue, policies, nodes, retries)
    columns = retry_columns(retries, len(policies), record_count)
    positions = {key: column for column in columns for key in column}
    eligible = {column: set.intersection(*(options[k] for k in column)) for column in columns}
    if len(policies) <= MAX_SOURCES and not covers_required(eligible):
        raise ValueError("Every retry region must be backed by an active source policy.")
    # Without an active retry, the control selection checks whether the
    # source actually requested any policies. A mention alone is not work.
    required = direct if retries else set()
    alternatives = ["missing or wrong region", "available only"]
    schema = record({key: {"enum": [region for region in retries if key in eligible[positions[region]]]
                           + (alternatives[:1] if key in required else alternatives)}
                     for key in policies})
    regions = {key: operations(node["body"]) for key, node in retries.items()}
    prompt = ("Match each numbered source policy to the identifier of the candidate retry that repeats its work. "
              "If the operation is not repeated or the wrong operation is repeated, choose missing or wrong region. "
              "Choose available only for background policy that does not request repetition. An optional service "
              "timeout is distinct from the interval between attempts. Use the other source clauses to resolve pronouns.")
    goal = json.dumps({"source": clauses, "policies": {key: policy.text for key, policy in policies.items()},
                       "candidateRetries": regions}, ensure_ascii=False)
    answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 32 + 14 * len(policies), "retry policy alignment")
    if (not isinstance(answer, dict) or answer.keys() != policies.keys()
            or any(not isinstance(v, str) or v not in retries and v not in alternatives for v in answer.values())):
        raise ValueError("Invalid source alignment for a retry policy.")

    assigned = {}
    for key, selected in answer.items():
        if selected == "available only":
            if key in required:
                raise ValueError("A direct retry policy cannot be dismissed as background.")
            continue
        if selected == "missing or wrong region" or key not in eligible[positions[selected]]:
            raise ValueError("The workflow needs the retry around the work requested in: " + policies[key].text)
        # Bind a column, not just its selected example. Choosing two examples
        # of one column must never account for two different policies.
        for region in positions[selected]:
            if region in assigned:
                raise ValueError("Two active source policies cannot claim the same retry region.")
            assigned[region] = policies[key].bounds
    if len(assigned) != len(retries):
        raise ValueError("Every retry region must be backed by an active source policy.")
    return assigned


def review_control_policy(proposal, draft, clauses, ask, *, record_count=1):
    nodes = [node for flow in proposal["normalizedIntent"]["workflows"] for node in walk(flow["body"])]
    retries = {node["id"]: node for node in nodes if node["kind"] == "retry"}
    failures = {node["id"]: node for node in nodes if node["kind"] == "attempt"}
    assigned, outcomes = {}, {}
    if draft.source_retries:
        try:
            assigned = aligned_retries(draft, clauses, nodes, retries, record_count, ask)
        except ValueError:
            record_decision(Decision.RETRY_CONFLICT)
            raise
    if failures:
        check_exhaustion_scope(clauses, retries, failures, failure_marker)
        focus = {key: {"protected": operations(node["body"]), "onFailure": operations(node["onFailure"])}
                 for key, node in failures.items()}
        outcomes = resolve_outcomes(draft.dialogue, clauses, focus, ask)
    # A rejected failure outcome must not partially commit retry corrections.
    for key, (attempts, delay) in assigned.items():
        retries[key].update(maxAttempts=attempts, delaySeconds=delay)
    for key, outcome in outcomes.items():
        failures[key]["disposition"] = outcome
    return outcomes
