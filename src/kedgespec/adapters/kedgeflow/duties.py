"""Receipt-bound external duty settlement and restartable escalation outbox."""

import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from ...execution.profiles import identity
from ...lifecycle.team import now_ms, verify
from ...serialization import ValidationError, canonical_json, digest, read_document


class ExternalDuties:
    """Observation and fulfillment are separate from the effect cursor."""

    def __init__(self, journal, trust, environment, *, clock=now_ms):
        self.path = journal.path
        self.trust = trust
        self.environment = environment
        self.clock = clock
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS external_duty_authority(
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                    environment TEXT NOT NULL, trust_path TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS external_fulfillment(
                    duty TEXT PRIMARY KEY, proof TEXT NOT NULL, accepted_ms INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS external_escalation(
                    duty TEXT PRIMARY KEY, event TEXT UNIQUE NOT NULL,
                    detail TEXT NOT NULL, delivered_ms INTEGER);
            """)

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _authority(self, db):
        if (
            not isinstance(self.environment, str)
            or not self.environment.strip()
            or not self.trust
        ):
            raise ValidationError("expected consumer environment and trust file")
        requested = (self.environment, str(Path(self.trust).resolve()))
        enrolled = db.execute(
            "SELECT environment,trust_path FROM external_duty_authority WHERE singleton=1"
        ).fetchone()
        if enrolled and enrolled != requested:
            raise ValidationError(
                "consumer environment or trust file differs from enrollment"
            )
        return requested, enrolled

    def enroll(self):
        """Operator bootstrap. Key rotation and revocation use the same protected path."""
        with self._transaction() as db:
            requested, enrolled = self._authority(db)
            trust = read_document(Path(requested[1]))
            if (
                not isinstance(trust, dict)
                or not isinstance(trust.get("keys"), dict)
                or not isinstance(trust.get("revoked"), list)
            ):
                raise ValidationError("invalid fulfiller trust file")
            if enrolled:
                return
            # A legacy consumer may already hold accepted proofs. Do not
            # silently assign them to a different environment on upgrade.
            for (raw,) in db.execute("SELECT proof FROM external_fulfillment"):
                if json.loads(raw)["claims"]["environment"] != self.environment:
                    raise ValidationError("historical fulfillment environment differs")
            db.execute("INSERT INTO external_duty_authority VALUES (1,?,?)", requested)

    def _terms(self, db, identifier):
        row = db.execute(
            """SELECT d.record,o.effect FROM external_duty d
                      JOIN external_operation o ON o.operation=d.operation WHERE d.id=?""",
            (identifier,),
        ).fetchone()
        if not row or not row[1]:
            raise ValidationError("original effect has not arrived")
        duty = json.loads(row[0])
        event = json.loads(row[1])["delivery"]["event"]
        if (
            identity(
                "external-effect-duty", {k: v for k, v in duty.items() if k != "id"}
            )
            != identifier
            or duty["id"] != identifier
            or event["id"] != duty["trigger"]
            or event["native_receipt"]["status"] != "committed"
        ):
            raise ValidationError("historical duty or effect identity mismatch")
        return duty, {
            "purpose": "external-duty-fulfillment/1",
            "duty": identifier,
            "receipt": digest(event["native_receipt"]),
            "trigger": event["id"],
            "operation": duty["operation"],
            "rule": duty["rule"],
            "outcome": duty["outcome"],
            "responsible": duty["responsible"],
            "tenant": event["tenant"],
        }

    def terms(self, identifier):
        with closing(sqlite3.connect(self.path)) as db:
            return self._terms(db, identifier)[1]

    @staticmethod
    def _advance(db, duty, terms, now):
        identifier = duty["id"]
        completion = db.execute(
            "SELECT accepted_ms FROM external_fulfillment WHERE duty=?", (identifier,)
        ).fetchone()
        if not completion and now >= duty["due_at_ms"]:
            body = {
                "kind": "DUTY_OVERDUE",
                "terms": terms,
                "due_at_ms": duty["due_at_ms"],
                "disposition": duty["violation_disposition"],
            }
            db.execute(
                "INSERT OR IGNORE INTO external_escalation VALUES (?,?,?,NULL)",
                (identifier, digest(body), canonical_json(body)),
            )
        event = db.execute(
            "SELECT event,delivered_ms FROM external_escalation WHERE duty=?",
            (identifier,),
        ).fetchone()
        return {
            "id": identifier,
            "state": ("FULFILLED_LATE" if event else "FULFILLED")
            if completion
            else ("OVERDUE" if event else "PENDING"),
            "escalation": event[0] if event else None,
            "delivered": bool(event and event[1] is not None),
        }

    def fulfill(self, identifier, proof):
        with self._transaction() as db:
            duty, terms = self._terms(db, identifier)
            _, enrolled = self._authority(db)
            if not enrolled:
                raise ValidationError("run external-duty enroll before fulfillment")
            environment, trust_path = enrolled
            now = self.clock()
            previous = db.execute(
                "SELECT proof FROM external_fulfillment WHERE duty=?", (identifier,)
            ).fetchone()
            if previous:
                if previous[0] != canonical_json(proof):
                    raise ValidationError("conflicting fulfillment proof")
                return self._advance(db, duty, terms, now)
            trust = read_document(Path(trust_path))
            actor = verify(
                trust, [proof], ("fulfiller",), environment, digest(terms), now
            )["fulfiller"]
            scopes = trust["keys"][actor].get("scopes")
            scope = {k: terms[k] for k in ("tenant", "outcome", "responsible", "rule")}
            if (
                proof["claims"]["issued_ms"] < duty["occurred_at_ms"]
                or not isinstance(scopes, list)
                or scope not in scopes
            ):
                raise ValidationError(
                    "fulfillment issuer lacks this historical duty scope"
                )
            self._advance(db, duty, terms, now)
            db.execute(
                "INSERT INTO external_fulfillment VALUES (?,?,?)",
                (identifier, canonical_json(proof), now),
            )
            return self._advance(db, duty, terms, now)

    def sweep(self):
        with self._transaction() as db:
            now = self.clock()
            return [
                self._advance(db, *self._terms(db, row[0]), now)
                for row in db.execute("SELECT id FROM external_duty ORDER BY id")
            ]

    def pending(self):
        with closing(sqlite3.connect(self.path)) as db:
            return [
                {"id": event, **json.loads(raw)}
                for event, raw in db.execute(
                    "SELECT event,detail FROM external_escalation WHERE delivered_ms IS NULL ORDER BY event"
                )
            ]

    def acknowledge(self, event):
        """Confirm delivery only after the trusted sink deduplicates the event ID."""
        with self._transaction() as db:
            if not db.execute(
                "UPDATE external_escalation SET delivered_ms=coalesce(delivered_ms,?) WHERE event=?",
                (self.clock(), event),
            ).rowcount:
                raise ValidationError("unknown escalation event")
