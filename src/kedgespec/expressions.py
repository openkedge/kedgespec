"""Static types and strong Kleene evaluation for the restricted expression tree."""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal, cast

from .serialization import ValidationError

if TYPE_CHECKING:
    from .nir import Action


class Unknown(Enum):
    VALUE = "unknown"


UNKNOWN = Unknown.VALUE
Truth = bool | Unknown
NUMBER_OPS = {
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}
BINARY_OPS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "in": lambda value, group: value in group,
    **NUMBER_OPS,
}


def value_matches(kind: str, value: Any) -> bool:
    if kind.endswith("_set"):
        scalar = kind.removesuffix("_set")
        return (
            type(value) is list
            and all(value_matches(scalar, item) for item in value)
            and len(set(value)) == len(value)
        )
    if kind == "integer":
        return type(value) is int and -(2**63) <= value < 2**63
    if kind == "number":
        return type(value) in (int, float)
    if kind == "boolean":
        return type(value) is bool
    if kind == "string":
        return type(value) is str
    return type(value) is str and bool(value)


def typed_value(kind: str, value: Any) -> Any:
    return frozenset(value) if kind.endswith("_set") else value


@dataclass(frozen=True)
class Expression:
    op: str
    kind: str
    operand: str | bool | int | float | frozenset | None = None
    args: tuple[Expression, ...] = ()

    def evaluate(self, fact: Callable[[str], Any], action: Action) -> Any:
        match self.op:
            case "literal":
                return self.operand
            case "fact":
                return fact(cast(str, self.operand))
            case "action":
                return action[cast(Literal["type", "principal", "scope"], self.operand)]
            case "resource":
                return action["resource"]

        values = [argument.evaluate(fact, action) for argument in self.args]
        match self.op:
            case "and":
                return conjunction(values)
            case "or":
                return disjunction(values)
            case "not":
                return negate(values[0])
        if UNKNOWN in values:
            return UNKNOWN
        return BINARY_OPS[self.op](*values)


def conjunction(values: list[Truth]) -> Truth:
    if any(value is False for value in values):
        return False
    return UNKNOWN if UNKNOWN in values else True


def disjunction(values: list[Truth]) -> Truth:
    if any(value is True for value in values):
        return True
    return UNKNOWN if UNKNOWN in values else False


def negate(value: Truth) -> Truth:
    return UNKNOWN if value is UNKNOWN else not value


TRUE = Expression("literal", "boolean", True)


def parse_expression(raw: dict, facts: Mapping[str, str]) -> Expression:
    op = raw["op"]
    match op:
        case "literal":
            kind = raw["type"]
            value = raw["value"]
            if not value_matches(kind, value):
                raise ValidationError(f"invalid {kind} literal")
            return Expression(op, kind, typed_value(kind, value))
        case "fact":
            name = raw["name"]
            if name not in facts:
                raise ValidationError(f"undeclared fact {name!r}")
            return Expression(op, facts[name], name)
        case "action":
            field = raw["field"]
            return Expression(op, "action_type" if field == "type" else "string", field)
        case "resource":
            return Expression(op, "resource_id", "id")

    children = [raw["arg"]] if op == "not" else raw["args"]
    args = tuple(parse_expression(child, facts) for child in children)
    kinds = tuple(arg.kind for arg in args)
    if op in {"and", "or", "not"}:
        valid = all(kind == "boolean" for kind in kinds)
    elif op in NUMBER_OPS:
        valid = kinds in {("number", "number"), ("integer", "integer")}
    elif op == "in":
        valid = not kinds[0].endswith("_set") and kinds[1] == f"{kinds[0]}_set"
    else:  # eq, ne
        valid = kinds[0] == kinds[1]
    if not valid:
        raise ValidationError(f"invalid operand types for {op}: {', '.join(kinds)}")
    return Expression(op, "boolean", args=args)


def boolean_expression(raw: dict, facts: Mapping[str, str]) -> Expression:
    expr = parse_expression(raw, facts)
    if expr.kind != "boolean":
        raise ValidationError(f"expected a boolean expression, got {expr.kind}")
    return expr


def expression_data(expr: Expression) -> dict:
    """Serialize a typed expression in the authoring tree vocabulary."""
    raw = {"op": expr.op}
    if expr.op == "literal":
        value = (
            sorted(expr.operand)
            if isinstance(expr.operand, frozenset)
            else expr.operand
        )
        return {**raw, "type": expr.kind, "value": value}
    if expr.op == "fact":
        return {**raw, "name": expr.operand}
    if expr.op in {"action", "resource"}:
        return {**raw, "field": expr.operand}
    if expr.op == "not":
        return {**raw, "arg": expression_data(expr.args[0])}
    return {**raw, "args": [expression_data(child) for child in expr.args]}
