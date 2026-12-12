"""One ordered, scoped operation tree for source evidence and pre-bound arguments.

OperationFields owns ID allocation, predecessor and data edges, signatures, control
limits and visibility. Source decoders supply facts, never generate executable text.
"""
from dataclasses import dataclass

from anchored_arguments import bind_anchored_arguments
from staged_profile import OperationFields
from source_actions import requested_actions


@dataclass(frozen=True)
class Call:
    label: str
    evidence: str = ""
    arguments: dict | None = None
    system: dict | None = None


@dataclass(frozen=True)
class Region:
    body: tuple
    failure: tuple = ()
    disposition: str | None = None
    retry: tuple | None = None


def compile_operations(draft, operations, *, manual=False, ask=None):
    """Lower in lexical order. A handler is outside the retry it protects."""
    bound = []

    def lower(item):
        if isinstance(item, Call):
            if item.label not in draft.choices:
                raise ValueError("Unknown catalog operation.")
            if item.arguments is None:
                if not item.evidence or item.system is not None:
                    raise ValueError("An unbound occurrence requires source evidence.")
                return {"do": item.label, "for": item.evidence}
            if item.evidence:
                raise ValueError("Conflicting operation binding modes.")
            bound.append(item)
            return {"do": item.label}
        if not isinstance(item, Region) or not item.body:
            raise ValueError("A control region needs a nonempty body.")
        body = [lower(child) for child in item.body]
        if item.retry is not None:
            attempts, delay = item.retry
            body = [{"retry": body, "maxAttempts": attempts, "delaySeconds": delay}]
        if item.failure:
            return {"attempt": body, "onFailure": [lower(child) for child in item.failure],
                    "disposition": item.disposition}
        if item.retry is None or item.disposition is not None:
            raise ValueError("Invalid control region.")
        return body[0]

    outline = {"manual": manual, "body": [lower(item) for item in operations]}
    plan = OperationFields(draft.dialogue, outline, bound=bool(bound))
    if not bound:
        return bind_anchored_arguments(draft, plan, ask)
    if len(bound) != len(plan.slots):
        raise ValueError("Partial binding is not permitted.")
    fields, systems = {}, {}
    for key, call in zip(plan.slots, bound, strict=True):
        fields[key] = call.arguments
        if call.system is not None:
            choice = plan.slots[key].choice
            systems[key] = draft.validated_config(choice, call.system)
    return plan.reply(fields, system_config=systems)


def supported_handlers(draft, handlers, selected, observed, ask, *, reviewed=None):
    """Additional handler capabilities need independent, clause-local evidence."""
    for call in handlers:
        capability = draft.choices[call.label].selector["capability"]
        if capability in selected:
            continue
        if draft.dialogue.capabilities[capability].get("loweringStrategy") == "approval-gate":
            return False
        evidence = (reviewed or {}).get(call.evidence)
        if evidence is None:
            evidence = requested_actions(draft.dialogue, call.evidence, ask)
        if capability not in evidence or not evidence <= observed:
            return False
    return True
