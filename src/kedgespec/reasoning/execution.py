"""Content-bound execution records and bounded dependency revalidation."""

from datetime import datetime

from ..execution.contracts import VERSION, identity
from ..execution.evidence import timestamp
from ..execution.operations import Operation
from ..serialization import ValidationError, validate_structure

_CHANGE = {
    "policy": "REVALIDATE_POLICY",
    "mandate": "REVALIDATE_AUTHORITY",
    "tenet": "RECONSIDER_PREFERENCE",
    "evidence": "REFRESH_EVIDENCE",
    "approval": "READMIT",
    "reservation": "READMIT",
    "authority_epoch": "REVALIDATE_AUTHORITY",
    "operation_binding": "REJECT_SUBSTITUTION",
    "target_state_version": "REVALIDATE_TARGET",
    "admission_decision": "READMIT",
    "effect_receipt": "RECONCILE_OUTCOME",
}


def dependency(
    kind: str, key: str, value: object, *, expires_at: str | None = None
) -> dict:
    return {"kind": kind, "key": key, "value": str(value), "expires_at": expires_at}


def execution_record(
    contract: dict,
    operation: Operation,
    event: str,
    now: datetime,
    *,
    explanation: dict,
    plane: str = "execution",
    issuer: str | None = None,
    assurance: str = "LOCAL_ADMISSION",
    rules: tuple[str, ...] = (),
    evidence: tuple[str, ...] = (),
    dependencies: tuple[str, ...] = (),
    typed: tuple[dict, ...] = (),
    valid_until: str | None = None,
) -> dict:
    body = {
        "version": VERSION,
        "kind": "execution_judgment",
        "event": event,
        "plane": plane,
        "issuer": issuer or contract["provider"],
        "assurance": assurance,
        "governance": contract["governance"],
        "contract": contract["id"],
        "operation": {"id": operation.id, "digest": operation.digest},
        "rules": sorted(set(rules)),
        "evidence": sorted(set(evidence)),
        "at": timestamp(now),
        "valid_until": valid_until,
        "dependencies": list(dict.fromkeys(dependencies)),
        "typed_dependencies": list(typed),
        "explanation": explanation,
    }
    record = {"id": identity("execution-judgment", body), **body}
    validate_structure("execution-judgment", record, VERSION)
    return record


def verify_record(record: dict) -> None:
    validate_structure("execution-judgment", record, VERSION)
    if record["id"] != identity(
        "execution-judgment",
        {key: value for key, value in record.items() if key != "id"},
    ):
        raise ValidationError("execution judgment content identity mismatch")


def revalidate(
    prior: dict,
    contract: dict,
    operation: Operation,
    current: dict[tuple[str, str], str],
    now: datetime,
) -> dict:
    verify_record(prior)
    if prior["operation"]["digest"] != operation.digest:
        raise ValidationError("revalidation must refer to the exact original operation")
    changes = []
    for item in prior["typed_dependencies"]:
        key = item["kind"], item["key"]
        different = key in current and current[key] != item["value"]
        expired = item["expires_at"] is not None and now >= datetime.fromisoformat(
            item["expires_at"]
        )
        if different or expired:
            changes.append(
                {
                    "kind": key[0],
                    "key": key[1],
                    "expired": expired,
                    "consequence": _CHANGE[key[0]],
                }
            )
    historical = prior["event"] in {"EFFECT_COMMITTED", "EFFECT_RECONCILED"} and any(
        item["kind"] == "effect_receipt" for item in prior["typed_dependencies"]
    )
    return execution_record(
        contract,
        operation,
        "DEPENDENCIES_REVALIDATED",
        now,
        assurance="REFERENCE_DERIVED",
        dependencies=(prior["id"],),
        evidence=tuple(prior["evidence"]),
        rules=tuple(prior["rules"]),
        explanation={
            "changes": changes,
            "historical_effect_preserved": historical,
            "scope": "reported_dependencies_only",
        },
    )
