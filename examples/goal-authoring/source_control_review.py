"""Align existing retry and failure regions with the original requested policy."""
import json
import re

from operations_profile import record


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
    r"(?:^|[.,;]\s*|\s+(?:and|a|und)\s+)"
    r"(?:(?P<propagate>(?:propagate|rethrow) (?:(?:the|this) )?(?:original )?(?:failure|error)|"
    r"(?:keep|leave|mark) (?:the )?(?:overall )?(?:run|workflow|job|result) (?:as )?failed|"
    r"fail (?:the )?(?:run|workflow|job)|"
    r"(?:chybu předej dál|předej chybu dál|ukonči běh chybou)|(?:gib den fehler weiter|wirf den fehler erneut))|"
    r"(?P<recover>recover|continue(?: after handling| (?:with|to) the next (?:record|item))?|"
    r"pokračuj(?: dalším záznamem)?|fahre fort))\s*\.?\s*$", re.I)


def explicit_outcome(text):
    match = OUTCOME.search(text)
    if match and not re.search(r"\b(?:if|unless|except|pokud|wenn|falls|nebo|or|oder|not|never|ne|nicht|kein\w*)\b",
                               text[:match.start()], re.I):
        return match.lastgroup
    return None


FAILURE = re.compile(r"\s*(?:on (?:error|failure|exhaustion)|after exhaustion|při chybě|po vyčerpání pokusů|"
                     r"bei fehler(?:n)?)\b[,:]?\s*", re.I)


def handler_outcome(clauses):
    """Read affirmative outcomes only from the clauses owned by this handler."""
    outcomes = {value for text in clauses.values() if FAILURE.match(text) and (value := explicit_outcome(text))}
    if len(outcomes) > 1:
        raise ValueError("A single handler cannot both continue and rethrow its failure.")
    return next(iter(outcomes), None)


def review_control_policy(proposal, draft, clauses, ask):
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
            if region in assigned and assigned[region] != bounds:
                raise ValueError("Different source retry policies cannot both apply to the same region.")
            assigned[region] = bounds
        for key, (attempts, delay) in assigned.items():
            retries[key].update(maxAttempts=attempts, delaySeconds=delay)
    if failures:
        meanings = ["continue after handling", "keep the run failed", "ordinary stop"]
        schema = record({key: {"enum": meanings} for key in failures})
        focus = {key: {"protected": operations(node["body"]), "onFailure": operations(node["onFailure"])}
                 for key, node in failures.items()}
        prompt = ("For each failure handler, what does the author require after its work completes? Choose "
                  "continue after handling for explicit recovery or continuation to the next independent object. "
                  "Choose keep the run failed for explicit propagation or a failed overall result. For ordinary "
                  "stop use the default failed outcome. Sending an alert alone does not request recovery. "
                  "Use the source instructions governing each specific set of protected operations.")
        goal = json.dumps({"source": clauses, "candidateHandlers": focus}, ensure_ascii=False)
        answer = ask(draft.dialogue.conversation(prompt, goal=goal), schema, 32 + 14 * len(failures), "failure outcome alignment")
        if not isinstance(answer, dict) or answer.keys() != failures.keys() or any(v not in meanings for v in answer.values()):
            raise ValueError("Invalid source outcome for a failure handler.")
        terminal = handler_outcome(clauses) if len(failures) == 1 else None
        for key, outcome in answer.items():
            failures[key]["disposition"] = terminal or ("recover" if outcome == "continue after handling" else "propagate")
