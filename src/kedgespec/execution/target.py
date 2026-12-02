"""Durable state and exclusive-writer primitives for the isolated restart target."""

import hmac
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

from ..serialization import ValidationError


class TargetStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS resource (
                    id TEXT PRIMARY KEY, incarnation TEXT NOT NULL, version INTEGER NOT NULL,
                    unhealthy INTEGER NOT NULL, restart_count INTEGER NOT NULL, last_mode TEXT
                );
                CREATE TABLE IF NOT EXISTS authority (
                    principal TEXT NOT NULL, workload TEXT NOT NULL, credential TEXT NOT NULL,
                    epoch INTEGER NOT NULL, enabled INTEGER NOT NULL, PRIMARY KEY(principal, workload)
                );
                CREATE TABLE IF NOT EXISTS revoked_issuer (id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS operation (
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL, binding TEXT NOT NULL,
                    data TEXT NOT NULL, receipt TEXT, uncertain INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS invocation_progress (
                    operation_id TEXT PRIMARY KEY,
                    phase TEXT NOT NULL CHECK (phase IN ('DISPATCH_PENDING','PROVEN_NON_COMMIT'))
                );
                CREATE TABLE IF NOT EXISTS journal (
                    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, operation_id TEXT NOT NULL, record TEXT NOT NULL
                );
            """)
            from .aggregate import SCHEMA as aggregate_schema
            from .approvals import SCHEMA as approval_schema
            from .duties import SCHEMA as duty_schema

            db.executescript(aggregate_schema + approval_schema + duty_schema)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(
            sqlite3.connect(self.path, timeout=30, isolation_level=None)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def enroll(self, principal: str, workload: str, credential: bytes) -> None:
        if not principal or not workload or len(credential) < 32:
            raise ValidationError(
                "target enrollment requires a principal, workload and strong local credential"
            )
        with self.transaction() as db:
            db.execute(
                """INSERT INTO authority VALUES (?, ?, ?, 1, 1)
                       ON CONFLICT(principal,workload) DO UPDATE SET credential=excluded.credential,
                       epoch=authority.epoch+1, enabled=1""",
                (principal, workload, sha256(credential).hexdigest()),
            )

    def revoke_authority(self, principal: str, workload: str) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE authority SET enabled=0,epoch=epoch+1 WHERE principal=? AND workload=?",
                (principal, workload),
            )

    @staticmethod
    def authenticated(
        db: sqlite3.Connection, actor: dict, credential: bytes
    ) -> sqlite3.Row | None:
        row = db.execute(
            "SELECT * FROM authority WHERE principal=? AND workload=?",
            (actor["principal"], actor["workload"]),
        ).fetchone()
        if row is None or not hmac.compare_digest(
            row["credential"], sha256(credential).hexdigest()
        ):
            return None
        return row

    def revoke_issuer(self, issuer: str) -> None:
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO revoked_issuer VALUES (?)", (issuer,))

    def create(
        self, resource: str, incarnation: str, *, unhealthy: bool = True
    ) -> None:
        if not resource or not incarnation or type(unhealthy) is not bool:
            raise ValidationError(
                "a resource requires a concrete identity, incarnation and health"
            )
        with self.transaction() as db:
            db.execute(
                "INSERT INTO resource VALUES (?, ?, 0, ?, 0, NULL)",
                (resource, incarnation, unhealthy),
            )

    def change(
        self, resource: str, *, unhealthy: bool, incarnation: str | None = None
    ) -> None:
        if type(unhealthy) is not bool or incarnation == "":
            raise ValidationError("target change requires valid health and incarnation")
        with self.transaction() as db:
            count = db.execute(
                """UPDATE resource SET version=version+1, unhealthy=?, incarnation=COALESCE(?,incarnation)
                                  WHERE id=?""",
                (unhealthy, incarnation, resource),
            ).rowcount
            if count != 1:
                raise ValidationError("target resource does not exist")

    def resource(self, resource: str) -> dict:
        with self.transaction() as db:
            row = db.execute(
                "SELECT * FROM resource WHERE id=?", (resource,)
            ).fetchone()
            if row is None:
                raise ValidationError("target resource does not exist")
            return dict(row)
