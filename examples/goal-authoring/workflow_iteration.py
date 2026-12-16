# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Finite expansion over copied source records. No Python code from the request is run."""
import ast
import copy
import json
import re


def source_cell(node, arguments):
    if not isinstance(node, ast.Constant) or type(node.value) not in (str, int, bool):
        raise ValueError("A source record cell must be a supplied scalar literal.")
    value = node.value if isinstance(node.value, str) else json.dumps(node.value)
    if value not in arguments.templates:
        arguments.resolve({"quote": value})
    return ast.Constant(value=value)


def source_declarations(body, arguments):
    """Expand immutable source data declared before the first operation, without evaluating expressions."""
    constants = {}
    for index, stmt in enumerate(body):
        if not (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name)
                and isinstance(stmt.value, (ast.Constant, ast.List, ast.Tuple))):
            break
        name = stmt.targets[0].id
        if name in constants or len(constants) >= 32:
            raise ValueError("Expected distinct source declarations within the workflow limit.")
        # A later table may reuse a previously declared scalar. Substitute only
        # validated immutable declarations, then validate every resulting cell.
        value = Substitution(constants).visit(copy.deepcopy(stmt.value))
        if isinstance(value, ast.Constant):
            constants[name] = source_cell(value, arguments)
        else:
            if not 1 <= len(value.elts) <= 32:
                raise ValueError("Expected one to thirty-two source records.")
            for row in value.elts:
                cells = row.elts if isinstance(row, (ast.List, ast.Tuple)) else [row]
                if not 1 <= len(cells) <= 8:
                    raise ValueError("Expected one to eight source columns.")
                for cell in cells:
                    source_cell(cell, arguments)
            constants[name] = value
    else:
        index = len(body)
    if not constants:
        return body

    class ResolveConstants(Substitution):
        def visit_For(self, node):
            return self.generic_visit(node)

    return ResolveConstants(constants).statements(body[index:])


def records(statement, arguments):
    if isinstance(statement.iter, ast.Call) and isinstance(statement.iter.func, ast.Name) and statement.iter.func.id == "range":
        raise ValueError("A numeric retry uses with retry(attempts=N, delay=S):, not source-record iteration. "
                         "Put an exhaustion handler around the complete retry.")
    target = statement.target
    columns = target.elts if isinstance(target, (ast.List, ast.Tuple)) else [target]
    if (statement.orelse or not 1 <= len(columns) <= 8 or
            not all(isinstance(item, ast.Name) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", item.id) for item in columns)):
        raise ValueError("Iteration requires one to eight simple column names.")
    names = [item.id for item in columns]
    rows = statement.iter
    if len(set(names)) != len(names) or not isinstance(rows, (ast.List, ast.Tuple)) or not 1 <= len(rows.elts) <= 32:
        raise ValueError("Expected one to thirty-two explicit source records and distinct column names.")
    for row in rows.elts:
        cells = row.elts if isinstance(row, (ast.List, ast.Tuple)) else [row]
        if len(cells) != len(names):
            raise ValueError("Every record needs a supplied literal for each column.")
        yield {name: source_cell(cell, arguments) for name, cell in zip(names, cells)}


class Substitution(ast.NodeTransformer):
    def __init__(self, row):
        self.row = row

    def visit_Name(self, node):
        if node.id not in self.row:
            return node
        if not isinstance(node.ctx, ast.Load):
            raise ValueError("A source record column cannot be reassigned.")
        return self.row[node.id]

    def visit_For(self, node):
        raise ValueError("Nested source-record iteration is unsupported.")

    def statements(self, group):
        return [self.visit(copy.deepcopy(node)) for node in group]
