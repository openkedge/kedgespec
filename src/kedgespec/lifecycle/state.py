"""SQLite deployment journal with a POSIX workspace writer guard and JSON CAS."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from ..serialization import ValidationError, canonical_json, validate_structure
from .records import verify_record
from .workspace import VERSION, Workspace


class StateStore:
    def __init__(self, workspace: Workspace):
        if "binding" in workspace.config:
            raise ValidationError("external workspaces require the binding lifecycle")
        self.workspace = workspace
        self.root = workspace.path("state_dir")

    @contextmanager
    def locked(self) -> Iterator[None]:
        try:
            import fcntl
        except ImportError as exc:
            raise ValidationError(
                "local deployment requires a POSIX workspace writer lock"
            ) from exc
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "writer.lock").open("a") as file:
            fcntl.flock(file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        self.root.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.root / "state.sqlite", timeout=30)
        try:
            with connection:
                connection.execute("PRAGMA synchronous=FULL")
                connection.execute("PRAGMA foreign_keys=ON")
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS workspace (singleton INTEGER PRIMARY KEY CHECK (singleton = 1), payload TEXT NOT NULL)"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS records (sequence INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL)"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS approvals (plan TEXT PRIMARY KEY, record TEXT NOT NULL REFERENCES records(id))"
                )
                yield connection
        finally:
            connection.close()

    def _initial(self) -> dict:
        return {
            "version": VERSION,
            "workspace": self.workspace.id,
            "generation": 0,
            "deployed": None,
            "last_observed": None,
            "pending": None,
            "last_operation": None,
        }

    def read_raw(self) -> str | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM workspace WHERE singleton = 1"
            ).fetchone()
        return row[0] if row else None

    def read(self) -> dict:
        raw = self.read_raw()
        result = json.loads(raw) if raw else self._initial()
        validate_structure("governance-state", result, result.get("version", VERSION))
        if result["workspace"] != self.workspace.id:
            raise ValidationError("the state backend belongs to a different workspace")
        return result

    def save(self, previous: dict, current: dict, *records: dict) -> None:
        validate_structure("governance-state", current, current.get("version", VERSION))
        if (
            not previous["generation"]
            <= current["generation"]
            <= previous["generation"] + 1
        ):
            raise ValidationError("invalid state generation transition")
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO workspace VALUES (1, ?)",
                (canonical_json(self._initial()),),
            )
            update = db.execute(
                "UPDATE workspace SET payload = ? WHERE singleton = 1 AND payload = ?",
                (canonical_json(current), canonical_json(previous)),
            )
            if update.rowcount != 1:
                raise ValidationError("deployment state changed during the transaction")
            self._write_records(db, records)

    def append(self, *records: dict) -> None:
        with self._db() as db:
            self._write_records(db, records)

    def _write_records(self, db: sqlite3.Connection, records: tuple[dict, ...]) -> None:
        for item in records:
            verify_record(item)
            db.execute(
                "INSERT OR IGNORE INTO records (id,payload) VALUES (?,?)",
                (item["id"], canonical_json(item)),
            )

    def approve(self, item: dict) -> None:
        with self._db() as db:
            self._write_records(db, (item,))
            db.execute(
                "INSERT OR IGNORE INTO approvals VALUES (?, ?)",
                (item["plan"], item["id"]),
            )

    def approval(self, plan: str) -> dict | None:
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM approvals JOIN records ON record = id WHERE plan = ?",
                (plan,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def verification(self, deployment: dict) -> dict:
        """Look up the input pins anchored by this generation's verification record."""
        with self._db() as db:
            row = db.execute(
                "SELECT payload FROM records WHERE id = ?",
                (deployment["verified_record"],),
            ).fetchone()
        if row is None:
            raise ValidationError("deployment verification record is missing")
        item = json.loads(row[0])
        verify_record(item)
        pointer = deployment["pointer"]
        if (
            item["id"] != deployment["verified_record"]
            or item["event"] != "DEPLOYMENT_VERIFIED"
            or item["workspace"] != self.workspace.id
            or item["generation"] != pointer["generation"]
            or item["plan"] != pointer["plan"]
        ):
            raise ValidationError("verification record does not match this deployment")
        # Existing generations predate input pins and need one reviewed update.
        return item["detail"]

    def records(self) -> list[dict]:
        with self._db() as db:
            return [
                json.loads(row[0])
                for row in db.execute("SELECT payload FROM records ORDER BY sequence")
            ]
