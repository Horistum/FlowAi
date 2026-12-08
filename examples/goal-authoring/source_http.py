"""Catalog calls backed by explicit HTTP method and path templates in the same source clause as their service."""
import ast
from dataclasses import dataclass
import re
from urllib.parse import urlsplit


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


class RouteCoverage:
    """Check only the service calls selected from the source, including repeated record keys."""
    modes = ("available only", "requested", "for each record")

    def __init__(self, routes):
        self.routes = routes
        self.selected = {}
        self.reviewed = {}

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
        self.reviewed = dict(answer)
        self.selected = {key: mode for key, mode in answer.items() if mode != "available only"}

    def check(self, nodes, systems, dialogue):
        records = {}
        for key, mode in self.reviewed.items():
            route = self.routes[key]
            uses = dialogue.choices[route.binding].selector["uses"]
            rows = []
            for node in nodes:
                params = node.get("params", {})
                config = systems.get(params.get("system"), {})
                if (node.get("uses") != uses or config.get(route.endpoint_field) != route.address
                        or params.get("method") != route.method):
                    continue
                path = params.get("path")
                if not isinstance(path, str):
                    continue
                if not route.slots and path == route.path:
                    rows.append({})
                elif matched := route.copied_path(path, dialogue.arguments):
                    rows.append({name: ref["quote"] for name, ref in matched["bindings"].items()})
            if mode == "available only":
                if rows:
                    raise ValueError(f"The workflow calls {route.method} {route.path}, which was only advertised.")
                continue
            if not rows:
                raise ValueError(f"The requested service call {route.method} {route.path} is missing.")
            if mode == "for each record":
                records[key] = rows
        for index, (left, first) in enumerate(records.items()):
            for right, second in list(records.items())[index + 1:]:
                shared = sorted(first[0].keys() & second[0].keys())
                if shared and {tuple(row[name] for name in shared) for row in first} != {
                        tuple(row[name] for name in shared) for row in second}:
                    raise ValueError(f"The shared source record fields {shared} must agree across {left} and {right}.")


def grounded_request_path(routes, binding, method, config, value, arguments):
    if value.keys() != {"quote"} or not isinstance(method, ast.Constant):
        return value
    matches = []
    for route in routes.values():
        if route.binding == binding and route.method == method.value and config.get(route.endpoint_field) == route.address:
            if matched := route.copied_path(value["quote"], arguments):
                matches.append(matched)
    return matches[0] if len(matches) == 1 else value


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
    for clause in clauses:
        addresses = set()
        for match in re.finditer(r'https?://[^\s<>"\x27`]+', clause):
            address = match.group().rstrip(".,;:!)")
            try:
                url = urlsplit(address)
                if url.hostname and "@" not in url.netloc and not url.query and not url.fragment:
                    dialogue.arguments.resolve({"quote": address})
                    addresses.add(address)
            except ValueError:
                continue
        if len(addresses) != 1:
            continue
        address, = addresses
        for match in re.finditer(r'\b(GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS)\s+(/[^\s<>"\x27`]*)', clause):
            method, path = match[1], match[2].rstrip(".,;!)")
            if path.startswith("//") or "#" in path:
                continue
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
