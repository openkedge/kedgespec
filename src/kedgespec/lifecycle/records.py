"""Versioned reasoning records for governance transitions."""

from datetime import UTC, datetime

from ..serialization import ValidationError, digest, validate_structure
from .workspace import VERSION, Workspace


def record(
    workspace: Workspace,
    event: str,
    generation: int,
    *,
    plan: dict | None = None,
    provider: str | None = None,
    transaction: str | None = None,
    artifacts: tuple[str, ...] = (),
    evidence: tuple[str, ...] = (),
    dependencies: tuple[str, ...] = (),
    detail: dict | None = None,
    assurance: str = "OBSERVED_LOCAL",
    issuer: str = "kedgespec/local-lifecycle",
) -> dict:
    body = {
        "version": VERSION,
        "kind": "lifecycle_record",
        "event": event,
        "workspace": workspace.id,
        "generation": generation,
        "governance": plan["declared"] if plan else None,
        "plan": plan["id"] if plan else None,
        "provider": provider,
        "transaction": transaction,
        "assurance": assurance,
        "issuer": issuer,
        "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "artifacts": list(dict.fromkeys(artifacts)),
        "evidence": list(dict.fromkeys(evidence)),
        "dependencies": list(dict.fromkeys(dependencies)),
        "detail": detail or {},
    }
    result = {"id": digest(body), **body}
    validate_structure("lifecycle-record", result, VERSION)
    return result


def verify_record(value: dict) -> None:
    validate_structure("lifecycle-record", value, VERSION)
    if value["id"] != digest({key: data for key, data in value.items() if key != "id"}):
        raise ValidationError("lifecycle record identity does not match its content")
