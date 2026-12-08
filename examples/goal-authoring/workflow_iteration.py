"""Finite expansion over copied source records. No Python code from the request is run."""
import ast
import copy
import re


def records(statement, arguments):
    target = statement.target
    columns = target.elts if isinstance(target, ast.Tuple) else [target]
    if (statement.orelse or not 1 <= len(columns) <= 8 or
            not all(isinstance(item, ast.Name) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,47}", item.id) for item in columns)):
        raise ValueError("Iteration requires one to eight simple column names.")
    names = [item.id for item in columns]
    rows = statement.iter
    if len(set(names)) != len(names) or not isinstance(rows, (ast.List, ast.Tuple)) or not 1 <= len(rows.elts) <= 32:
        raise ValueError("Expected one to thirty-two explicit source records and distinct column names.")
    for row in rows.elts:
        cells = row.elts if isinstance(row, ast.Tuple) else [row]
        if len(cells) != len(names) or not all(isinstance(cell, ast.Constant) and isinstance(cell.value, str) for cell in cells):
            raise ValueError("Every record needs a supplied text literal for each column.")
        for cell in cells:
            arguments.resolve({"quote": cell.value})
        yield dict(zip(names, cells))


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
