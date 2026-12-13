"""Deployment stream with a separately administered, monotonic cutover checkpoint."""

from contextlib import contextmanager
from uuid import uuid4

from ..serialization import ValidationError, canonical_json, digest
from .journal import checked, entry, heads, tip


@contextmanager
def connect(dsn):
    try:
        import psycopg
    except ImportError as exc:
        raise ValidationError("install kedgespec[team] to use PostgreSQL") from exc
    try:
        with psycopg.connect(dsn, connect_timeout=8) as conn:
            yield conn
    except psycopg.Error as exc:
        raise ValidationError(
            "deployment backend unavailable or transaction refused"
        ) from exc


def history(db):
    return checked(
        row[0]
        for row in db.execute("SELECT payload FROM public.ks_journal ORDER BY seq")
    )


def insert(db, row):
    db.execute(
        "INSERT INTO public.ks_journal (id,payload) VALUES (%s,%s::jsonb)",
        (row["id"], canonical_json(row)),
    )


def backup(rows, lineage):
    if any(
        state["pending"] or not state["verified"]["verified"]
        for state in heads(rows).values()
    ):
        raise ValidationError("cannot migrate unresolved deployment")
    body = {
        "version": "1",
        "lineage": lineage,
        "history": checked(rows),
        "head": tip(rows),
    }
    return {"id": digest(body), **body}


class PostgresJournal:
    def __init__(self, dsn, guard):
        if not dsn or not guard or guard == dsn:
            raise ValidationError("use separate journal and checkpoint connections")
        self.dsn = dsn
        self.guard = guard

    def initialize(self, snapshot=None):
        # Restore always starts disconnected from the active writer lease.
        if snapshot is not None and snapshot != backup(
            snapshot["history"], snapshot["lineage"]
        ):
            raise ValidationError("invalid backup identity")
        lineage = snapshot["lineage"] if snapshot else str(uuid4())
        instance = str(uuid4())
        with connect(self.guard) as guard, connect(self.dsn) as db:
            guard.execute("""CREATE TABLE IF NOT EXISTS public.ks_checkpoint(
             singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
             lineage text NOT NULL, instance text NOT NULL, head text)""")
            guard.execute(
                """CREATE TABLE IF NOT EXISTS public.ks_cutovers(instance text PRIMARY KEY,evidence jsonb NOT NULL)"""
            )
            db.execute("""CREATE TABLE public.ks_identity(
              singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),lineage text NOT NULL,instance text NOT NULL)""")
            db.execute("""CREATE TABLE public.ks_journal(
             seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,id text UNIQUE NOT NULL,payload jsonb NOT NULL)""")
            db.execute("""CREATE FUNCTION public.ks_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
              BEGIN RAISE EXCEPTION 'append only'; END $$""")
            for table in ("ks_identity", "ks_journal"):
                db.execute(
                    "CREATE TRIGGER immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public."
                    + table
                    + " FOR EACH STATEMENT EXECUTE FUNCTION public.ks_immutable()"
                )
            db.execute(
                "INSERT INTO public.ks_identity (lineage,instance) VALUES (%s,%s)",
                (lineage, instance),
            )
            if snapshot:
                for row in snapshot["history"]:
                    insert(db, row)
            else:
                guard.execute(
                    "INSERT INTO public.ks_checkpoint(lineage,instance) VALUES (%s,%s)",
                    (lineage, instance),
                )
        return self.audit()

    def history(self):
        with connect(self.dsn) as db:
            return history(db)

    @staticmethod
    def _read(guard, db, lock=False):
        gate = guard.execute(
            "SELECT lineage,instance,head FROM public.ks_checkpoint"
            + (" FOR UPDATE" if lock else "")
        ).fetchone()
        source = db.execute(
            "SELECT lineage,instance FROM public.ks_identity"
        ).fetchone()
        rows = history(db)
        return gate, source, rows

    def audit(self):
        with connect(self.guard) as guard, connect(self.dsn) as db:
            gate, source, rows = self._read(guard, db)
        return {
            "lineage": source[0],
            "instance": source[1],
            "head": tip(rows),
            "events": len(rows),
            "active": gate == (*source, tip(rows)),
            "checkpoint": gate and list(gate),
        }

    def token(self):
        status = self.audit()
        if not status["active"]:
            raise ValidationError("inactive or stale deployment journal")
        return status["instance"]

    def export(self):
        with connect(self.guard) as guard, connect(self.dsn) as db:
            gate, source, rows = self._read(guard, db)
            if gate != (*source, tip(rows)):
                raise ValidationError("cannot export inactive journal")
            return backup(rows, source[0])

    def append(self, previous, event, state):
        row = entry(previous, event, state)
        # Checkpoint commits first. A crash in the commit gap disables writes.
        with connect(self.dsn) as db, connect(self.guard) as guard:
            gate, source, rows = self._read(guard, db, True)
            if gate != (*source, previous) or tip(rows) != previous:
                raise ValidationError("STALE_PLAN: fenced deployment writer")
            prior = heads(rows).get(state["identity"])
            generation = prior["generation"] if prior else 0
            if event == "INTENT":
                if (
                    state["release"]["backend"] != source[1]
                    or (prior and prior["pending"])
                    or state["generation"] != generation
                    or state["release"]["journal"] != previous
                ):
                    raise ValidationError("invalid intent or generation")
            elif (
                event not in ("VERIFIED", "PARTIAL")
                or not prior
                or not prior["pending"]
                or state["generation"] != generation + (event == "VERIFIED")
                or any(
                    state[k] != prior[k]
                    for k in ("release", "approval", "workspace", "identity")
                )
                or (
                    event == "VERIFIED"
                    and (state["pending"] or not state["verified"]["verified"])
                )
            ):
                raise ValidationError("invalid deployment transition")
            insert(db, row)
            guard.execute("UPDATE public.ks_checkpoint SET head=%s", (row["id"],))
        return row

    def enable(self, reviewed, evidence):
        # The checkpoint must still reference the exact backup and previous writer.
        with connect(self.dsn) as db, connect(self.guard) as guard:
            gate, source, rows = self._read(guard, db, True)
            if (
                rows
                and not gate
                and reviewed["checkpoint"] is None
                and source[0] == digest({"origin": rows[0]["id"]})
            ):
                guard.execute(
                    "INSERT INTO public.ks_checkpoint(lineage,instance,head) VALUES (%s,'sqlite',%s)",
                    (source[0], tip(rows)),
                )
                gate = (source[0], "sqlite", tip(rows))
                reviewed = {**reviewed, "checkpoint": list(gate)}
            if (
                not rows
                or not gate
                or gate[0] != source[0]
                or gate[2] != tip(rows)
                or reviewed["instance"] != source[1]
                or reviewed["head"] != tip(rows)
                or reviewed["checkpoint"] != list(gate)
                or gate[1] == source[1]
            ):
                raise ValidationError(
                    "cutover requires the current checkpoint and an isolated restore"
                )
            backup(rows, source[0])
            guard.execute(
                "INSERT INTO public.ks_cutovers VALUES(%s,%s::jsonb)",
                (source[1], canonical_json(evidence)),
            )
            guard.execute("UPDATE public.ks_checkpoint SET instance=%s", (source[1],))
        return self.audit()
