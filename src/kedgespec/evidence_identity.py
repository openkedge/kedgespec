"""Content identities for supplied evidence, independent of trust or provenance."""

from dataclasses import asdict

from .case import Event, Fulfillment, Observation, Snapshot, Trace, utc_text
from .judgments import ContextReference, EvidenceReference
from .serialization import digest


def observation_ref(
    snapshot: Snapshot, item: Observation, kind: str | None
) -> EvidenceReference:
    content = {
        "kind": "observation/v0.2",
        "fact": item.fact,
        "type": kind,
        "value": item.value,
        "at": utc_text(item.at or snapshot.at),
        "subject": item.subject,
        "resource": item.resource,
        "source": item.source,
    }
    return EvidenceReference(snapshot.id, item.id, digest(content))


def snapshot_ref(snapshot: Snapshot, refs: list[EvidenceReference]) -> ContextReference:
    content = {
        "kind": "snapshot/v0.2",
        "at": utc_text(snapshot.at),
        "observations": [(item.id, item.digest) for item in sorted(refs)],
    }
    return ContextReference("snapshot", snapshot.id, digest(content))


def trace_record_ref(trace: Trace, item: Event | Fulfillment) -> EvidenceReference:
    content = asdict(item)
    content.update(
        at=utc_text(item.at),
        kind="event/v0.2" if isinstance(item, Event) else "fulfillment/v0.2",
    )
    return EvidenceReference(trace.id, item.id, digest(content))


def trace_ref(trace: Trace, refs: list[EvidenceReference]) -> ContextReference:
    content = {
        "kind": "trace/v0.2",
        "at": utc_text(trace.at),
        "completed": trace.completed,
        "records": [(item.id, item.digest) for item in sorted(refs)],
    }
    return ContextReference("trace", trace.id, digest(content))
