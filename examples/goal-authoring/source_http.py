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

    def describe(self, label):
        return f"{label}({', '.join(self.slots)}) implements {self.capability} via {self.binding}: {self.method} {self.path} at {self.address}"


def source_requests(dialogue, clauses):
    bindings = []
    for label, choice in dialogue.choices.items():
        if not choice.selector.get("uses") or not {"method", "path"} <= choice.fields.keys():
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
                if url.hostname and not url.username and not url.password and not url.query and not url.fragment:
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
