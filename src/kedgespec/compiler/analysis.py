"""Rule-level analysis of the closed, stateless Cedar compilation fragment."""

from collections.abc import Iterator
from dataclasses import dataclass

from ..expressions import Expression
from ..nir import HardPolicy, Mandate, Selector

MandatoryRule = Mandate | HardPolicy
CEDAR_TYPES = {
    "boolean": "Boolean",
    "integer": "Long",
    "string": "String",
    "action_type": "String",
    "resource_id": "String",
}


@dataclass(frozen=True)
class RuleAnalysis:
    rule: MandatoryRule
    facts: tuple[str, ...]
    gaps: tuple[str, ...]


def walk(expression: Expression) -> Iterator[Expression]:
    yield expression
    for child in expression.args:
        yield from walk(child)


def analyze_rule(rule: MandatoryRule) -> RuleAnalysis:
    expressions = (
        (rule.when, rule.condition) if isinstance(rule, HardPolicy) else (rule.when,)
    )
    facts, gaps = set(), set()
    for expression in expressions:
        for node in walk(expression):
            if node.op == "fact":
                facts.add(str(node.operand))
            if node.kind.removesuffix("_set") not in CEDAR_TYPES:
                gaps.add(
                    f"Cedar does not implement {node.kind!r}. Declare bounded integer facts and literals in v0.2."
                )
            if (
                node.op == "literal"
                and isinstance(node.operand, frozenset)
                and not node.operand
            ):
                gaps.add(
                    "Empty set literals are outside the statically validated Cedar fragment."
                )
    return RuleAnalysis(rule, tuple(sorted(facts)), tuple(sorted(gaps)))


def selector_data(selector: Selector) -> dict[str, list[str]]:
    return {
        name: sorted(values)
        for name, values in (
            ("principals", selector.principals),
            ("actions", selector.actions),
            ("resources", selector.resources),
            ("scopes", selector.scopes),
        )
    }
