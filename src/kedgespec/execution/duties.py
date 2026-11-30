"""Persistent duties and a bounded outbox derived from committed restart receipts."""

from __future__ import annotations

import hmac
import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from hashlib import sha256

from ..nir import Governance
from ..serialization import ValidationError, canonical_json, digest
from . import aggregate
from .evidence import timestamp
from .operations import Operation, load_operation
from .target import TargetStore

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_role (
    id TEXT PRIMARY KEY, credential TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS duty (
    id TEXT PRIMARY KEY, operation_id TEXT NOT NULL, receipt TEXT NOT NULL,
    definition TEXT NOT NULL, deadline TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING','SATISFIED','VIOLATED','DISPUTED')),
    fulfillment TEXT, UNIQUE (operation_id,id)
);
CREATE TABLE IF NOT EXISTS effect_recovery (receipt TEXT PRIMARY KEY, result TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS escalation (
    duty_id TEXT PRIMARY KEY, target TEXT NOT NULL, disposition TEXT NOT NULL,
    state TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0, attempted_at TEXT
);
"""


def create(
    db: sqlite3.Connection,
    spec: Governance,
    op: Operation,
    receipt: dict,
    now: datetime,
) -> None:
    for rule in spec.obligations:
        if rule.durable is None or not rule.trigger.matches(op.action):
            continue
        data = {
            "operation": op.digest,
            "receipt": receipt["id"],
            "rule": rule.id,
            "governance": {"revision": spec.revision, "digest": spec.digest},
            "responsible": rule.responsible_principal
            or op.document["actor"]["principal"],
            "outcome": rule.outcome,
            "deadline": timestamp(now + timedelta(seconds=rule.deadline_seconds)),
            "evidence": rule.durable.evidence,
            "disposition": rule.violation_disposition,
            "escalation_target": rule.durable.escalation_target,
        }
        duty = digest({"domain": "kedgespec/duty/v0.6", "body": data})
        inserted = db.execute(
            "INSERT OR IGNORE INTO duty(id,operation_id,receipt,definition,deadline,state) VALUES(?,?,?,?,?,'PENDING')",
            (duty, op.id, receipt["id"], canonical_json(data), data["deadline"]),
        )
        if inserted.rowcount:
            aggregate.judgment(db, "DUTY_CREATED", now, duty=duty, definition=data)


def violate(db: sqlite3.Connection, row: sqlite3.Row, now: datetime) -> None:
    data = json.loads(row["definition"])
    db.execute("UPDATE duty SET state='VIOLATED' WHERE id=?", (row["id"],))
    db.execute(
        "INSERT OR IGNORE INTO escalation(duty_id,target,disposition,state) VALUES(?,?,?,'QUEUED')",
        (row["id"], data["escalation_target"], data["disposition"]),
    )
    aggregate.judgment(db, "DUTY_DEADLINE_MISSED", now, duty=row["id"], definition=data)


class Monitor:
    """Operator-owned verification and at-least-once escalation with stable delivery IDs."""

    def __init__(self, target: TargetStore, clock):
        self.target = target
        self.clock = clock

    def enroll(self, verifier: str, credential: bytes) -> None:
        if not verifier or len(credential) < 32:
            raise ValidationError(
                "a recovery verifier requires an identifier and strong credential"
            )
        with self.target.transaction() as db:
            db.execute(
                "INSERT INTO recovery_role(id,credential) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET credential=excluded.credential",
                (verifier, sha256(credential).hexdigest()),
            )

    def recover(
        self, operation: Operation, receipt_id: str, verifier: str, credential: bytes
    ) -> dict:
        operation = load_operation(operation.document)
        with self.target.transaction() as db:
            signer = db.execute(
                "SELECT credential FROM recovery_role WHERE id=?", (verifier,)
            ).fetchone()
            if signer is None or not hmac.compare_digest(
                signer["credential"], sha256(credential).hexdigest()
            ):
                raise ValidationError(
                    "the recovery verifier is not independently enrolled"
                )
            row = db.execute(
                "SELECT digest,receipt FROM operation WHERE id=?", (operation.id,)
            ).fetchone()
            receipt = json.loads(row["receipt"]) if row and row["receipt"] else None
            if (
                row is None
                or row["digest"] != operation.digest
                or receipt is None
                or receipt["id"] != receipt_id
            ):
                raise ValidationError(
                    "recovery evidence requires the exact committed receipt"
                )
            prior = db.execute(
                "SELECT result FROM effect_recovery WHERE receipt=?", (receipt_id,)
            ).fetchone()
            if prior:
                return json.loads(prior["result"])
            resource = receipt["resource"]
            state = db.execute(
                "SELECT * FROM resource WHERE id=?", (resource["id"],)
            ).fetchone()
            if (
                state is None
                or state["incarnation"] != resource["incarnation"]
                or state["unhealthy"]
                or state["version"] < receipt["new_version"]
            ):
                raise ValidationError("authoritative recovery could not be established")
            now = self.clock.now()
            if now < datetime.fromisoformat(receipt["committed_at"]):
                raise ValidationError("recovery clock precedes the protected commit")
            evidence = aggregate.judgment(
                db,
                "RECOVERY_VERIFIED",
                now,
                operation=operation.digest,
                receipt=receipt_id,
                resource=resource["id"],
                incarnation=resource["incarnation"],
                target_version=state["version"],
                verifier=verifier,
            )
            resolved = []
            for item in list(
                db.execute(
                    "SELECT * FROM duty WHERE operation_id=? AND receipt=?",
                    (operation.id, receipt_id),
                )
            ):
                if item["fulfillment"]:
                    continue
                late = (
                    now >= datetime.fromisoformat(item["deadline"])
                    or item["state"] == "VIOLATED"
                )
                if late and item["state"] in {"PENDING", "DISPUTED"}:
                    violate(db, item, now)
                result = "VIOLATED" if late else "SATISFIED"
                db.execute(
                    "UPDATE duty SET state=?,fulfillment=? WHERE id=?",
                    (result, evidence["id"], item["id"]),
                )
                resolved.append(
                    aggregate.judgment(
                        db,
                        "DUTY_FULFILLED_LATE" if late else "DUTY_SATISFIED",
                        now,
                        duty=item["id"],
                        evidence=evidence["id"],
                        dependencies=[evidence["id"]],
                    )
                )
            aggregate.advance(db, operation, "COMMITTED", "RELEASED", now, receipt_id)
            recovery = {"evidence": evidence, "duties": resolved}
            db.execute(
                "INSERT INTO effect_recovery VALUES (?,?)",
                (receipt_id, canonical_json(recovery)),
            )
            return recovery

    def dispute(
        self, duty_id: str, verifier: str, credential: bytes, reason: str
    ) -> bool:
        if not reason.strip() or len(reason) > 1000:
            raise ValidationError("a duty dispute requires a bounded explanation")
        with self.target.transaction() as db:
            signer = db.execute(
                "SELECT credential FROM recovery_role WHERE id=?", (verifier,)
            ).fetchone()
            if signer is None or not hmac.compare_digest(
                signer["credential"], sha256(credential).hexdigest()
            ):
                raise ValidationError("a dispute requires an enrolled verifier")
            changed = db.execute(
                "UPDATE duty SET state='DISPUTED' WHERE id=? AND state='PENDING'",
                (duty_id,),
            )
            if changed.rowcount:
                aggregate.judgment(
                    db,
                    "DUTY_DISPUTED",
                    self.clock.now(),
                    duty=duty_id,
                    verifier=verifier,
                    reason=reason,
                )
            return changed.rowcount == 1

    def tick(self, deliver: Callable[[dict], bool] | None = None) -> dict:
        now = self.clock.now()
        with self.target.transaction() as db:
            expired = aggregate.expire_unused(db, now)
            pending = list(
                db.execute("SELECT * FROM duty WHERE state IN ('PENDING','DISPUTED')")
            )
            missed = [
                row for row in pending if now >= datetime.fromisoformat(row["deadline"])
            ]
            for row in missed:
                violate(db, row, now)
            dispatchable = [
                row["duty_id"]
                for row in db.execute(
                    "SELECT * FROM escalation WHERE state NOT IN ('DELIVERED','ACKNOWLEDGED')"
                )
                if row["state"] != "IN_FLIGHT"
                or now
                >= datetime.fromisoformat(row["attempted_at"]) + timedelta(minutes=1)
            ]
        delivered = failed = 0
        if deliver:
            for identifier in dispatchable:
                with self.target.transaction() as db:
                    row = db.execute(
                        "SELECT * FROM escalation WHERE duty_id=?", (identifier,)
                    ).fetchone()
                    if row["state"] in {"DELIVERED", "ACKNOWLEDGED"} or (
                        row["state"] == "IN_FLIGHT"
                        and now
                        < datetime.fromisoformat(row["attempted_at"])
                        + timedelta(minutes=1)
                    ):
                        continue
                    attempt = row["attempt"] + 1
                    db.execute(
                        "UPDATE escalation SET state='IN_FLIGHT',attempt=?,attempted_at=? WHERE duty_id=?",
                        (attempt, timestamp(now), identifier),
                    )
                    aggregate.judgment(
                        db,
                        "ESCALATION_ATTEMPTED",
                        now,
                        duty=identifier,
                        attempt=attempt,
                    )
                try:
                    ok = (
                        deliver(
                            {
                                "id": identifier,
                                "target": row["target"],
                                "disposition": row["disposition"],
                            }
                        )
                        is True
                    )
                except (OSError, RuntimeError, ValidationError):
                    ok = False
                status = "DELIVERED" if ok else "FAILED"
                with self.target.transaction() as db:
                    result = db.execute(
                        "UPDATE escalation SET state=? WHERE duty_id=? AND attempt=?",
                        (status, identifier, attempt),
                    )
                    if result.rowcount:
                        aggregate.judgment(
                            db,
                            f"ESCALATION_{status}",
                            self.clock.now(),
                            duty=identifier,
                            attempt=attempt,
                        )
                        delivered += ok
                        failed += not ok
        return {
            "expired_unused": expired,
            "violated": len(missed),
            "delivered": delivered,
            "delivery_failed": failed,
        }

    def acknowledge(self, duty_id: str, verifier: str, credential: bytes) -> bool:
        with self.target.transaction() as db:
            signer = db.execute(
                "SELECT credential FROM recovery_role WHERE id=?", (verifier,)
            ).fetchone()
            if signer is None or not hmac.compare_digest(
                signer["credential"], sha256(credential).hexdigest()
            ):
                raise ValidationError(
                    "escalation acknowledgement requires an enrolled operator"
                )
            changed = db.execute(
                "UPDATE escalation SET state='ACKNOWLEDGED' WHERE duty_id=? AND state='DELIVERED'",
                (duty_id,),
            )
            if changed.rowcount:
                aggregate.judgment(
                    db,
                    "ESCALATION_ACKNOWLEDGED",
                    self.clock.now(),
                    duty=duty_id,
                    verifier=verifier,
                )
            return changed.rowcount == 1
