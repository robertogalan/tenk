"""Arithmetic for answers. The model names inputs and writes a formula. Only this code computes."""

import ast
import operator
from collections.abc import Callable

OPERATORS: dict[type, Callable] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
FUNCTIONS: dict[str, Callable] = {
    "avg": lambda *v: sum(v) / len(v),
    "sum": lambda *v: sum(v),
    "min": min,
    "max": max,
    "abs": abs,
}
# Any other number in a formula has to come from a source.
CONSTANTS = {0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 100, 360, 365, 366, 1000, 1_000_000}


class CalcError(ValueError):
    pass


def evaluate(expression: str, values: dict[str, float]) -> float:
    if len(expression) > 500:
        raise CalcError("formula is too long")
    try:
        tree = ast.parse(expression, mode="eval")
        return float(_visit(tree.body, values))
    except CalcError:
        raise
    except (ArithmeticError, SyntaxError, TypeError, ValueError, RecursionError) as error:
        raise CalcError(f"formula failed: {error}") from error


def _visit(node: ast.AST, values: dict[str, float]) -> float:
    match node:
        case ast.Constant(value=value) if isinstance(value, int | float) and not isinstance(value, bool):
            if value not in CONSTANTS:
                raise CalcError(f"{value} is not a named input")
            return value
        case ast.Name(id=name):
            if name not in values:
                raise CalcError(f"unknown input {name}")
            return values[name]
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_visit(operand, values)
        case ast.BinOp(left=left, op=op, right=right) if type(op) in OPERATORS:
            a, b = _visit(left, values), _visit(right, values)
            if isinstance(op, ast.Pow) and abs(b) > 10:
                raise CalcError("power is too large")
            return OPERATORS[type(op)](a, b)
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in FUNCTIONS and args:
            return FUNCTIONS[name](*(_visit(a, values) for a in args))
    raise CalcError("only + - * / **, avg, sum, min, max and abs are allowed")
