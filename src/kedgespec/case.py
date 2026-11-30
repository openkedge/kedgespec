"""Validated evaluation input records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .nir import Action
from .serialization import ValidationError, check_json, validate_structure


@dataclass(frozen=True)
class Observation:
    id: str
    fact: str
    value: Any
    at: datetime | None = None
    subject: str | None = None
    resource: str | None = None
    source: str | None = None


@dataclass(frozen=True)
class Snapshot:
    id: str
    at: datetime
    observations: tuple[Observation, ...]


@dataclass(frozen=True)
class Proposal:
    action: Action
    snapshot: Snapshot


@dataclass(frozen=True)
class Event:
    id: str
    at: datetime
    action: Action


@dataclass(frozen=True)
class Fulfillment:
    id: str
    at: datetime
    trigger: str
    subject: str
    outcome: str


@dataclass(frozen=True)
class Trace:
    id: str
    at: datetime
    completed: bool
    events: tuple[Event, ...]
    fulfillments: tuple[Fulfillment, ...]


@dataclass(frozen=True)
class Case:
    proposal: Proposal | None = None
    alternative: Proposal | None = None
    trace: Trace | None = None
    version: str = "0.1"


def _time(raw: str) -> datetime:
    try:
        return datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(f"invalid UTC timestamp {raw!r}") from exc


def utc_text(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _action(raw: dict) -> Action:
    return Action(
        principal=raw["principal"],
        type=raw["type"],
        resource=raw["resource"],
        scope=raw["scope"],
    )


def _snapshot(raw: dict) -> Snapshot:
    return Snapshot(
        raw["id"],
        _time(raw["at"]),
        tuple(
            Observation(
                item["id"],
                item["fact"],
                item["value"],
                _time(item["at"]) if "at" in item else None,
                item.get("subject"),
                item.get("resource"),
                item.get("source"),
            )
            for item in raw["observations"]
        ),
    )


def _trace(raw: dict) -> Trace:
    return Trace(
        raw["id"],
        _time(raw["at"]),
        raw["completed"],
        tuple(
            Event(item["id"], _time(item["at"]), _action(item["action"]))
            for item in raw["events"]
        ),
        tuple(
            Fulfillment(
                item["id"],
                _time(item["at"]),
                item["trigger"],
                item["subject"],
                item["outcome"],
            )
            for item in raw["fulfillments"]
        ),
    )


def load_case(document: dict) -> Case:
    check_json(document)
    version = document.get("version", "0.1") if isinstance(document, dict) else "0.1"
    validate_structure("case", document, version)
    proposal = alternative = None
    if "action" in document:
        snapshot = _snapshot(document["snapshot"])
        proposal = Proposal(_action(document["action"]), snapshot)
        if "alternative" in document:
            raw = document["alternative"]
            if "snapshot" in raw:
                snapshot = _snapshot(raw["snapshot"])
                if snapshot.id == proposal.snapshot.id:
                    raise ValidationError(
                        "alternative snapshot must have a distinct ID or be omitted"
                    )
            alternative = Proposal(_action(raw["action"]), snapshot)
    trace = _trace(document["trace"]) if "trace" in document else None
    if trace is not None and any(
        trace.id == item.snapshot.id for item in (proposal, alternative) if item
    ):
        raise ValidationError("trace and snapshots must have distinct IDs")
    return Case(proposal, alternative, trace, version)
