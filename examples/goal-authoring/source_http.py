# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Catalog calls backed by explicit HTTP method and path templates with unambiguous service ownership."""
import ast
from dataclasses import dataclass
from itertools import combinations
import json
import re
from urllib.parse import urlsplit

from control_evidence import negated
from operations_profile import quoted_ranges
from record_integrity import reconcile_records
from source_words import tokens


_RELATIVE_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "DELETE", "PATCH"})
_ROUTE_METHODS = frozenset(form for method in _RELATIVE_METHODS | {"OPTIONS"} for form in (method, method.lower()))


def relative_request(verb, resource, fields):
    """Interpret a single relative request only for a compatible installed method/path signature."""
    if not {"method", "path"} <= fields.keys() or not re.fullmatch(r"/(?!/)[\w./~%-]+", resource):
        return None
    methods = {"read": "GET", "načti": "GET", "přečti": "GET", "lies": "GET"}
    method = methods.get(verb.casefold(), verb.upper())
    if method in _RELATIVE_METHODS:
        return {"method": method, "path": resource}
    return None


@dataclass(frozen=True)
class SourceRequest:
    binding: str
    capability: str
    endpoint_field: str
    address: str
    method: str
    path: str
    slots: tuple

    def expand(self, call):
        keywords = list(call.keywords)
        if len(call.args) > len(self.slots):
            raise ValueError(f"{self.method} {self.path} accepts {len(self.slots)} template slots.")
        keywords.extend(ast.keyword(arg=key, value=value) for key, value in zip(self.slots, call.args))
        supplied = [keyword.arg for keyword in keywords]
        if len(supplied) != len(self.slots) or set(supplied) != set(self.slots):
            raise ValueError(f"{self.method} {self.path} requires the source template slots {list(self.slots)}.")
        path = ast.Constant(self.path)
        if self.slots:
            path = ast.Call(func=ast.Name(id="fill"), args=[path], keywords=keywords)
        config = ast.Call(func=ast.Name(id="using"), args=[], keywords=[
            ast.keyword(arg=self.endpoint_field, value=ast.Constant(self.address))])
        return ast.Call(func=ast.Name(id="action"), args=[ast.Constant(self.binding)], keywords=[
            ast.keyword(arg="method", value=ast.Constant(self.method)), ast.keyword(arg="path", value=path),
            ast.keyword(arg="system", value=config)])

    def copied_path(self, path, arguments):
        """Recover copied path slots only when all fixed path and query segments match exactly."""
        if not self.slots or len(path) > 8192:
            return None
        parts = re.split(r"\{([A-Za-z][A-Za-z0-9_]*)\}", self.path)
        if not path.startswith(parts[0]):
            return None
        # Keep only source cells that match the path at this position. Stop when two
        # decompositions agree on the path text but disagree on a record's identity.
        states = [(len(parts[0]), {})]
        for name, suffix in zip(parts[1::2], parts[2::2]):
            following = []
            for start, assigned in states:
                token = re.match(r"[A-Za-z0-9._~-]{1,256}", path[start:])
                if token is None:
                    continue
                if name in assigned:
                    candidates = [assigned[name]]
                else:
                    word = token[0]
                    candidates = (word[:end] for end in range(1, len(word) + 1) if word[:end] in arguments.atoms)
                for value in candidates:
                    end = start + len(value)
                    if value not in (".", "..") and path.startswith(value + suffix, start):
                        following.append((end + len(suffix), {**assigned, name: value}))
                        if len(following) > 256:
                            return None
            states = following
        matches = [assigned for end, assigned in states if end == len(path)]
        if len(matches) != 1:
            return None
        values = {key: {"quote": value} for key, value in matches[0].items()}
        try:
            if arguments.formatted(self.path, values) == path:
                return {"template": self.path, "bindings": values}
        except ValueError:
            pass
        return None

    def describe(self, label):
        return f"{label}({', '.join(self.slots)}) implements {self.capability} via {self.binding}: {self.method} {self.path} at {self.address}"


def explicit_field_equivalence(statement, left, right, *, record_count=None):
    """Prove an alias only from direct assignment or an exhaustive field mapping.

    Match the two field positions independently of words used to declare
    the assignment or its scope. Reject any unconsumed qualification.
    """
    text = statement.strip().removesuffix(".").strip()
    fields = {left.casefold(), right.casefold()}
    if len(fields) != 2:
        return False
    if "=" in text:
        target, _, source = text.partition("=")
        return {target.strip().casefold(), source.strip().casefold()} == fields
    words = [w.key for w in tokens(text)]
    articles = {"the", "den", "die", "das"}
    assignment = {"use", "assign", "map", "použij", "přiřaď", "verwende"}
    role = {"as", "to", "jako", "als"}
    scope = {"each", "every", "all", "každý", "všechny", "alle"}
    records = {"record", "records", "row", "rows", "záznam", "záznamy", "datensatz", "datensätze"}
    if not words or words[0] not in assignment:
        return False
    # Parse from the right so a slot may have the same spelling as a
    # quantifier, a record noun, or even the assignment verb.
    scope_start = -3 if words[-1] in records else -2
    operands = words[1:scope_start]
    if len(operands) < 3:
        return False
    target = operands.pop()
    if operands[-1] in articles:
        operands.pop()
    if operands.pop() not in role:
        return False
    if len(operands) > 1 and operands[0] in articles:
        operands.pop(0)
    if len(operands) == 2 and operands[-1] in {"name", "value", "hodnotu", "wert"}:
        operands.pop()
    if len(operands) != 1 or {operands[0], target} != fields:
        return False
    prep, amount, *noun = words[scope_start:]
    if prep not in {"for", "in", "pro", "für"}:
        return False
    if amount == "both":
        return record_count == 2 and noun in (["rows"], ["records"])
    if amount == "jeden":
        # German accusative 'each' and Czech 'one' have the same spelling.
        return prep == "für" and noun == ["datensatz"]
    return amount in scope and (noun[0] in records if noun else amount == "each")


class UnresolvedRecordIdentity(ValueError):
    def __init__(self, route, left, right):
        self.fields = (left, right)
        super().__init__(f"The {left} and {right} path fields copy the same varying identifier "
                         "without an explicit source association.")
        self.question = (f"Which values should '{left}' and '{right}' receive for each record in "
                         f"{route.method} {route.path}? The draft uses the same identifier for both.")


class RouteCoverage:
    """Check only the service calls selected from the source, including repeated record keys."""
    modes = ("available only", "requested", "for each record")

    def __init__(self, routes):
        self.routes = routes
        self.selected = {}
        self.reviewed = {}
        self.shared_values = {}
        self.expected_rows = None
        self.expected_layout = None

    def schema(self):
        from operations_profile import record
        return record({key: {"enum": list(self.modes)} for key in self.routes})

    def messages(self, dialogue):
        return dialogue.conversation("Read the requested workflow. For each supplied service route decide whether "
            "it merely describes what the service can do, is actually called, or belongs to the same procedure "
            "applied to each source record. A route on a success or failure path may be required for every record "
            "even though it runs only for that outcome. Never schedule an operation just because its endpoint exists. "
            "Use the route identifiers in this catalog:\n" +
            "\n".join(route.describe(key) for key, route in self.routes.items()))

    def read(self, answer):
        if (not isinstance(answer, dict) or answer.keys() != self.routes.keys()
                or any(mode not in self.modes for mode in answer.values())):
            raise ValueError("Invalid source service route selection.")
        self.shared_values.clear()
        self.expected_rows = None
        self.expected_layout = None
        self.reviewed = dict(answer)
        self.selected = {key: mode for key, mode in answer.items() if mode != "available only"}

    def bind_shared_values(self, dialogue, clauses, ask):
        """Extract common path operands before seeing a generated program or record table."""
        from operations_profile import GroundedArguments, record

        routes = [self.routes[key] for key, mode in self.selected.items() if mode == "for each record"]
        columns = sorted({slot for route in routes for slot in route.slots})
        if not 2 <= len(columns) <= 8:
            return
        evidence = {**clauses, **{f"answer{i}": turn["answer"]
                                 for i, turn in enumerate(dialogue.inputs["userAnswers"], 1)}}
        options = {"oneOf": [{"type": "null"}, record({"clause": {"enum": list(evidence)},
                                                      "value": {"type": "string", "minLength": 1}})]}
        prompt = ("Which path placeholders take one fixed value for ALL of the requested records? "
                  "For each field return null if it varies by record or if no common value is stated. "
                  "Otherwise copy the exact shared value and identify the sentence supplying it. "
                  "For an operation affecting a source object distinguish that source from its destination. "
                  "The service description declares paths, not record values.")
        goal = {"instructions": evidence, "paths": [f"{route.method} {route.path}" for route in routes]}
        reply = ask(dialogue.conversation(prompt, goal=json.dumps(goal, ensure_ascii=False)),
                    record(dict.fromkeys(columns, options)), 48 + 32 * len(columns), "common service inputs")
        if not isinstance(reply, dict) or reply.keys() != set(columns):
            raise ValueError("Incomplete inventory of shared service inputs.")
        values = {}
        for name, claim in reply.items():
            if claim is None:
                continue
            if (not isinstance(claim, dict) or claim.keys() != {"clause", "value"} or
                    not isinstance(claim["clause"], str) or claim["clause"] not in evidence or
                    not isinstance(claim["value"], str) or len(claim["value"]) > 256):
                raise ValueError("Invalid source for a shared service input.")
            clause = evidence[claim["clause"]]
            source = GroundedArguments({"request": {"userText": clause, "context": {}}, "userAnswers": []})
            values[name] = source.resolve({"quote": claim["value"]})
        self.shared_values = values

    def check_distinct_fields(self, route, rows, dialogue):
        """Require a source association before reusing every record ID in another path field."""
        from staged_profile import ClauseSelection

        statements = [*ClauseSelection(dialogue).clauses.values(), *(a["answer"] for a in dialogue.inputs["userAnswers"])]
        for left, right in combinations(route.slots, 2):
            pair = (left, right)
            if any(explicit_field_equivalence(text, left, right, record_count=len(rows)) for text in statements):
                if any(row[left] != row[right] for row in rows):
                    raise ValueError(f"The declared field assignment requires equal values for {left} and {right}.")
                continue
            if all(len({row[key] for row in rows}) < 2 for key in pair):
                continue
            duplicates = [row for row in rows if row[left] == row[right]]
            if not duplicates:
                continue
            public_rows = [entry for table in dialogue.arguments.context.values() if isinstance(table, list)
                           for entry in table if isinstance(entry, dict)]
            for row in duplicates:
                path = dialogue.arguments.formatted(route.path, {k: {"quote": row[k]} for k in route.slots})
                if path not in dialogue.arguments.atoms and not any(
                        all(entry.get(k) == row[k] for k in route.slots) for entry in public_rows):
                    raise UnresolvedRecordIdentity(route, left, right)

    def check(self, occurrences, systems, dialogue):
        records = {}
        methods = {}
        recognized = set()
        reviewed_uses = set()
        repeated_single = False
        for key, mode in self.reviewed.items():
            route = self.routes[key]
            uses = dialogue.choices[route.binding].selector["uses"]
            reviewed_uses.add(uses)
            rows = []
            calls = []
            for occurrence in occurrences:
                node = occurrence.node
                params = node.get("params", {})
                config = systems.get(params.get("system"), {})
                if (node.get("uses") != uses or config.get(route.endpoint_field) != route.address
                        or params.get("method") not in (route.method, route.method.upper())):
                    continue
                path = params.get("path")
                if not isinstance(path, str):
                    continue
                if not route.slots and path == route.path:
                    rows.append({})
                elif matched := route.copied_path(path, dialogue.arguments):
                    rows.append({name: ref["quote"] for name, ref in matched["bindings"].items()})
                else:
                    continue
                position = (occurrence.workflow, occurrence.path)
                if position in recognized:
                    raise ValueError("Ambiguous service route assignment.")
                recognized.add(position)
                methods[position] = (params, route.method.upper())
                calls.append((occurrence, rows[-1]))
            if mode == "available only":
                if rows:
                    raise ValueError(f"The workflow calls {route.method} {route.path}, which was only advertised.")
                continue
            if not rows:
                raise ValueError(f"The requested service call {route.method} {route.path} is missing.")
            if mode == "for each record":
                for name in self.shared_values.keys() & set(route.slots):
                    if any(row[name] != self.shared_values[name] for row in rows):
                        raise ValueError(f"Every {key} call must preserve the shared source value for {name}.")
                records[key] = calls
            self.check_distinct_fields(route, rows, dialogue)
            if mode == "requested" and len(rows) != 1:
                repeated_single = True
        if repeated_single:
            raise ValueError("A single requested service route cannot be repeated.")
        if any(call.node.get("uses") in reviewed_uses and (call.workflow, call.path) not in recognized
               for call in occurrences):
            raise ValueError("An installed service call does not match a reviewed route.")
        rows = reconcile_records(records, dialogue.arguments, self.expected_rows, self.expected_layout)
        # Normalize only catalog calls matched to a declared verb, service and path.
        for params, method in methods.values():
            params["method"] = method
        return rows


def grounded_request_path(routes, binding, method, config, value, arguments):
    if value.keys() != {"quote"} or not isinstance(method, ast.Constant):
        return value
    matches = []
    for route in routes.values():
        if route.binding == binding and route.method == method.value and config.get(route.endpoint_field) == route.address:
            if matched := route.copied_path(value["quote"], arguments):
                matches.append(matched)
    return matches[0] if len(matches) == 1 else value


def _http_operand(raw):
    """A quoted operand must occupy the entire token, including both delimiters."""
    raw = raw.removesuffix(")")
    if (1, len(raw) - 1) in quoted_ranges(raw):
        return raw[1:-1]
    return raw


def _service_terms(clause):
    """Keep method evidence local even if a literal occurs elsewhere in the source."""
    words = tokens(clause, operands=True)
    addresses, calls = set(), []
    assigned = False
    for i, word in enumerate(words):
        # A spaced assignment can leave its value in a separate token.
        # A trailing '=' in a URI belongs to that operand.
        if "/" not in word.text and word.text.rstrip("([{").endswith("="):
            assigned = True
            continue
        if assigned:
            assigned = word.key in {"(", "[", "{"}
            continue
        if word.opaque:
            address = _http_operand(word.text.removeprefix("("))
            if re.fullmatch(r'https?://[^\s<>"\x27`]+', address):
                addresses.add(address)
            continue
        if word.text not in _ROUTE_METHODS or i + 1 == len(words) or word.end == words[i + 1].start:
            continue
        path = _http_operand(words[i + 1].text)
        if re.fullmatch(r'/(?!/)[^\s<>"\x27`#]*', path):
            calls.append((word.text, path))
    return addresses, calls


def source_requests(dialogue, clauses):
    bindings = []
    for label, choice in dialogue.choices.items():
        if not choice.selector.get("uses") or any(choice.fields.get(key) != "text" for key in ("method", "path")):
            continue
        if not set(choice.required) <= {"method", "path"}:
            continue
        action = dialogue.actions[choice.selector["uses"]]
        public = action.get("publicSystemInputs", {}).get(choice.selector["systemType"], {})
        endpoints = [name for name in ("baseUrl", "endpoint", "url") if public.get(name) == "text"]
        if len(endpoints) == 1:
            bindings.append((label, choice.selector["capability"], endpoints[0]))
    if len(bindings) != 1:
        return {}
    binding, capability, field = bindings[0]
    requests = {}
    sources = [(clause, *_service_terms(clause)) for clause in clauses]
    unique_origin = len({url for _, urls, _ in sources for url in urls}) == 1
    previous = set()
    for clause, urls, calls in sources:
        addresses = set()
        for address in urls:
            try:
                url = urlsplit(address)
                if url.hostname and "@" not in url.netloc and not url.query and not url.fragment:
                    dialogue.arguments.resolve({"quote": address})
                    addresses.add(address)
            except ValueError:
                continue
        local = addresses
        # A local address in data cannot supply a service origin. Its
        # presence also makes inheriting an earlier origin ambiguous.
        if not urls and unique_origin and previous and not re.search(r"https?://", clause, re.I):
            addresses = previous
        descriptor = {"at", "service", "api", "endpoint", "služba", "služby", "na"}
        previous = local if (local and not negated(clause) and any(
            word.key in descriptor for word in tokens(clause))) else set()
        if len(addresses) != 1:
            continue
        address, = addresses
        for method, path in calls:
            slots = tuple(dict.fromkeys(re.findall(r"\{([A-Za-z][A-Za-z0-9_]*)\}", path)))
            try:
                if slots:
                    if path not in dialogue.arguments.templates or len(slots) > 8:
                        continue
                else:
                    dialogue.arguments.resolve({"quote": path})
                dialogue.arguments.resolve({"quote": method})
            except ValueError:
                continue
            route = SourceRequest(binding, capability, field, address, method, path, slots)
            if route not in requests.values():
                requests[f"route{len(requests) + 1}"] = route
    return requests
