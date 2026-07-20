"""Safe expression evaluator for user-typed `condition` text params (first
consumer: `nodes/debug.py::AssertExecutor`; intentionally reusable later for
`while`/`wait-until`/`filter-data`, which share the exact same gap today —
none of them have a working evaluator either).

Never uses `eval()`/`exec()`. Parses the expression into a Python AST
(`ast.parse(expr, mode="eval")`) and walks it recursively, allowing only a
small whitelist of node types. `Attribute` access (`x.key`) is sugar for dict
lookup (`x["key"]`) -- NEVER real `getattr` -- so an expression can read
`variables.myVar` or `detectors.equal_levels` (both plain dicts pulled from
`WorkflowRun.context_data`) without any path to reach a real Python object's
attributes/methods (no `__class__`, no dunder anything). Function calls,
imports, comprehensions, lambdas, and any other AST node are rejected.
"""

from __future__ import annotations

import ast
import operator


class ExpressionError(Exception):
    """Raised for a disallowed construct or a lookup that fails against the
    provided variables — always a clear, user-facing message, never a raw
    Python traceback leaking implementation details."""


_COMPARE_OPS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def safe_eval(expression: str, variables: dict):
    """Evaluates `expression` against `variables` (a plain dict — typically
    `{"value": ..., "variables": ..., "detectors": ...}`). Raises
    `ExpressionError` for a syntax error, a disallowed construct, or an
    unresolvable name/key — never partially executes an expression."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ExpressionError(f"Invalid expression syntax: {exc}") from exc
    return _eval_node(tree.body, variables)


def _eval_node(node: ast.AST, variables: dict):
    if isinstance(node, ast.Constant):
        return node.value

    if isinstance(node, ast.Name):
        if node.id not in variables:
            raise ExpressionError(f"Unknown name: {node.id!r}")
        return variables[node.id]

    if isinstance(node, ast.Attribute):
        # Sugar for dict-key lookup only -- never a real getattr().
        target = _eval_node(node.value, variables)
        if not isinstance(target, dict):
            raise ExpressionError(f"Cannot access .{node.attr} on a non-object value")
        if node.attr not in target:
            raise ExpressionError(f"Unknown key: {node.attr!r}")
        return target[node.attr]

    if isinstance(node, ast.Subscript):
        target = _eval_node(node.value, variables)
        key = _eval_node(node.slice, variables)
        try:
            return target[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise ExpressionError(f"Invalid index/key {key!r}: {exc}") from exc

    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, variables)
        for op, comparator in zip(node.ops, node.comparators):
            op_type = type(op)
            if op_type not in _COMPARE_OPS:
                raise ExpressionError(f"Unsupported comparison operator: {op_type.__name__}")
            right = _eval_node(comparator, variables)
            if not _COMPARE_OPS[op_type](left, right):
                return False
            left = right
        return True

    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval_node(v, variables) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(_eval_node(v, variables) for v in node.values)
        raise ExpressionError(f"Unsupported boolean operator: {type(node.op).__name__}")

    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return not _eval_node(node.operand, variables)
        if isinstance(node.op, ast.USub):
            return -_eval_node(node.operand, variables)
        raise ExpressionError(f"Unsupported unary operator: {type(node.op).__name__}")

    if isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type not in _BIN_OPS:
            raise ExpressionError(f"Unsupported arithmetic operator: {op_type.__name__}")
        return _BIN_OPS[op_type](_eval_node(node.left, variables), _eval_node(node.right, variables))

    raise ExpressionError(f"Unsupported expression construct: {type(node).__name__}")
