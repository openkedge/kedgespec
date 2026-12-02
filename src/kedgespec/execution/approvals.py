"""Exact-operation approvals in an enrolled provider's local transaction."""

from __future__ import annotations

import hmac
import json
import sqlite3
from datetime import datetime, timedelta
from hashlib import sha256

from ..serialization import ValidationError, canonical_json
from .evidence import timestamp
from .profiles import identity

MAX_AGE = 900
SCHEMA = """
CREATE TABLE IF NOT EXISTS operation_approver (
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, credential TEXT NOT NULL, epoch INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS operation_approval (
    id TEXT PRIMARY KEY, operation TEXT NOT NULL, rule TEXT NOT NULL, requirement TEXT NOT NULL,
    authority TEXT NOT NULL, scope TEXT NOT NULL, state TEXT NOT NULL, epoch INTEGER,
    envelope TEXT, issued TEXT, expires TEXT
);
CREATE TABLE IF NOT EXISTS operation_approval_event (
    sequence INTEGER PRIMARY KEY, approval TEXT NOT NULL, event TEXT NOT NULL, at TEXT NOT NULL
);
"""


class ApprovalError(ValidationError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def enroll(
    db: sqlite3.Connection, authority: str, scope: str, credential: bytes
) -> None:
    if not authority or not scope or len(credential) < 32:
        raise ValidationError(
            "approval enrollment requires a concrete authority, scope and strong credential"
        )
    db.execute(
        """INSERT INTO operation_approver VALUES (?, ?, ?, 1)
           ON CONFLICT(id) DO UPDATE SET scope=excluded.scope,
              credential=excluded.credential, epoch=operation_approver.epoch+1""",
        (authority, scope, sha256(credential).hexdigest()),
    )


def _event(db, identifier, event, now):
    db.execute(
        "INSERT INTO operation_approval_event(approval,event,at) VALUES (?,?,?)",
        (identifier, event, timestamp(now)),
    )


def _request_terms(operation, rule, requirement, authority):
    return {
        "operation": operation.digest,
        "rule": rule,
        "requirement": requirement,
        "authority": authority,
        "scope": operation.action["scope"],
    }


def request_id(operation, rule, requirement, authority) -> str:
    return identity(
        "local-approval-request",
        _request_terms(operation, rule, requirement, authority),
    )


def request(db, operation, rule, requirement, authority, now) -> str:
    terms = _request_terms(operation, rule, requirement, authority)
    identifier = identity("local-approval-request", terms)
    added = db.execute(
        """INSERT OR IGNORE INTO operation_approval(id,operation,rule,requirement,authority,scope,state)
           VALUES (?,?,?,?,?,?,'REQUESTED')""",
        (identifier, *terms.values()),
    )
    if added.rowcount:
        _event(db, identifier, "REQUESTED", now)
    return identifier


def _approver(db, row, credential):
    actual = db.execute(
        "SELECT * FROM operation_approver WHERE id=?", (row["authority"],)
    ).fetchone()
    if (
        actual is None
        or actual["scope"] != row["scope"]
        or not hmac.compare_digest(actual["credential"], sha256(credential).hexdigest())
    ):
        raise ApprovalError("APPROVER_UNAUTHORIZED")
    return actual


def decide(
    db,
    identifier,
    operation,
    authority_credential,
    now,
    *,
    decision,
    authority_context,
    descriptor=None,
    mandatory=None,
    lifetime=MAX_AGE,
) -> dict:
    row = db.execute(
        "SELECT * FROM operation_approval WHERE id=?", (identifier,)
    ).fetchone()
    if row is None or row["operation"] != operation.digest:
        raise ApprovalError("APPROVAL_BINDING_MISMATCH")
    approver = _approver(db, row, authority_credential)
    if decision in {"DENIED", "REVOKED"} and row["state"] in {"REQUESTED", "GRANTED"}:
        state = "DENIED" if row["state"] == "REQUESTED" else "REVOKED"
        if state != decision:
            raise ApprovalError("INVALID_APPROVAL_TRANSITION")
        db.execute(
            "UPDATE operation_approval SET state=? WHERE id=?", (decision, identifier)
        )
        _event(db, identifier, decision, now)
        return {"id": identifier, "state": decision}
    if decision != "GRANTED" or row["state"] != "REQUESTED":
        raise ApprovalError("INVALID_APPROVAL_TRANSITION")
    if type(lifetime) is not int or not 0 < lifetime <= MAX_AGE:
        raise ApprovalError("INVALID_APPROVAL_LIFETIME")
    bound = operation.document
    body = {
        "request": identifier,
        "operation": operation.digest,
        "actor": bound["actor"],
        "action": bound["action"],
        "descriptor": bound["descriptor"] if descriptor is None else descriptor,
        "resource": bound["resource"],
        "parameters": bound["parameters"],
        "mandatory": bound["mandatory"] if mandatory is None else mandatory,
        "audience": bound["audience"],
        "authority": row["authority"],
        "authority_context": authority_context,
        "approver_epoch": approver["epoch"],
        "scope": row["scope"],
        "issued_at": timestamp(now),
        "expires_at": timestamp(now + timedelta(seconds=lifetime)),
        "consumption": "single_use",
    }
    grant = {"id": identity("local-approval-grant", body), **body}
    db.execute(
        """UPDATE operation_approval SET state='GRANTED',epoch=?,envelope=?,issued=?,expires=? WHERE id=?""",
        (
            approver["epoch"],
            canonical_json(grant),
            grant["issued_at"],
            grant["expires_at"],
            identifier,
        ),
    )
    _event(db, identifier, "GRANTED", now)
    return grant


def verify(
    db, identifier, presented, operation, now, *, authority_context=None
) -> dict:
    if presented is None:
        raise ApprovalError("APPROVAL_OUTSTANDING")
    row = db.execute(
        """SELECT r.*, a.epoch AS current_epoch, a.scope AS current_scope
           FROM operation_approval r LEFT JOIN operation_approver a ON a.id=r.authority
           WHERE r.id=?""",
        (identifier,),
    ).fetchone()
    if row is None or not row["envelope"] or row["operation"] != operation.digest:
        raise ApprovalError("APPROVAL_BINDING_MISMATCH")
    grant = json.loads(row["envelope"])
    if presented != grant["id"] or (
        authority_context is not None
        and authority_context != grant["authority_context"]
    ):
        raise ApprovalError("APPROVAL_BINDING_MISMATCH")
    if (
        row["state"] != "GRANTED"
        or row["epoch"] != row["current_epoch"]
        or row["scope"] != row["current_scope"]
    ):
        raise ApprovalError(
            "APPROVAL_" + (row["state"] if row["state"] != "GRANTED" else "REVOKED")
        )
    if (
        not datetime.fromisoformat(row["issued"])
        <= now
        < datetime.fromisoformat(row["expires"])
    ):
        raise ApprovalError("APPROVAL_EXPIRED")
    return grant


def consume(db, grant, now) -> None:
    updated = db.execute(
        "UPDATE operation_approval SET state='CONSUMED' WHERE id=? AND state='GRANTED'",
        (grant["request"],),
    )
    if updated.rowcount != 1:
        raise ApprovalError("APPROVAL_CONSUMED")
    for state in ("PRESENTED", "VERIFIED", "CONSUMED"):
        _event(db, grant["request"], state, now)
