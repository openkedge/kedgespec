"""Snapshot evidence validation and reference-tracked fact lookup."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Literal

from .case import Observation, Snapshot, utc_text
from .expressions import UNKNOWN, typed_value, value_matches
from .judgments import (
    Diagnostic,
    EvidenceReference,
    Grounds,
    Judgment,
    JudgmentType,
    ObservationReference,
    TemporalScope,
    Verdict,
    derive,
)
from .nir import Governance


@dataclass
class SnapshotEvidence:
    snapshot: Snapshot
    records: dict[str, list[Observation]] = field(
        default_factory=lambda: defaultdict(list)
    )
    values: dict[str, Any] = field(default_factory=dict)
    grounds: Grounds = field(default_factory=Grounds)

    @property
    def valid(self) -> bool:
        return not self.grounds.diagnostics

    def lookup(self, fact: str, grounds: Grounds) -> Any:
        status: Literal["present", "missing", "invalid"]
        if fact not in self.records:
            status = "missing"
        else:
            status = "present" if self.valid else "invalid"
            grounds.evidence.update(
                EvidenceReference(self.snapshot.id, item.id)
                for item in self.records[fact]
            )
        grounds.observations.add(ObservationReference(self.snapshot.id, fact, status))
        return self.values.get(fact, UNKNOWN) if self.valid else UNKNOWN

    def judgment(self, spec: Governance) -> Judgment:
        return derive(
            spec,
            JudgmentType.EVIDENCE_VALIDITY,
            {"kind": "snapshot", "snapshot": self.snapshot.id},
            Verdict.VALID if self.valid else Verdict.INVALID,
            self.grounds,
            "Supplied observations are consistent and well typed."
            if self.valid
            else "The snapshot contains invalid observations.",
            TemporalScope("snapshot", utc_text(self.snapshot.at)),
        )


def inspect_snapshot(spec: Governance, snapshot: Snapshot) -> SnapshotEvidence:
    result = SnapshotEvidence(snapshot)
    counts = Counter(item.id for item in snapshot.observations)
    for identifier, count in sorted(counts.items()):
        if count > 1:
            result.grounds.diagnostics.append(
                Diagnostic(
                    "DUPLICATE_EVIDENCE_ID", f"Repeated observation ID {identifier!r}."
                )
            )
    for item in snapshot.observations:
        result.records[item.fact].append(item)
        result.grounds.evidence.add(EvidenceReference(snapshot.id, item.id))

    for fact, records in sorted(result.records.items()):
        kind = spec.facts.get(fact)
        if kind is None:
            result.grounds.diagnostics.append(
                Diagnostic(
                    "UNDECLARED_FACT",
                    f"Observation refers to undeclared fact {fact!r}.",
                )
            )
        elif any(not value_matches(kind, item.value) for item in records):
            result.grounds.diagnostics.append(
                Diagnostic(
                    "INVALID_OBSERVATION_TYPE", f"Fact {fact!r} requires {kind}."
                )
            )
        else:
            values = [typed_value(kind, item.value) for item in records]
            if all(value == values[0] for value in values):
                result.values[fact] = values[0]
            else:
                result.grounds.diagnostics.append(
                    Diagnostic(
                        "INCONSISTENT_OBSERVATIONS",
                        f"Observations disagree on {fact!r}.",
                    )
                )
    for fact in result.records:
        ref = ObservationReference(
            snapshot.id, fact, "present" if result.valid else "invalid"
        )
        result.grounds.observations.add(ref)
    return result
