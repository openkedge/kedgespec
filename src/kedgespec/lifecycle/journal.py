"""One append-only, compare-and-swap deployment history per backend."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Protocol

from ..serialization import ValidationError, canonical_json, digest


class Journal(Protocol):
    def token(self) -> str: ...
    def history(self) -> list[dict]: ...
    def append(self, previous: str | None, event: str, state: dict) -> dict: ...


def entry(previous, event, state):
    body = {"previous": previous, "event": event, "state": state}
    return {"id": digest(body), **body}


def checked(rows):
    previous = None
    result = []
    for row in rows:
        if entry(previous, row["event"], row["state"]) != row:
            raise ValidationError("invalid deployment journal chain")
        previous = row["id"]
        result.append(row)
    return result


class SQLiteJournal:
    def __init__(self, path: Path):
        self.path = path.resolve()

    def token(self):
        # History remains readable for audit and idempotent cutover, but a
        # sealed origin no longer represents the active deployment backend.
        if self.path.exists():
            with closing(
                sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
            ) as db:
                self._require_active(db)
        return "local_sqlite"

    @staticmethod
    def _require_active(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='sealed'").fetchone():
            raise ValidationError("local deployment journal sealed for migration")

    def seal(self, previous, successor):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT id FROM deployments ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            if not current or current[0] != previous:
                raise ValidationError("local deployment advanced during cutover")
            db.execute(
                "CREATE TABLE IF NOT EXISTS sealed(successor TEXT UNIQUE NOT NULL)"
            )
            existing = db.execute("SELECT successor FROM sealed").fetchone()
            if existing and existing[0] != successor:
                raise ValidationError("another successor already owns the cutover")
            db.execute("INSERT OR IGNORE INTO sealed VALUES (?)", (successor,))

    def history(self):
        if not self.path.exists():
            return []
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            return checked(
                json.loads(x[0])
                for x in db.execute("SELECT payload FROM deployments ORDER BY seq")
            )

    def append(self, previous, event, state):
        row = entry(previous, event, state)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS deployments(seq INTEGER PRIMARY KEY, id TEXT UNIQUE, payload TEXT NOT NULL)"
            )
            self._require_active(db)
            head = db.execute(
                "SELECT id FROM deployments ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            if (head[0] if head else None) != previous:
                raise ValidationError("STALE_PLAN: deployment journal advanced")
            db.execute(
                "INSERT INTO deployments(id,payload) VALUES (?,?)",
                (row["id"], canonical_json(row)),
            )
        return row


def heads(history):
    return {row["state"]["identity"]: row["state"] for row in history}


def tip(history):
    return history[-1]["id"] if history else None
