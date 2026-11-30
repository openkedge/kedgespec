"""Typed judgments and attributable derivation grounds."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Literal, TypedDict

from .nir import Action, Governance, RequirementKind
from .serialization import digest


class JudgmentType(StrEnum):
    FEASIBILITY = "feasibility"
    AUTHORIZATION = "authorization"
    PREFERENCE = "preference"
    OBLIGATION = "obligation"
    EVIDENCE_VALIDITY = "evidence_validity"
    EXECUTION_REQUIREMENTS = "execution_requirements"


class Verdict(StrEnum):
    FEASIBLE = "FEASIBLE_AT_SNAPSHOT"
    INFEASIBLE = "INFEASIBLE_AT_SNAPSHOT"
    UNDETERMINED = "UNDETERMINED"
    INVALID = "INVALID_EVIDENCE"
    VALID = "VALID_EVIDENCE"
    AUTHORIZED = "AUTHORIZED_AT_SNAPSHOT"
    NOT_AUTHORIZED = "NOT_AUTHORIZED"
    LEFT_PREFERRED = "LEFT_PREFERRED"
    RIGHT_PREFERRED = "RIGHT_PREFERRED"
    INCOMPARABLE = "INCOMPARABLE"
    CONFLICT = "CONFLICT"
    PENDING = "PENDING"
    SATISFIED = "SATISFIED"
    VIOLATED = "VIOLATED"
    NO_DUTIES = "NO_DUTIES"
    REQUIREMENTS_OUTSTANDING = "REQUIREMENTS_OUTSTANDING"
    NO_REQUIREMENTS = "NO_REQUIREMENTS"


class ProposalSubject(TypedDict):
    kind: Literal["proposal"]
    action: Action
    snapshot: str


class ComparisonSubject(TypedDict):
    kind: Literal["comparison"]
    left: Action
    right: Action
    left_snapshot: str
    right_snapshot: str


class DutySubject(TypedDict):
    kind: Literal["duty"]
    trace: str
    trigger: str
    responsible: str
    outcome: str


class TraceSubject(TypedDict):
    kind: Literal["trace"]
    trace: str


class SnapshotSubject(TypedDict):
    kind: Literal["snapshot"]
    snapshot: str


Subject = (
    ProposalSubject | ComparisonSubject | DutySubject | TraceSubject | SnapshotSubject
)


@dataclass(frozen=True, order=True)
class EvidenceReference:
    source: str
    id: str


@dataclass(frozen=True, order=True)
class ObservationReference:
    snapshot: str
    fact: str
    status: Literal["present", "missing", "invalid"]


@dataclass(frozen=True)
class OutstandingRequirement:
    id: str
    kind: RequirementKind
    description: str
    rule: str


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    rule: str | None = None

    def to_dict(self) -> dict:
        document = {"code": self.code, "message": self.message}
        if self.rule is not None:
            document["rule"] = self.rule
        return document


@dataclass
class Grounds:
    rules: set[str] = field(default_factory=set)
    observations: set[ObservationReference] = field(default_factory=set)
    evidence: set[EvidenceReference] = field(default_factory=set)
    diagnostics: list[Diagnostic] = field(default_factory=list)


@dataclass(frozen=True)
class TemporalScope:
    kind: Literal["snapshot", "comparison", "trace"]
    as_of: str
    start: str | None = None
    deadline: str | None = None


@dataclass(frozen=True)
class GovernanceReference:
    revision: str
    digest: str


@dataclass(frozen=True)
class Issuer:
    id: str
    kind: Literal["reference_evaluator", "agent", "provider"]


class Assurance(StrEnum):
    FORMAL_REFERENCE = "FORMAL_REFERENCE"
    AGENT_REPORTED = "AGENT_REPORTED"
    PROVIDER_REPORTED = "PROVIDER_REPORTED"


@dataclass(frozen=True)
class Judgment:
    type: JudgmentType
    subject: Subject
    verdict: Verdict
    governance: GovernanceReference
    rule_references: tuple[str, ...]
    observation_references: tuple[ObservationReference, ...]
    evidence_references: tuple[EvidenceReference, ...]
    outstanding_requirements: tuple[OutstandingRequirement, ...]
    summary: str
    diagnostics: tuple[Diagnostic, ...]
    issuer: Issuer
    assurance: Assurance
    temporal_scope: TemporalScope
    dependencies: tuple[str, ...]
    version: str = "0.1"

    @property
    def id(self) -> str:
        return digest(self._body())

    def _body(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "type": self.type,
            "subject": deepcopy(self.subject),
            "verdict": self.verdict,
            "governance": asdict(self.governance),
            "rule_references": list(self.rule_references),
            "observation_references": [
                asdict(item) for item in self.observation_references
            ],
            "evidence_references": [asdict(item) for item in self.evidence_references],
            "outstanding_requirements": [
                asdict(item) for item in self.outstanding_requirements
            ],
            "justification": {
                "summary": self.summary,
                "diagnostics": [item.to_dict() for item in self.diagnostics],
            },
            "issuer": asdict(self.issuer),
            "assurance": self.assurance,
            "temporal_scope": {
                key: value
                for key, value in asdict(self.temporal_scope).items()
                if value is not None
            },
            "dependencies": list(self.dependencies),
        }

    def to_dict(self) -> dict[str, Any]:
        body = self._body()
        return {"id": digest(body), **body}


def derive(
    spec: Governance,
    kind: JudgmentType,
    subject: Subject,
    verdict: Verdict,
    grounds: Grounds,
    summary: str,
    temporal: TemporalScope,
    *,
    requirements: tuple[OutstandingRequirement, ...] = (),
    dependencies: tuple[str, ...] = (),
) -> Judgment:
    return Judgment(
        kind,
        subject,
        verdict,
        GovernanceReference(spec.revision, spec.digest),
        tuple(sorted(grounds.rules)),
        tuple(sorted(grounds.observations)),
        tuple(sorted(grounds.evidence)),
        requirements,
        summary,
        tuple(grounds.diagnostics),
        Issuer("kedgespec-reference/v0.1", "reference_evaluator"),
        Assurance.FORMAL_REFERENCE,
        temporal,
        tuple(dict.fromkeys(dependencies)),
    )
