# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Align existing retry and failure regions with the original requested policy."""
import json

from catalog_diagnostics import Decision, record_decision
from control_evidence import (Extent, conditional, coordinated_failure_end, excluded_outcomes, explicit_outcome,
                              failure_marker, independent_members, independent_scope, negated, recovery_citation,
                              shared_recovery_conflict, success_only)
from handler_activation import (UnresolvedCondition, activation_review, check_continuation, check_effect,
                                masked_instruction, matching_subject)
from operations_profile import record
from source_matching import MAX_SOURCES, covers_required
from source_retry import retry_policies
from source_regions import check_exhaustion_scope


def walk(groups):
    for node in groups:
        yield node
        for field in ("body", "then", "otherwise", "onFailure"):
            yield from walk(node.get(field, ()))


def operations(group):
    return [{"capability": item["capability"], "inputs": item.get("params", {})}
            for item in walk(group) if item["kind"] == "operation"]


def handler_outcome(clauses, owned=()):
    """Read affirmative outcomes only from the clauses owned by this handler."""
    return _handler_evidence(clauses, owned)[0]


def _handler_evidence(clauses, owned, protected=(), *, shared=None, attempts=None):
    outcomes, excluded = set(), set()
    for key, text in clauses.items():
        # A leading failure condition identifies the handler. Any further condition still qualifies the outcome.
        marker = failure_marker(text)
        if shared is not None:
            start = shared.get(key, marker.end() if marker else 0)
            if shared_recovery_conflict(text[start:]):
                excluded.add("recover")
            if key in shared:
                # This proposed boundary can narrow a citation during a
                # second reading. It cannot bind an effect on its own.
                continue
        # A handler action may already be bound to a source clause without a leading failure marker.
        # Never infer ownership for an unmarked clause from its position relative to an operation.
        if marker:
            if protected and marker.subject and marker.extent != Extent.GLOBAL:
                # Do not pool unrelated work or data literals to satisfy a named event.
                for owner in protected:
                    if owner not in clauses or not matching_subject(
                            marker.subject, [owner], {owner: masked_instruction(clauses[owner])}, clauses,
                            attempts=attempts if key in owned else None):
                        raise UnresolvedCondition("The failure subject does not match the protected operation.")
            text = text[marker.end():]
        elif key not in owned or success_only(text):
            continue
        excluded.update(excluded_outcomes(text))
        if value := explicit_outcome(text):
            outcomes.add(value)
    if len(outcomes) > 1:
        raise ValueError("A single handler cannot both continue and rethrow its failure.")
    if outcomes & excluded:
        raise UnresolvedCondition("The failure outcome conflicts with another instruction.")
    return next(iter(outcomes), None), excluded


class DisputedOutcome(ValueError):
    """A well-formed decision conflicts with the identified handler or lacks a citation."""
    def __init__(self, message, clause):
        super().__init__(message)
        self.clause = clause


def resolve_outcomes(dialogue, clauses, focus, ask, *, repeated=False, attempts=None):
    """Keep independent procedures out of each other's decision, including their ordinal labels."""
    anchors = {key: {step["clause"] for arm in handler.values() for step in arm if step.get("clause")}
               for key, handler in focus.items()}
    attempts = attempts or {}
    if len(focus) <= 1 or not all(anchors.values()):
        count = attempts.get(next(iter(focus))) if len(focus) == 1 else None
        return _outcomes(dialogue, clauses, focus, ask, repeated=repeated, attempts=count)
    claimed = set().union(*anchors.values())
    cache, results = {}, {}
    for key, handler in focus.items():
        # Retain shared instructions alongside this procedure's work and failure clauses.
        local = [name for name in clauses if name not in claimed or name in anchors[key]]
        aliases = {name: f"c{i}" for i, name in enumerate(local, 1)}
        source = {aliases[name]: clauses[name] for name in local}
        refs = {role: [dict(step, clause=aliases.get(step.get("clause"))) for step in steps]
                for role, steps in handler.items()}
        count = attempts.get(key)
        signature = json.dumps([source, refs, count], sort_keys=True)
        if signature not in cache:
            cache[signature] = _outcomes(dialogue, source, {"handler1": refs}, ask, attempts=count)["handler1"]
        results[key] = cache[signature]
    return results


def _shared_actions(clauses):
    """Recognize candidate event lists only with separate support for independent work."""
    if not any(map(independent_scope, clauses.values())):
        return {}
    starts = {}
    for key, text in clauses.items():
        if conditional(text):
            others = (v for k, v in clauses.items() if k != key)
            if (start := coordinated_failure_end(text, others)) is not None:
                starts[key] = start
    return starts


def _outcomes(dialogue, clauses, focus, ask, *, repeated=False, attempts=None):
    retries = retry_policies(clauses)
    if retries:
        check_continuation(clauses)
    excluded = set()
    shared = None
    if len(focus) == 1:
        key, handler = next(iter(focus.items()))
        owned = {step.get("clause") for step in handler["onFailure"]}
        protected = {step["clause"] for step in handler["protected"] if step.get("clause")}
        if repeated and not protected and not any(owned) and not retries:
            shared = _shared_actions(clauses)
        fixed, excluded = _handler_evidence(clauses, owned, protected, shared=shared, attempts=attempts)
        if fixed:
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
    if retries:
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
        action_start = shared.get(decision["clause"]) if shared else None
        if action_start is None and not failure_marker(evidence) and conditional(evidence):
            record_decision(Decision.OUTCOME_QUALIFIED)
            raise DisputedOutcome("A stop or conditional instruction cannot authorize unconditional recovery.",
                                  decision["clause"])
        if "recover" in excluded:
            raise UnresolvedCondition("Recovery conflicts with another instruction.")
        # Only a single unanchored, repeated procedure can use a separate
        # clause to identify a peer. Never pool evidence from other handlers.
        members = frozenset()
        if shared is not None:
            members = independent_members(v for k, v in clauses.items() if k != decision["clause"])
        confirm_recovery(dialogue, evidence, focus[key], ask, action_start=action_start, members=members)
        result[key] = "recover"
    return result


def confirm_recovery(dialogue, evidence, handler, ask, *, action_start=None, members=frozenset()):
    """A selected clause names a candidate. Verify its effect without disclosing the first decision."""
    masked = masked_instruction(evidence)
    if action_start is None:
        marker = failure_marker(masked)
        action_start = marker.end() if marker else 0
    # Keep the entire clause for the second reading. Only the instruction
    # after the trigger can supply the exact evidence for continuation.
    instruction = masked[action_start:]
    if ("recover" in excluded_outcomes(instruction) or explicit_outcome(instruction) == "propagate"
            or negated(instruction) or success_only(instruction)
            or conditional(instruction)):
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
    if not recovery_citation(instruction, quote, reply["effect"], members=members):
        raise UnresolvedCondition("Recovery requires a cited instruction to continue or process independent items.")
    return quote


def resolve_activation(dialogue, clauses, handler, cited, ask, *, attempts=None):
    action, role = activation_review(dialogue, clauses, handler, cited, ask, attempts=attempts)
    check_effect(action, role, explicit_outcome(action), negated(action))
    if role == "recover":
        confirm_recovery(dialogue, action, handler, ask)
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
