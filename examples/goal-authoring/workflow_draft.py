# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Read a model's declarative sketch without evaluating Python or loading user code."""
import ast
from collections import Counter
from dataclasses import replace
import json
import re
from urllib.parse import urlsplit

from operations_profile import GroundedArguments, clause_literal_schema, literal_value, record
from source_http import grounded_request_path
from workflow_iteration import Substitution, records, source_cell, source_declarations
from operation_graph import Branch, Call, Region, operation_plan
from staged_profile import ClauseSelection, MAX_DEPTH, MAX_STATEMENTS, terminal


def repair_literals(dialogue):
    """Bound a long request by complete instructions before falling back to open extraction."""
    spans = clause_literal_schema(dialogue.arguments).get("enum")
    if spans or dialogue.arguments.context or dialogue.inputs["userAnswers"]:
        return spans
    clauses = ClauseSelection(dialogue).clauses
    if not 2 <= len(clauses) <= 64:
        return None
    values = set(dialogue.arguments.atoms)
    for text in clauses.values():
        local = GroundedArguments({"request": {"userText": text, "context": {}}, "userAnswers": []})
        choices = clause_literal_schema(local).get("enum")
        if not choices:
            return None
        values.update(choices)
        if len(values) > 1024 or sum(map(len, values)) > 24000:
            return None
    return sorted(values)


def confirmed_body(program, invocations, manual):
    """Project a confirmed portable tree into the existing grammar for input repair.

    Nothing from a generated sketch or user text is inserted as syntax. Programs
    that bind records or implementations retain their respective readers.
    """
    lines = []

    def emit(nodes, depth):
        if not nodes or depth > MAX_DEPTH:
            return False
        indent = "    " * depth
        for node in nodes:
            if isinstance(node, Call):
                if node.arguments is not None or node.system is not None or node.label not in invocations:
                    return False
                prefix = json.dumps(indent) + " " if indent else ""
                lines.append(prefix + '(variable " = ")? ' + invocations[node.label])
            elif isinstance(node, Region) and node.retry and not node.failure:
                attempts, delay = node.retry
                lines.append(json.dumps(indent + f"with retry(attempts={attempts}, delay={delay}):"))
                if not emit(node.body, depth + 1):
                    return False
            elif (isinstance(node, Region) and node.failure and not node.retry
                  and node.disposition in {"recover", "propagate"}):
                lines.append(json.dumps(indent + "try:"))
                if not emit(node.body, depth + 1):
                    return False
                lines.append(json.dumps(indent + "except Failure:"))
                if not emit(node.failure, depth + 1):
                    return False
                if node.disposition == "propagate":
                    lines.append(json.dumps(indent + "    raise"))
            else:
                return False
        return True

    if manual:
        lines.append(json.dumps("with on_demand_start():"))
    return ' "\\n" '.join(lines) if emit(program, int(manual)) else None


class ConflictingUnaryOperand(ValueError):
    """Two model operands occupy the same role. The source must choose one or reject both."""
    def __init__(self, source, node, field):
        super().__init__(f"The positional and named arguments both supply {node.func.id}.{field}.")
        self.source = source
        self.position = (node.lineno, node.col_offset)
        self.field = field
        self.operation = node.func.id
        self.candidates = {"named operand": ast.unparse(next(kw.value for kw in node.keywords if kw.arg == field)),
                           "positional operand": ast.unparse(node.args[0])}

    def choose(self, decision):
        if not isinstance(decision, str) or decision not in self.candidates:
            raise ValueError(f"Author an unambiguous value for {self.operation}.{self.field}.")
        tree = ast.parse(self.source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and (node.lineno, node.col_offset) == self.position:
                if decision == "named operand":
                    node.args = []
                else:
                    node.keywords = [kw for kw in node.keywords if kw.arg != self.field]
                return ast.unparse(tree)
        raise ValueError("The conflicting operation cannot be identified in the authored source.")


class WorkflowDraft:
    def __init__(self, dialogue, *, selected_bindings=(), composed=False, source_review=False):
        self.dialogue = dialogue
        self.composed = composed
        self.source_review = source_review
        self.iterate = composed
        self.terms = dialogue.localized_terms
        self.source_operands = {}
        self.source_calls = {}
        self.source_retries = {}
        self.handler_template = None
        # An available implementation is not evidence that the requester uses its system.
        # Resolve bindings from declared system or module names in the original inputs.
        evidence = "\n".join(dialogue.arguments.texts).casefold()
        capabilities = {name.casefold() for name in dialogue.capabilities}
        self.choices = {}
        for name, choice in dialogue.choices.items():
            uses = choice.selector.get("uses")
            if uses:
                names = {x.casefold() for x in (uses, choice.selector["systemType"], uses.partition(".")[0])} - capabilities
                if name not in selected_bindings and not any(re.search(r"(?<![\w-])" + re.escape(hint) + r"(?![\w-])", evidence)
                           for hint in names):
                    continue
            self.choices[name] = choice

        self.controls = {"failureHandler", "repeat", "manualLaunch", "dataBranch"}
        self.scoped = False
        self.display_roles = {}
        for name, choice in self.choices.items():
            entry = dialogue.capabilities[choice.selector["capability"]]
            if entry.get("loweringStrategy") == "approval-gate":
                roles = {"message": "approvalWording"}
            elif entry.get("category") == "communication":
                roles = {"subject": "notificationSubject", "body": "notificationBody"}
            else:
                continue
            for field, role in roles.items():
                if field in choice.fields and field not in choice.required:
                    self.display_roles[name, field] = role

    def scope_schema(self):
        flags = self.controls | set(self.display_roles.values())
        return record({key: {"type": "boolean"} for key in sorted(flags)})

    def scope_messages(self):
        return self.dialogue.conversation(
            "Classify the requested execution controls. failureHandler means doing additional work specifically "
            "after an error. Merely stopping on error requires no handler. repeat means trying again with a "
            "specified bound. manualLaunch means a person explicitly starts the entire workflow on demand. A "
            "human approval during a run does not make its launch manual. dataBranch means choosing different "
            "actions according to a returned Boolean value. Running the next step after success is a normal "
            "sequence. approvalWording means the user specifies the text to show. notificationSubject and "
            "notificationBody mean that the user specifies the title or content of an outgoing message. Naming "
            "a person, channel, or condition for sending supplies neither. Set only the requested fields.")

    def select_scope(self, scope):
        expected = self.scope_schema()["properties"].keys()
        if (not isinstance(scope, dict) or scope.keys() != expected
                or any(type(value) is not bool for value in scope.values())):
            raise ValueError("Expected decisions about the requested controls and display fields.")
        for name, choice in self.choices.items():
            available = {field: kind for field, kind in choice.fields.items()
                         if scope.get(self.display_roles.get((name, field)), True)}
            self.choices[name] = replace(choice, fields=available)
        self.controls = {key for key in self.controls if scope[key]}
        if not any(self.dialogue.predicates.get(name) for name in self.choices):
            self.controls.discard("dataBranch")
        self.scoped = True

    def accepts_sequence(self, result):
        """Check the independently selected launch, operation bindings and display policy."""
        intent = result.get("normalizedIntent", {})
        if self.controls or intent.get("triggers") or not intent.get("workflows"):
            return False
        systems = {system["name"]: system["type"] for system in intent.get("systems", [])}
        for workflow in intent["workflows"]:
            if not workflow.get("body"):
                return False
            for step in workflow["body"]:
                if step.get("kind") != "operation":
                    return False
                params = step.get("params", {})
                available = [choice for choice in self.choices.values()
                             if choice.selector["capability"] == step["capability"]
                             and choice.selector.get("uses") == step.get("uses")
                             and (not step.get("uses") or choice.selector.get("systemType") == systems.get(params.get("system")))]
                if not any(params.keys() - {"system"} <= choice.fields.keys() for choice in available):
                    return False
        return True

    @staticmethod
    def repeats_on_both_paths(result):
        """Flag identical requested effects on a protected path and its own error handler."""
        intent = result.get("normalizedIntent", {})
        systems = {system["name"]: system["type"] for system in intent.get("systems", [])}
        ambiguous = False

        def normal_operations(group):
            nonlocal ambiguous
            operations = set()
            for node in group:
                kind = node["kind"]
                if kind == "operation":
                    params = dict(node["params"])
                    if node.get("uses") and "system" in params:
                        params["system"] = systems.get(params["system"], params["system"])
                    operations.add((node["capability"], node.get("uses"), json.dumps(params, sort_keys=True)))
                elif kind == "attempt":
                    protected = normal_operations(node["body"])
                    handler = normal_operations(node["onFailure"])
                    if protected & handler:
                        ambiguous = True
                    operations.update(protected)
                else:
                    for arm in ("body", "then", "otherwise"):
                        operations.update(normal_operations(node.get(arm, [])))
            return operations

        for workflow in intent.get("workflows", []):
            normal_operations(workflow["body"])
        return ambiguous

    def optional_text(self, result):
        instructions = {
            "approvalWording": "Copy the exact wording explicitly supplied for the approval prompt. Return null when the request only asks for approval and supplies no display text. Never create or summarize a message.",
            "notificationBody": "Copy the exact text explicitly specified as the body of the outgoing notification. Return null if only a recipient, sending condition or subject was specified. Never generate a message.",
            "notificationSubject": "Copy the exact title explicitly supplied for the outgoing notification. Return null when the request specifies no subject line. Never generate a subject.",
            "criteria": "What specific condition or state must the verification test establish? Copy its exact literal from the request. Return null when the user only identifies what to check or when to check it, without stating an expected state. Do not return the target, verification verb or preceding operation.",
        }
        def operations(group):
            for node in group:
                if node.get("kind") == "operation":
                    yield node
                for key in ("body", "onFailure", "then", "otherwise"):
                    yield from operations(node.get(key, []))

        intent = result.get("normalizedIntent", {})
        nodes = [node for workflow in intent.get("workflows", []) for node in operations(workflow["body"])]
        counts = Counter(node["capability"] for node in nodes)
        for node in nodes:
            name, params = node["capability"], node["params"]
            choice = self.dialogue.choices.get(name)
            if "uses" in node or not choice:
                continue
            for field in list(params):
                role = self.display_roles.get((name, field), field if field == "criteria" else None)
                if role not in instructions or field in choice.required:
                    continue
                if not isinstance(params[field], str) or params[field].startswith("ref:"):
                    continue
                focus = ""
                if counts[name] > 1:
                    other_args = {k: v for k, v in params.items() if k != field}
                    focus = " This occurrence uses these other inputs: " + json.dumps(other_args, ensure_ascii=False)
                yield params, field, choice, instructions[role], focus

    def shorthand_field(self, choice):
        """One unnamed operand denotes a unique required, sole, or catalog-canonical input."""
        if choice.selector.get("uses"):
            return None
        capability = choice.selector["capability"]
        original = self.dialogue.choices[capability]
        if len(original.required) == 1:
            candidates = set(original.required)
        elif len(original.fields) == 1:
            candidates = set(original.fields)
        elif not original.required:
            canonical = self.dialogue.capabilities[capability].get("authoringAliases", {})
            candidates = canonical.keys() & original.fields.keys()
        else:
            return None
        if len(candidates) == 1:
            field, = candidates
            if field in choice.fields:
                return field
        return None


    def author_calls(self):
        """Generate short handles for source-bound occurrences, keeping unresolved fields editable."""
        result = {}
        for label, choice in self.choices.items():
            facts = sorted((number, values) for (name, number), values in self.source_operands.items()
                           if name == label)
            if not facts or self.iterate or [number for number, _ in facts] != list(range(1, len(facts) + 1)):
                result[label] = (label, choice, None, {})
                continue
            for number, values in facts:
                handle = f"step{len(result) + 1}"
                result[handle] = (label, choice, number, values)
        return result

    def messages(self):
        rows = []
        for handle, (name, choice, number, fixed) in self.author_calls().items():
            required = ", ".join(k for k in choice.required if k not in fixed) or "none"
            optional = ", ".join(sorted(choice.fields.keys() - set(choice.required) - fixed.keys())) or "none"
            label = name
            if number is not None:
                label = f"{handle}(...) = {name} occurrence {number}, already bound: " + json.dumps(fixed, ensure_ascii=False)
            elif choice.selector.get("uses"):
                label = f'action("{name}", ...)'
            if uses := choice.selector.get("uses"):
                label += " returning " + ", ".join(self.dialogue.actions[uses]["outputs"])
            rows.append(f"{label} | {choice.guide.split(' | ')[0]} | required: {required} | optional: {optional}")
        controls = {
            "failureHandler": "Wrap protected work in try/except Failure:. End the handler with bare raise to propagate, or omit raise to recover.",
            "repeat": "Write with retry(attempts=N, delay=S): around exactly the repeated work. A handler that runs after exhaustion surrounds the whole retry.",
            "manualLaunch": "Write with manual(): around the entire workflow for its explicitly manual launch.",
            "dataBranch": "Use if result1.flag: only for a required Boolean output.",
        }
        policy = " ".join(controls[k] for k in sorted(self.controls)) or "The workflow is an ordinary sequence."
        if {"failureHandler", "repeat"} <= self.controls:
            policy += (" An exhaustion handler has this shape using fictitious names and bounds:\ntry:\n"
                       "    with retry(attempts=2, delay=1):\n        FIRST(item=\"input\")\n"
                       "except Failure:\n    SECOND(to=\"recipient\")\n    raise\n")
        return self.dialogue.conversation(
            "Translate the full request into a short Python-shaped declarative workflow. Return only statements. "
            "No imports, definitions, or free-form explanation. Place catalog calls in execution order. Ordinary "
            "failure stops later steps automatically. Skip background, exclusions and already completed work. "
            + policy + " Human approval is a separate action and needs no message unless the user supplies display wording. "
            "Each action takes named arguments. Quote only exact literal data in the request or answers. "
            "Omit unspecified optional arguments. Do not invent a subject, body, channel, environment or "
            "display text. A resource being checked goes in resource, its expected state in criteria; the "
            "notification recipient goes in to. Never repeat an operand across synonymous fields. "
            "For a result from this run assign result1 = OP(...), then use result1 or result1.output as a later keyword value. "
            "quote('exact span') copies multiword text. context('/pointer') reads supplied context. Call action('installed.implementation', ...) for a specific installed implementation. "
            "A requested data-dependent branch needs a guaranteed Boolean output; state a limitation if none are available. For a missing essential decision use question('...'); for unsupported work use limitation('...'). "
            "A simple sequence is result1 = FIRST(item='input') followed by SECOND(value=result1). No wrapper is needed. "
            "Use only the following actual catalog and the user's actual values and policy:\n" + "\n".join(rows))

    def translatable_fields(self, choice):
        """Only the portable catalog can authorize the translation of an input."""
        if choice.selector.get("uses"):
            return set()
        entry = self.dialogue.capabilities[choice.selector["capability"]]
        return choice.fields.keys() & set(entry.get("localizableParams", ()))

    def grammar(self, *, source_literals=False, program=None):
        # Constrain available names and copied tokens while the model writes the
        # sketch. The reader separately establishes valid nesting and result scope.
        def literal(value):
            return json.dumps(value, ensure_ascii=False)

        def alternatives(values):
            return " | ".join(map(literal, values))

        rules = [
            'assignment ::= variable " = " invocation',
            'variable ::= "result" [1-9] [0-9]{0,2}',
            'integer ::= [0-9]{1,4}',
            'identifier ::= [a-zA-Z_] [a-zA-Z0-9_]{0,63}',
            'decision ::= ("question(" | "limitation(") string ")"',
            r'string ::= "\"" ([^"\\\x00-\x1f] | "\\" ["\\nrt])* "\""',
        ]
        if self.composed:
            rules += ['column ::= "item" [1-8]', 'columns ::= column (", " column){0,7}',
                      'row ::= string | "(" string (", " string){1,7} ")"',
                      'rows ::= "[" row (", " row){0,31} "]"']
        # Generate block structure, indentation and handler-only propagation in the
        # grammar itself. The Intent reader remains the authority for deep graphs.
        def block(depth, retrying=False):
            name = f"block-{depth}" + ("-iteration" if retrying else "")
            if name in generated:
                return name
            generated.add(name)
            indent = "    " * depth
            head = literal(indent) + " " if indent else ""
            forms = [head + "(invocation | assignment)"]
            if depth < 5:
                if self.iterate and depth <= 1:
                    forms.append(literal(indent + "for ") + ' columns " in " rows ' + literal(":\n") + " " + block(depth + 1, retrying))
                if "repeat" in self.controls and not retrying:
                    for handle in self.source_retries:
                        forms.append(literal(indent + "with " + handle + "():\n") + " " + block(depth + 1, True))
                    forms.append(literal(indent + "with retry(attempts=") +
                                 ' integer ", delay=" integer ' + literal("):\n") + " " + block(depth + 1, True))
                if "failureHandler" in self.controls and not retrying:
                    inner = block(depth + 1)
                    forms.append(literal(indent + "try:\n") + " " + inner + " " +
                                 literal("\n" + indent + "except Failure:\n") + " " + inner +
                                 " " + literal("\n" + indent + "    raise") + "?")
                if "dataBranch" in self.controls:
                    inner = block(depth + 1, retrying)
                    forms.append(literal(indent + "if ") + ' variable "." identifier ' + literal(":\n") +
                                 " " + inner + " (" + literal("\n" + indent + "else:\n") + " " + inner + ")?")
            stmt = "statement-" + name
            rules.extend([stmt + " ::= " + " | ".join(forms), name + " ::= " + stmt + ' ("\\n" ' + stmt + ')*'])
            return name

        generated = set()
        launch = "with on_demand_start():\n" if self.source_review else "with manual():\n"
        outputs = {key for choice in self.choices.values() if choice.selector.get("uses")
                   for key in self.dialogue.actions[choice.selector["uses"]]["outputs"]}
        reference = 'variable ("." identifier)?'
        if self.composed:
            reference = 'variable' + (' ("." (' + alternatives(sorted(outputs)) + '))?' if outputs else '')
        # A repair can narrow copied values without restricting the prose used
        # for clarification, refusal or translation. Keep large inputs open and
        # let the ordinary reader check every expression against the request.
        source = "string"
        spans = repair_literals(self.dialogue) if source_literals else None
        if spans:
            source = "copied"
            rules.append("copied ::= " + alternatives(literal(x) for x in spans))
        copied = f"({source} | column)" if self.iterate else source
        forms = (["column"] if self.iterate else []) + [reference, f'"quote(" {source} ")"']
        atoms = sorted(self.dialogue.arguments.atoms)
        # With a long request the checked quote form still accepts every source span.
        if not spans and atoms and sum(len(x) + 1 for x in atoms) <= 12000:
            forms.append("atom")
            rules.append("atom ::= " + alternatives(literal(x) for x in atoms))
        if self.dialogue.arguments.context:
            forms.append('"context(" string ")"')
        if self.composed and any(re.search(r"\{[A-Za-z][A-Za-z0-9_]*\}", text) for text in self.dialogue.arguments.texts):
            forms.append('"fill(" string (", " identifier "=" ' + copied + ')+ ")"')
        if self.composed:
            forms.append(source)
            forms.append('"words(" ' + copied + ' (", " ' + copied + ')+ ")"')
            rules.append("operand ::= " + " | ".join(forms))
            if self.source_review:
                forms.append(f'"term(" {source} ", " string ")"')
            elif self.terms:
                # Only an independent inventory supplies terms before drafting.
                # The vocabulary of a rejected sketch is never pre-approved.
                forms.append('"term(" (' + alternatives(literal(k) for k in sorted(self.terms)) + ') ")"')
        rules.append("value ::= " + " | ".join(forms))
        calls = []
        portable = {}
        for i, (handle, (name, choice, number, fixed)) in enumerate(self.author_calls().items()):
            bound = "uses" in choice.selector and number is None
            start = "action(" + literal(name) if bound else handle + "("
            if self.composed:
                translatable = self.translatable_fields(choice)
                fields = [literal(key + "=") + (" value" if key in translatable else " operand")
                          for key in sorted(choice.fields.keys() - fixed.keys())]
                if choice.selector.get("uses"):
                    types = self.public_system_inputs(choice)
                    if types:
                        value = 'string'
                        if self.dialogue.arguments.context:
                            value = '(string | "context(" string ")")'
                        config = "(" + alternatives(sorted(types)) + ') "=" ' + value
                        fields.append('"system=using(" ' + config + ' (", " ' + config + ')* ")"')
                if fields:
                    rule = f"field-{i}"
                    rules.append(rule + " ::= " + " | ".join(fields))
                    prefix = '", " ' if bound else ""
                    # Source order is unrestricted. Required and repeated values are
                    # validated on the parsed call after resolving its occurrence.
                    calls.append(literal(start) + " (" + prefix + rule + ' (", " ' + rule + ')*)? ")"')
                else:
                    calls.append(literal(start + ")"))
                if not choice.selector.get("uses") and number is None:
                    portable[name] = calls[-1]
                continue
            if choice.fields:
                field = f"arg-{i}"
                rules.append(field + " ::= (" + alternatives(sorted(choice.fields)) + ') "=" value')
                args = ('", " ' if bound else "") + field
                if len(choice.fields) > 1:
                    args += ' (", " ' + field + ')*'
                group = "(" + args + ")" + ("" if choice.required else "?")
                calls.append(literal(start) + " " + group + ' ")"')
            else:
                calls.append(literal(start + ")"))
        for name, route in self.source_calls.items():
            if route.binding not in self.choices:
                continue
            if not route.slots:
                calls.append(literal(name + "()"))
                continue
            argument = "(" + alternatives(route.slots) + ') "=" ' + copied
            calls.append(literal(name + "(") + " " + argument + ' (", " ' + argument + ')* ")"')
        rules.append("invocation ::= " + " | ".join(calls))
        manual = "manualLaunch" in self.controls
        body = confirmed_body(program, portable, manual) if program and self.source_review else None
        if body is None:
            body = literal(launch) + " " + block(1) if manual else block(0)
        rules.append('root ::= (' + body + ' | decision) "\\n"?')
        return "\n".join(rules)

    def read(self, text, *, optional_literals=None, reviewed_literals=None, capture_layout=None):
        # The registry is shared with the dialogue. Roll it back in place if
        # any later field, operation or control invalidates the entire sketch.
        previous = dict(self.terms)
        try:
            return self._read(text, optional_literals=optional_literals, reviewed_literals=reviewed_literals,
                              capture_layout=capture_layout)
        except (ValueError, KeyError):
            self.terms.clear()
            self.terms.update(previous)
            raise

    def _read(self, text, *, optional_literals, reviewed_literals, capture_layout):
        # Fences are a presentation choice. Never extract a program from surrounding prose.
        text = text.strip()
        fence = re.fullmatch(r'```(?:python)?\s*\n(.*?)\n```', text, re.DOTALL)
        if fence:
            text = fence[1]
        try:
            body = ast.parse(text, mode="exec").body
        except (SyntaxError, RecursionError) as exc:
            raise ValueError("The workflow sketch contains an invalid statement.") from exc
        if len(body) == 1 and isinstance(body[0], ast.Expr) and isinstance(call := body[0].value, ast.Call):
            if isinstance(call.func, ast.Name) and call.func.id in {"question", "limitation"}:
                if len(call.args) != 1 or call.keywords:
                    raise ValueError("Expected a single question or limitation.")
                return terminal({call.func.id: self.text(call.args[0])}, self.dialogue.arguments.texts)

        if self.composed:
            body = source_declarations(body, self.dialogue.arguments)
        self.handler_template = None
        if self.iterate and any(isinstance(node, ast.For) for stmt in body for node in ast.walk(stmt)):
            def handlers(statements):
                for stmt in statements:
                    if isinstance(stmt, ast.Try) and len(stmt.handlers) == 1:
                        arm = stmt.handlers[0].body
                        propagates = isinstance(arm[-1], ast.Raise)
                        if len(arm) > 1 or not propagates:
                            yield "propagate" if propagates else "recover"
                        yield from handlers(stmt.body)
                        yield from handlers(arm)
                    elif isinstance(stmt, (ast.With, ast.For, ast.If)):
                        yield from handlers(stmt.body)
                        yield from handlers(getattr(stmt, "orelse", []))
            self.handler_template = list(handlers(body))
        calls = self.author_calls()
        call_count = 0
        optional_references = set()
        occurrences = Counter()
        capability_counts, producers = Counter(), {}
        controls = set()
        manual = len(body) == 1 and (self.manager(body[0], "manual") or
                                    self.composed and self.manager(body[0], "on_demand_start"))
        if manual:
            controls.add("manualLaunch")
            context = body[0].items[0].context_expr
            if context.args or context.keywords:
                raise ValueError("A manual trigger takes no parameters.")
            body = body[0].body
            if self.composed:
                body = source_declarations(body, self.dialogue.arguments)
        errors = []
        count = 0

        def group(stmts, depth=0, aliases=None):
            nonlocal count, call_count
            if aliases is None:
                aliases = {}
            if depth > MAX_DEPTH:
                raise ValueError("The workflow exceeds the nesting limit.")
            result = []
            for stmt in stmts:
                count += 1
                if count > MAX_STATEMENTS:
                    raise ValueError("The workflow exceeds the statement limit.")
                if self.iterate and isinstance(stmt, ast.For):
                    for row in records(stmt, self.dialogue.arguments):
                        result.extend(group(Substitution(row).statements(stmt.body), depth + 1, aliases.copy()))
                elif handle := next((name for name in self.source_retries if self.manager(stmt, name)), None):
                    call = stmt.items[0].context_expr
                    if call.args or call.keywords:
                        raise ValueError("A source-bound retry already has fixed bounds.")
                    controls.add("repeat")
                    attempts, delay = self.source_retries[handle]
                    result.append(Region(group(stmt.body, depth + 1, aliases.copy()), retry=(attempts, delay)))
                elif self.manager(stmt, "retry"):
                    controls.add("repeat")
                    call = stmt.items[0].context_expr
                    args = self.keywords(call)
                    if call.args or args.keys() != {"attempts", "delay"}:
                        raise ValueError("A retry needs total attempts and delay in seconds.")
                    result.append(Region(group(stmt.body, depth + 1, aliases.copy()),
                                         retry=(self.integer(args["attempts"]), self.integer(args["delay"]))))
                elif isinstance(stmt, ast.Try):
                    if len(stmt.handlers) != 1 or stmt.finalbody or stmt.orelse:
                        raise ValueError("Expected a single failure handler.")
                    handler, = stmt.handlers
                    if not isinstance(handler.type, ast.Name) or handler.type.id != "Failure" or handler.name:
                        raise ValueError("Expected except Failure: without a binding.")
                    last = handler.body[-1]
                    propagate = isinstance(last, ast.Raise) and last.exc is None and last.cause is None
                    if propagate and len(handler.body) == 1:
                        result.extend(group(stmt.body, depth + 1, aliases))
                        continue
                    controls.add("failureHandler")
                    result.append(Region(group(stmt.body, depth + 1, aliases.copy()),
                                         group(handler.body[:-1] if propagate else handler.body, depth + 1, aliases.copy()),
                                         "propagate" if propagate else "recover"))
                elif isinstance(stmt, ast.If):
                    controls.add("dataBranch")
                    result.append(Branch(self.reference(stmt.test, aliases), group(stmt.body, depth + 1, aliases.copy()),
                                         group(stmt.orelse, depth + 1, aliases.copy())))
                else:
                    if not isinstance(stmt, (ast.Assign, ast.Expr)) or not isinstance(stmt.value, ast.Call):
                        raise ValueError("Only catalog calls and declared workflow controls are supported.")
                    call = stmt.value
                    if not isinstance(call.func, ast.Name):
                        raise ValueError("Expected a catalog operation.")
                    name = call.func.id
                    if name in self.source_calls:
                        call = self.source_calls[name].expand(call)
                        name = call.func.id
                    if name == "action" and len(call.args) == 1:
                        name = self.text(call.args[0])
                    elif call.args:
                        portable = self.choices.get(name)
                        field = self.shorthand_field(portable) if self.source_review and portable else None
                        if len(call.args) != 1 or field is None:
                            raise ValueError(f"{name} requires unambiguous named arguments.")
                        if any(keyword.arg == field for keyword in call.keywords):
                            raise ConflictingUnaryOperand(text, call, field)
                        call = ast.Call(func=call.func, args=[], keywords=[
                            ast.keyword(arg=field, value=call.args[0]), *call.keywords])
                    called = calls.get(name)
                    anchor = None
                    if called is not None:
                        name, _, anchor, _ = called
                    choice = self.choices.get(name)
                    if choice is None:
                        raise ValueError(f"Unknown catalog operation {name!r}.")
                    if self.source_review and not choice.selector.get("uses"):
                        name, choice = self.endpoint_binding(name, choice, call)
                    call_count += 1
                    key = f"s{call_count}"
                    params = {}
                    actual = self.keywords(call)
                    config = self.system_arguments(choice, actual) if self.composed and choice.selector.get("uses") else {}
                    localizable = self.translatable_fields(choice)
                    for field, expr in actual.items():
                        if field not in choice.fields:
                            errors.append(f"{name} has no field {field!r}.")
                            continue
                        reviewing = field not in choice.required and (
                            optional_literals is not None or (key, field) in (reviewed_literals or {}))
                        try:
                            value = self.value(expr, aliases, allow_term=field in localizable, review_term=reviewing)
                        except ValueError:
                            simple_ref = isinstance(expr, ast.Name) or (isinstance(expr, ast.Attribute)
                                                                        and isinstance(expr.value, ast.Name))
                            if not simple_ref or not reviewing:
                                raise
                            value = {"from": None}
                        if "from" in value and reviewing:
                            optional_references.add((key, field))
                        if field == "path" and self.source_calls:
                            value = grounded_request_path(self.source_calls, name, actual.get("method"),
                                                          self.validated_config(choice, config) if config else {},
                                                          value, self.dialogue.arguments)
                        if reviewed_literals is not None and (key, field) in reviewed_literals and "from" not in value:
                            if field in choice.required or value.keys() not in ({"quote"}, {"words"}, {"parts", "cells"}, {"template", "bindings"}):
                                raise ValueError("Only optional source operands may be rebound by input review.")
                            value = reviewed_literals[key, field]
                            if value is None:
                                continue
                        if ("parts" in value and self.display_roles.get((name, field)) in
                                {"notificationSubject", "notificationBody"}):
                            value = self.display_interpolation(value)
                        if "term" in value:
                            source = value["term"]
                            if field not in localizable or source not in self.terms:
                                raise ValueError("A translated term can only describe a declared semantic operand.")
                            value = {"sourceTerm": source}
                        if "from" not in value:
                            candidate = None
                            copied = value.keys() in ({"quote"}, {"words"}, {"parts", "cells"}, {"template", "bindings"})
                            if optional_literals is not None and field not in choice.required and copied:
                                candidate = {"operation": name, "field": field}
                            try:
                                resolved = self.dialogue.argument_value(choice, field, value)
                                if candidate is not None and value.keys() == {"quote"}:
                                    candidate["value"] = resolved
                                    optional_literals[key, field] = candidate
                            except ValueError:
                                if candidate is not None:
                                    try:
                                        self.dialogue.arguments.resolve(value)
                                    except ValueError:
                                        # A model may drop the unit from a copied quantity. Offer only
                                        # complete original values for independent role selection.
                                        optional_literals[key, field] = candidate
                                        if value.keys() != {"quote"}:
                                            candidate["incompleteComposition"] = True
                                        magnitude = value.get("quote", "")
                                        if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", magnitude):
                                            unit = re.compile(re.escape(magnitude) + r"[A-Za-zµ%]{1,12}")
                                            candidate["quantities"] = sorted(atom for atom in self.dialogue.arguments.atoms
                                                                            if unit.fullmatch(atom))[:16]
                                        continue
                                errors.append(f"{name}.{field} needs an exact supplied value. Omit an unspecified optional field.")
                        params[field] = value
                    occurrences[name] += 1
                    if anchor is not None and occurrences[name] != anchor:
                        raise ValueError(f"{name} occurrence {anchor} is out of source order.")
                    supplied = self.source_operands.get((name, occurrences[name]), {})
                    capability = choice.selector["capability"]
                    capability_counts[capability] += 1
                    for field, value in supplied.items():
                        if "producer" in value:
                            identity = (value["producer"], value["occurrence"])
                            if identity not in producers:
                                raise ValueError(f"{name}.{field} needs earlier {identity[0]} occurrence {identity[1]}.")
                            suffix = "." + value["output"] if value["output"] else ""
                            value = {"from": producers[identity] + suffix}
                        # An independently extracted literal for this exact occurrence
                        # is available even when the sketch omits the keyword.
                        if field in params and params[field] != value:
                            try:
                                agrees = (self.dialogue.argument_value(choice, field, params[field]) ==
                                          self.dialogue.argument_value(choice, field, value))
                            except ValueError:
                                agrees = False
                            if not agrees:
                                errors.append(f"{name} occurrence {occurrences[name]}.{field} has source evidence {value}.")
                        params[field] = value
                    producers[capability, capability_counts[capability]] = key
                    missing = set(choice.required) - params.keys()
                    if missing:
                        errors.append(f"{name} requires {', '.join(sorted(missing))}.")
                    if isinstance(stmt, ast.Assign):
                        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                            raise ValueError("An operation result needs a single name.")
                        variable = stmt.targets[0].id
                        if variable in aliases and not self.source_review:
                            raise ValueError("Each operation result needs its own name.")
                        aliases[variable] = key
                    result.append(Call(name, arguments=params, system=config or None))
            return tuple(result)

        operations = group(body)
        if any(occurrences[name] < index for name, index in self.source_operands):
            errors.append("An operation occurrence with explicit source operands is missing.")
        if self.scoped and controls != self.controls:
            errors.append(f"Expected controls {sorted(self.controls)} but found {sorted(controls)}.")
        if errors:
            raise ValueError(" ".join(dict.fromkeys(errors)))
        plan, fields, system_config = operation_plan(self, operations, manual=bool(manual))
        # Only a genuinely unavailable OPTIONAL reference can enter the source review.
        # A required value, a valid producer, and arbitrary expressions keep their ordinary semantics.
        for key, field in sorted(optional_references):
            slot = plan.slots[key]
            binding = (key, field)
            supplied = fields[key].get(field)
            if not isinstance(supplied, dict) or supplied.keys() != {"from"}:
                continue
            if supplied["from"] in plan.sources(slot, field):
                if binding in (reviewed_literals or {}):
                    raise ValueError("A valid operation result cannot be replaced by optional input review.")
                continue
            if optional_literals is not None:
                optional_literals[binding] = {"operation": slot.choice.selector["capability"], "field": field,
                                              "unavailableResult": True}
                del fields[key][field]
            elif binding in (reviewed_literals or {}):
                replacement = reviewed_literals[binding]
                if replacement is None:
                    del fields[key][field]
                else:
                    fields[key][field] = replacement
        if optional_literals is not None:
            for (key, field), row in optional_literals.items():
                slot = plan.slots[key]
                if "value" not in row:
                    row["results"] = {ref: plan.slots[ref.partition(".")[0]].choice.selector["capability"]
                                      for ref in plan.sources(slot, field)}
        proposal = plan.reply(fields, system_config=system_config)
        if capture_layout is not None:
            capture_layout.update(plan=plan, fields=fields)
        return proposal

    def endpoint_binding(self, name, portable, call):
        """Resolve a unique compatible action only when the call itself supplies its public endpoint."""
        args = self.keywords(call)
        endpoints = set()
        for field, node in args.items():
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                address = urlsplit(node.value) if "://" in node.value else None
                if address and address.scheme and address.hostname:
                    self.dialogue.arguments.resolve({"quote": node.value})
                    endpoints.add(field)
        system = args.get("system")
        config = (self.keywords(system) if isinstance(system, ast.Call) and isinstance(system.func, ast.Name)
                  and system.func.id == "using" and not system.args else {})
        candidates = []
        fields = args.keys() - {"system"}
        for label, choice in self.dialogue.choices.items():
            if not choice.selector.get("uses") or choice.selector["capability"] != portable.selector["capability"]:
                continue
            public = self.public_system_inputs(choice)
            public_only = fields - choice.fields.keys()
            if not set(choice.required) <= fields or not public_only <= public.keys() or not config.keys() <= public.keys():
                continue
            if public_only or config or endpoints & public.keys():
                candidates.append((label, choice))
        return candidates[0] if len(candidates) == 1 else (name, portable)

    def public_system_inputs(self, choice):
        action = self.dialogue.actions[choice.selector["uses"]]
        return action.get("publicSystemInputs", {}).get(choice.selector["systemType"], {})

    def system_arguments(self, choice, actual):
        explicit = actual.pop("system", None)
        config = self.system_config(choice, explicit) if explicit is not None else {}
        if self.source_review:
            public = self.public_system_inputs(choice)
            for field in list(actual):
                if field in choice.fields or field not in public:
                    continue
                node = actual.pop(field)
                value = self.value(node, {})
                if value.keys() not in ({"quote"}, {"context"}):
                    raise ValueError(f"{field} requires a supplied public configuration literal.")
                resolved = self.dialogue.argument_value(replace(choice, fields=public), field, value)
                if field in config and self.dialogue.argument_value(replace(choice, fields=public), field, config[field]) != resolved:
                    raise ValueError(f"Conflicting public configuration for {field}.")
                config[field] = value
        return config

    def system_config(self, choice, expr):
        if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Name) or expr.func.id != "using" or expr.args:
            raise ValueError("A bound operation requires using(...) with public system inputs.")
        params = {k: self.value(node, {}) for k, node in self.keywords(expr).items()}
        if not params:
            raise ValueError("Unknown or private system configuration field.")
        return params

    def validated_config(self, choice, params):
        types = self.public_system_inputs(choice)
        if not params or not params.keys() <= types.keys():
            raise ValueError("Unknown or private system configuration field.")
        config_choice = replace(choice, fields=types)
        config = {}
        for key, value in params.items():
            if not isinstance(value, dict) or value.keys() not in ({"quote"}, {"context"}):
                raise ValueError("A system input requires supplied literal data.")
            config[key] = self.dialogue.argument_value(config_choice, key, value)
        return config

    @staticmethod
    def manager(stmt, name):
        if not isinstance(stmt, ast.With) or len(stmt.items) != 1:
            return False
        item, = stmt.items
        call = item.context_expr
        return (item.optional_vars is None and isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name) and call.func.id == name)

    @staticmethod
    def keywords(call):
        fields = {}
        for keyword in call.keywords:
            if keyword.arg is None:
                raise ValueError("Expected named parameters.")
            existing = fields.get(keyword.arg)
            if existing is not None and ast.dump(existing) != ast.dump(keyword.value):
                raise ValueError(f"Conflicting values for parameter {keyword.arg!r}.")
            # Identical data occasionally repeats in a model sketch. A single
            # binding carries exactly the same operand into the Intent.
            fields[keyword.arg] = keyword.value
        return fields

    @staticmethod
    def text(expr):
        if not isinstance(expr, ast.Constant) or not isinstance(expr.value, str) or not expr.value.strip():
            raise ValueError("Expected literal text.")
        return expr.value

    @staticmethod
    def integer(expr):
        if not isinstance(expr, ast.Constant) or type(expr.value) is not int:
            raise ValueError("Expected an integer retry bound.")
        return expr.value

    @staticmethod
    def reference(expr, aliases):
        root = expr.value if isinstance(expr, ast.Attribute) else expr
        if not isinstance(root, ast.Name) or root.id not in aliases:
            raise ValueError("Use an earlier result assigned in this scope. "
                             f"Available variables: {', '.join(aliases) or 'none'}. "
                             "Portable calls return the variable itself; installed actions expose declared fields.")
        return aliases[root.id] + ("." + expr.attr if isinstance(expr, ast.Attribute) else "")

    def display_interpolation(self, value):
        # Equivalent to words(...) only when the literal fragments preserve exactly one space between operands.
        parts = value["parts"]
        cells = value["cells"]
        if not cells or len(parts) != len(cells) + 1:
            return value
        sequence = [parts[0]]
        for cell, tail in zip(cells, parts[1:]):
            sequence.extend([cell, tail])
        words = [span.strip() for span in sequence if span.strip()]
        if len(words) >= 2 and " ".join(words) == "".join(sequence):
            return {"words": [{"quote": word} for word in words]}
        return value

    def value(self, expr, aliases, *, allow_term=False, review_term=False):
        if self.composed and isinstance(expr, ast.JoinedStr):
            parts, cells = [""], []
            for part in expr.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    parts[-1] += part.value
                elif isinstance(part, ast.FormattedValue) and part.conversion == -1 and part.format_spec is None:
                    cells.append(self.text(part.value))
                    parts.append("")
                else:
                    raise ValueError("Interpolation accepts only literal source-record values.")
            return {"parts": parts, "cells": cells}
        if (self.composed and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute)
                and expr.func.attr == "format" and not expr.args):
            return {"template": self.text(expr.func.value), "bindings": {
                key: {"quote": source_cell(node, self.dialogue.arguments).value} for key, node in self.keywords(expr).items()}}
        if self.composed and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            if expr.func.id == "term" and not allow_term:
                raise ValueError("A translated term can only describe a declared semantic operand.")
            if self.source_review and expr.func.id == "term" and len(expr.args) == 2 and not expr.keywords:
                source, state = map(self.text, expr.args)
                if not re.fullmatch(r"[a-zA-Z]+(?:[ -][a-zA-Z]+){0,4}", state):
                    raise ValueError("A translated expected state requires a short English term.")
                if review_term and not self.dialogue.arguments.contains_phrase(source):
                    # An unsupported translation contributes no meaning. The ordinary
                    # optional literal review must resolve the missing source independently.
                    return {"quote": literal_value(source)}
                self.dialogue.arguments.resolve({"quote": source})
                if source in self.terms and self.terms[source] != state:
                    raise ValueError("Conflicting translations of the same semantic state.")
                self.terms[source] = state
                return {"term": source}
            if expr.func.id == "term" and len(expr.args) == 1 and not expr.keywords:
                return {"term": self.text(expr.args[0])}
            if expr.func.id == "fill" and len(expr.args) == 1:
                return {"template": self.text(expr.args[0]), "bindings": {
                    key: {"quote": source_cell(node, self.dialogue.arguments).value} for key, node in self.keywords(expr).items()}}
            if expr.func.id == "words" and not expr.keywords:
                return {"words": [{"quote": self.text(node)} for node in expr.args]}
        if isinstance(expr, ast.Constant):
            raw = expr.value
            if type(raw) in {bool, int, float}:
                raw = json.dumps(raw, allow_nan=False)
            if isinstance(raw, str):
                return {"quote": raw}
        if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id in {"context", "quote"}
                and len(expr.args) == 1 and not expr.keywords):
            return {expr.func.id: self.text(expr.args[0])}
        return {"from": self.reference(expr, aliases)}
