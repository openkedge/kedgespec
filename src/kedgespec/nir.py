"""The typed normative intermediate representation and semantic validation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TypedDict

from .expressions import TRUE, Expression, boolean_expression
from .serialization import ValidationError, check_json, digest, validate_structure


class Action(TypedDict):
    principal: str
    type: str
    resource: str
    scope: str


@dataclass(frozen=True)
class Selector:
    principals: frozenset[str]
    actions: frozenset[str]
    resources: frozenset[str]
    scopes: frozenset[str]

    def matches(self, action: Action) -> bool:
        return all(
            value in choices or "*" in choices
            for value, choices in (
                (action["principal"], self.principals),
                (action["type"], self.actions),
                (action["resource"], self.resources),
                (action["scope"], self.scopes),
            )
        )


class RequirementKind(StrEnum):
    RESERVATION = "reservation"
    APPROVAL = "approval"
    FRESH_EVIDENCE = "fresh_evidence"
    TARGET_PRECONDITION = "target_precondition"


@dataclass(frozen=True)
class Requirement:
    id: str
    kind: RequirementKind
    description: str


@dataclass(frozen=True)
class Mandate:
    id: str
    selector: Selector
    when: Expression
    requirements: tuple[Requirement, ...]


class HardModality(StrEnum):
    MUST = "MUST"
    MUST_NOT = "MUST_NOT"


@dataclass(frozen=True)
class HardPolicy:
    id: str
    selector: Selector
    when: Expression
    requirements: tuple[Requirement, ...]
    modality: HardModality
    condition: Expression


class TenetModality(StrEnum):
    SHOULD = "SHOULD"
    SHOULD_NOT = "SHOULD_NOT"


@dataclass(frozen=True)
class PreferencePatterns:
    prefer: Expression
    over: Expression


@dataclass(frozen=True)
class Tenet:
    id: str
    modality: TenetModality
    when: Expression
    exceptions: tuple[Expression, ...]
    patterns: PreferencePatterns | None
    advisory: str | None
    delegated_judgment: str | None
    deviation_justification: str | None


@dataclass(frozen=True)
class Obligation:
    id: str
    trigger: Selector
    outcome: str
    deadline_seconds: int
    responsible_principal: str | None
    violation_disposition: str


@dataclass(frozen=True)
class Governance:
    revision: str
    digest: str
    facts: Mapping[str, str]
    mandates: tuple[Mandate, ...]
    hard_policies: tuple[HardPolicy, ...]
    tenets: tuple[Tenet, ...]
    obligations: tuple[Obligation, ...]


def _unique(ids: Iterable[str], label: str) -> None:
    seen = set()
    for identifier in ids:
        if identifier in seen:
            raise ValidationError(f"duplicate {label} {identifier!r}")
        seen.add(identifier)


def _selector(raw: dict) -> Selector:
    for dimension, choices in raw.items():
        if "*" in choices and len(choices) != 1:
            raise ValidationError(f"wildcard must stand alone in selector.{dimension}")
    return Selector(
        **{dimension: frozenset(choices) for dimension, choices in raw.items()}
    )


def _requirements(raw: dict) -> tuple[Requirement, ...]:
    requirements = tuple(
        Requirement(item["id"], RequirementKind(item["kind"]), item["description"])
        for item in raw.get("requirements", ())
    )
    _unique((item.id for item in requirements), "requirement ID")
    return requirements


def load_governance(document: dict) -> Governance:
    check_json(document)
    validate_structure("nir", document)
    facts = MappingProxyType(dict(document["facts"]))
    groups = ("mandates", "hard_policies", "tenets", "obligations")
    _unique((rule["id"] for group in groups for rule in document[group]), "rule ID")

    def expression(rule_id: str, field: str, raw: dict) -> Expression:
        try:
            return boolean_expression(raw, facts)
        except ValidationError as exc:
            raise ValidationError(f"rule {rule_id!r}, {field}: {exc}") from exc

    def guard(rule: dict) -> Expression:
        return expression(rule["id"], "when", rule["when"]) if "when" in rule else TRUE

    def tenet(rule: dict) -> Tenet:
        identifier = rule["id"]
        patterns = None
        if "prefer" in rule:
            patterns = PreferencePatterns(
                expression(identifier, "prefer", rule["prefer"]),
                expression(identifier, "over", rule["over"]),
            )
        return Tenet(
            identifier,
            TenetModality(rule["modality"]),
            guard(rule),
            tuple(
                expression(identifier, "exception", item)
                for item in rule.get("exceptions", ())
            ),
            patterns,
            rule.get("advisory"),
            rule.get("delegated_judgment"),
            rule.get("deviation_justification"),
        )

    mandates = tuple(
        Mandate(
            rule["id"], _selector(rule["selector"]), guard(rule), _requirements(rule)
        )
        for rule in document["mandates"]
    )
    hard_policies = tuple(
        HardPolicy(
            rule["id"],
            _selector(rule["selector"]),
            guard(rule),
            _requirements(rule),
            HardModality(rule["modality"]),
            expression(rule["id"], "condition", rule["condition"]),
        )
        for rule in document["hard_policies"]
    )
    tenets = tuple(tenet(rule) for rule in document["tenets"])
    obligations = tuple(
        Obligation(
            rule["id"],
            _selector(rule["trigger"]),
            rule["outcome"],
            int(rule["deadline_seconds"]),
            rule["responsible"].get("principal"),
            rule["violation_disposition"],
        )
        for rule in document["obligations"]
    )
    return Governance(
        document["revision"],
        digest(document),
        facts,
        mandates,
        hard_policies,
        tenets,
        obligations,
    )
