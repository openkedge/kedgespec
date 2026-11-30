"""Typed judgments and attributable derivation grounds."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Literal, TypedDict

from .nir import (
    Action,
    Governance,
    RequirementKind,
    RequirementPayload,
    requirement_payload_data,
)
from .serialization import digest


class JudgmentType(StrEnum):
    FEASIBILITY = "feasibility"
    AUTHORIZATION = "authorization"
    PREFERENCE = "preference"
    OBLIGATION = "obligation"
    EVIDENCE_VALIDITY = "evidence_validity"
    EXECUTION_REQUIREMENTS = "execution_requirements"


class CrossPlaneJudgmentType(StrEnum):
    AGENT_RATIONALE = "agent_rationale"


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
    CEDAR_AUTHORIZED = "CEDAR_AUTHORIZED"
    CEDAR_DENIED = "CEDAR_DENIED"
    EXECUTION_REJECTED = "EXECUTION_REJECTED"
    RATIONALE_REPORTED = "RATIONALE_REPORTED"


class ProposalSubject(TypedDict):
    kind: Literal["proposal"]
    action: Action
    snapshot: str


class RequestSubject(TypedDict):
    kind: Literal["invalid_request"]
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
    ProposalSubject
    | RequestSubject
    | ComparisonSubject
    | DutySubject
    | TraceSubject
    | SnapshotSubject
)


@dataclass(frozen=True, order=True)
class EvidenceReference:
    source: str
    id: str
    digest: str | None = None


@dataclass(frozen=True, order=True)
class ContextReference:
    kind: Literal["snapshot", "trace"]
    id: str
    digest: str


@dataclass(frozen=True, order=True)
class ObservationReference:
    snapshot: str
    fact: str
    status: Literal["present", "missing", "invalid"]


@dataclass(frozen=True)
class OutstandingRequirement:
    id: str
    kind: RequirementKind
    description: str | None
    rule: str
    payload: RequirementPayload | None = None

    def to_dict(self, version: str) -> dict:
        record: dict[str, Any] = {"id": self.id, "kind": self.kind, "rule": self.rule}
        if self.description is not None:
            record["description"] = self.description
        if version == "0.2" and self.payload is not None:
            record["payload"] = requirement_payload_data(self.payload)
        return record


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
    contexts: set[ContextReference] = field(default_factory=set)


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
    kind: Literal["reference_evaluator", "agent", "provider", "external"]


class Assurance(StrEnum):
    FORMAL_REFERENCE = "FORMAL_REFERENCE"
    AGENT_REPORTED = "AGENT_REPORTED"
    PROVIDER_REPORTED = "PROVIDER_REPORTED"
    PROVIDER_EVALUATED = "PROVIDER_EVALUATED"
    INDEPENDENTLY_VALIDATED_PROVIDER = "INDEPENDENTLY_VALIDATED_PROVIDER"
    UNVERIFIED_EXTERNAL = "UNVERIFIED_EXTERNAL"


Plane = Literal["reference", "agent", "control", "external"]


@dataclass(frozen=True)
class JudgmentProfile:
    version: str
    plane: Plane
    issuer: Issuer
    assurance: Assurance


def reference_profile(
    version: str, *, plane: Literal["reference", "agent"] = "reference"
) -> JudgmentProfile:
    if version == "0.6":
        version = "0.2"
    return JudgmentProfile(
        version,
        plane,
        Issuer(f"kedgespec-reference/v{version}", "reference_evaluator"),
        Assurance.FORMAL_REFERENCE,
    )


@dataclass(frozen=True)
class Judgment:
    type: JudgmentType | CrossPlaneJudgmentType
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
    plane: Plane = "reference"
    context_references: tuple[ContextReference, ...] = ()

    @property
    def id(self) -> str:
        return digest(self._body())

    def _body(self) -> dict[str, Any]:
        if self.version == "0.1":
            evidence = [
                {"source": source, "id": identifier}
                for source, identifier in sorted(
                    {(ref.source, ref.id) for ref in self.evidence_references}
                )
            ]
            profile_fields = {}
        else:
            evidence = [asdict(item) for item in self.evidence_references]
            profile_fields = {
                "plane": self.plane,
                "context_references": [
                    asdict(item) for item in self.context_references
                ],
            }
        return {
            **profile_fields,
            "version": self.version,
            "type": self.type,
            "subject": deepcopy(self.subject),
            "verdict": self.verdict,
            "governance": asdict(self.governance),
            "rule_references": list(self.rule_references),
            "observation_references": [
                asdict(item) for item in self.observation_references
            ],
            "evidence_references": evidence,
            "outstanding_requirements": [
                item.to_dict(self.version) for item in self.outstanding_requirements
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
    kind: JudgmentType | CrossPlaneJudgmentType,
    subject: Subject,
    verdict: Verdict,
    grounds: Grounds,
    summary: str,
    temporal: TemporalScope,
    *,
    requirements: tuple[OutstandingRequirement, ...] = (),
    dependencies: tuple[str, ...] = (),
    profile: JudgmentProfile | None = None,
) -> Judgment:
    profile = profile or reference_profile(spec.version)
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
        profile.issuer,
        profile.assurance,
        temporal,
        tuple(dict.fromkeys(dependencies)),
        profile.version,
        profile.plane,
        tuple(sorted(grounds.contexts)),
    )
