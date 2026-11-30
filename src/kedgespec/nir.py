"""The typed normative intermediate representation and semantic validation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import TypedDict

from .expressions import (
    TRUE,
    Expression,
    boolean_expression,
    expression_data,
    parse_expression,
)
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
class FreshEvidence:
    fact: str
    subject: str
    max_age_seconds: int
    source_profile: str | None


@dataclass(frozen=True)
class Reservation:
    budget: str
    unit: str
    quantity: Expression
    scope: str


@dataclass(frozen=True)
class Approval:
    approval_type: str
    authority: str
    binding: str


@dataclass(frozen=True)
class TargetPrecondition:
    predicate: Expression
    scope: str
    boundary: str


RequirementPayload = FreshEvidence | Reservation | Approval | TargetPrecondition


@dataclass(frozen=True)
class Requirement:
    id: str
    kind: RequirementKind
    description: str | None
    payload: RequirementPayload | None = None


def requirement_payload_data(payload: RequirementPayload) -> dict:
    match payload:
        case FreshEvidence(fact, subject, max_age, profile):
            data = {"fact": fact, "subject": subject, "max_age_seconds": max_age}
            return data if profile is None else {**data, "source_profile": profile}
        case Reservation(budget, unit, quantity, scope):
            return {
                "budget": budget,
                "unit": unit,
                "quantity": expression_data(quantity),
                "scope": scope,
            }
        case Approval(approval_type, authority, binding):
            return {
                "approval_type": approval_type,
                "authority": authority,
                "binding": binding,
            }
        case TargetPrecondition(predicate, scope, boundary):
            return {
                "predicate": expression_data(predicate),
                "scope": scope,
                "boundary": boundary,
            }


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


MAX_QUANTITY = 2**53 - 1
AGGREGATE_VERSION = "0.6"


@dataclass(frozen=True)
class Budget:
    id: str
    scope: str
    unit: str
    limit: int
    accounting: str
    ttl_seconds: int
    release: str
    ceilings: Mapping[str, int]

    def to_dict(self) -> dict:
        return {**vars(self), "ceilings": dict(self.ceilings)}

    @property
    def digest(self) -> str:
        return digest(self.to_dict())


@dataclass(frozen=True)
class DurableDuty:
    evidence: str
    escalation_target: str


@dataclass(frozen=True)
class Obligation:
    id: str
    trigger: Selector
    outcome: str
    deadline_seconds: int
    responsible_principal: str | None
    violation_disposition: str
    durable: DurableDuty | None = None


@dataclass(frozen=True)
class Governance:
    revision: str
    digest: str
    facts: Mapping[str, str]
    mandates: tuple[Mandate, ...]
    hard_policies: tuple[HardPolicy, ...]
    tenets: tuple[Tenet, ...]
    obligations: tuple[Obligation, ...]
    version: str = "0.1"
    agent_disclosure: str = "full"
    budgets: Mapping[str, Budget] = field(default_factory=lambda: MappingProxyType({}))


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


def _payload(
    kind: RequirementKind, raw: dict, facts: Mapping[str, str]
) -> RequirementPayload:
    match kind:
        case RequirementKind.FRESH_EVIDENCE:
            if raw["fact"] not in facts:
                raise ValidationError(f"undeclared fact {raw['fact']!r}")
            if type(raw["max_age_seconds"]) is not int:
                raise ValidationError("fresh evidence age must be an integer")
            return FreshEvidence(
                raw["fact"],
                raw["subject"],
                raw["max_age_seconds"],
                raw.get("source_profile"),
            )
        case RequirementKind.RESERVATION:
            quantity = parse_expression(raw["quantity"], facts)
            if quantity.kind != "integer":
                raise ValidationError("reservation quantity must have type integer")
            if (
                quantity.op == "literal"
                and isinstance(quantity.operand, int)
                and quantity.operand <= 0
            ):
                raise ValidationError("reservation quantity must be positive")
            return Reservation(raw["budget"], raw["unit"], quantity, raw["scope"])
        case RequirementKind.APPROVAL:
            return Approval(**raw)
        case RequirementKind.TARGET_PRECONDITION:
            predicate = boolean_expression(raw["predicate"], facts)
            return TargetPrecondition(predicate, raw["scope"], raw["boundary"])


def _requirements(raw: dict, facts: Mapping[str, str]) -> tuple[Requirement, ...]:
    requirements = []
    for item in raw.get("requirements", ()):
        kind = RequirementKind(item["kind"])
        try:
            payload = (
                _payload(kind, item["payload"], facts) if "payload" in item else None
            )
        except ValidationError as exc:
            raise ValidationError(
                f"rule {raw['id']!r}, requirement {item['id']!r}: {exc}"
            ) from exc
        requirements.append(
            Requirement(item["id"], kind, item.get("description"), payload)
        )
    _unique((item.id for item in requirements), "requirement ID")
    return tuple(requirements)


def load_governance(document: dict) -> Governance:
    check_json(document)
    version = document.get("version", "0.1") if isinstance(document, dict) else "0.1"
    validate_structure("nir", document, version)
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
            rule["id"],
            _selector(rule["selector"]),
            guard(rule),
            _requirements(rule, facts),
        )
        for rule in document["mandates"]
    )
    hard_policies = tuple(
        HardPolicy(
            rule["id"],
            _selector(rule["selector"]),
            guard(rule),
            _requirements(rule, facts),
            HardModality(rule["modality"]),
            expression(rule["id"], "condition", rule["condition"]),
        )
        for rule in document["hard_policies"]
    )
    tenets = tuple(tenet(rule) for rule in document["tenets"])
    budget_rows = document.get("budgets", [])
    _unique((row["id"] for row in budget_rows), "budget ID")
    budgets = {}
    for row in budget_rows:
        amounts = [row["limit"], row["ttl_seconds"], *row["ceilings"].values()]
        if any(type(value) is not int for value in amounts):
            raise ValidationError(
                "budget limits, ceilings and leases require exact JSON integers"
            )
        if "*" in row["ceilings"] or any(
            cap > row["limit"] for cap in row["ceilings"].values()
        ):
            raise ValidationError(
                "delegated ceilings require named principals within the parent limit"
            )
        budgets[row["id"]] = Budget(
            **{**row, "ceilings": MappingProxyType(dict(row["ceilings"]))}
        )

    obligations = tuple(
        Obligation(
            rule["id"],
            _selector(rule["trigger"]),
            rule["outcome"],
            int(rule["deadline_seconds"]),
            rule["responsible"].get("principal"),
            rule["violation_disposition"],
            DurableDuty(**rule["durable"]) if "durable" in rule else None,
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
        version,
        document.get("disclosure", {}).get("agent_plane", "full"),
        MappingProxyType(budgets),
    )
