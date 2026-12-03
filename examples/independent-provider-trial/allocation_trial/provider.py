"""Own the sample application's SQLite allocation and recovery boundary."""

import hmac
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_hex
from time import time

from kedgespec.case import Observation, Proposal, Snapshot

SHARED_LIMIT = 7
HIGH_IMPACT = 3
OBSERVATION_TTL = 30
APPROVAL_TTL = 120
SCOPE = "trial"
POOL_MAXIMA = {"priority": 4, "standard": 3, "reserve": 4}
APPROVAL_RULE = ("high-impact-allocation", "operator-review", "capacity-operator")
SCHEMA = """
CREATE TABLE IF NOT EXISTS pool (
    id TEXT PRIMARY KEY, incarnation TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0, maximum INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS actor (
    principal TEXT PRIMARY KEY, workload TEXT NOT NULL,
    credential BLOB NOT NULL, epoch INTEGER NOT NULL DEFAULT 1, enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS approval (
    operation_id TEXT PRIMARY KEY, operation_digest TEXT NOT NULL, epoch INTEGER NOT NULL,
    grant_id TEXT UNIQUE, expires_at INTEGER, state TEXT NOT NULL
        CHECK (state IN ('REQUESTED','GRANTED','CONSUMED'))
);
CREATE TABLE IF NOT EXISTS allocation (
    operation_id TEXT PRIMARY KEY, operation_digest TEXT NOT NULL, pool TEXT NOT NULL REFERENCES pool(id),
    units INTEGER NOT NULL CHECK (units > 0), receipt TEXT NOT NULL, released_at INTEGER
);
CREATE TABLE IF NOT EXISTS duty (
    operation_id TEXT PRIMARY KEY REFERENCES allocation(operation_id),
    receipt_id TEXT NOT NULL, responsible TEXT NOT NULL, deadline INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING','SATISFIED','VIOLATED')),
    recovery TEXT
);
CREATE TABLE IF NOT EXISTS completion (
    operation_id TEXT PRIMARY KEY REFERENCES allocation(operation_id),
    receipt_id TEXT NOT NULL, completed_at INTEGER NOT NULL
);
"""


class Refused(Exception):
    def __init__(self, code, **details):
        super().__init__(code)
        self.result = {"status": "REFUSED", "code": code, **details}


def encoded(data):
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def identifier(kind, body):
    return "sha256:" + sha256(encoded({"kind": kind, "body": body})).hexdigest()


def now():
    return int(time())


def credentials_hash(credential):
    return sha256(credential).digest()


class Target:
    def __init__(self, path):
        self.path = path.resolve()

    def initialize(self, actors):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript(SCHEMA)
            db.executemany(
                "INSERT INTO pool(id,incarnation,maximum) VALUES (?, ?, ?)",
                [
                    (name, token_hex(16), maximum)
                    for name, maximum in POOL_MAXIMA.items()
                ],
            )
            db.executemany(
                "INSERT INTO actor(principal,workload,credential) VALUES (?, ?, ?)",
                [
                    (name, workload, credentials_hash(credential))
                    for name, (workload, credential) in actors.items()
                ],
            )

    @contextmanager
    def connect(self, *, write=False):
        url = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(url, uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db


def pool_view(db, resource):
    row = db.execute(
        """SELECT p.*, COALESCE(SUM(a.units), 0) AS used FROM pool p
           LEFT JOIN allocation a ON a.pool=p.id AND a.released_at IS NULL
           WHERE p.id=? GROUP BY p.id""",
        (resource,),
    ).fetchone()
    if row is None:
        raise Refused("UNKNOWN_RESOURCE")
    return dict(row)


def proof_terms(operation, row):
    return {
        "operation": operation.digest,
        "resource": row["id"],
        "incarnation": row["incarnation"],
        "version": row["version"],
        "maximum": row["maximum"],
        "used": row["used"],
    }


class Witness:
    """A fixture role with its own registered identity, key and purpose."""

    def __init__(self, issuer, purpose, key):
        self.issuer, self.purpose, self.key = issuer, purpose, key

    def issue(self, terms, *, at=None):
        issued = now() if at is None else at
        body = {
            "issuer": self.issuer,
            "purpose": self.purpose,
            "issued_at": issued,
            "expires_at": issued + OBSERVATION_TTL,
            "terms": terms,
        }
        return {**body, "mac": hmac.digest(self.key, encoded(body), "sha256").hex()}

    def verified(self, envelope, terms, at):
        if not isinstance(envelope, dict) or set(envelope) != {
            "issuer",
            "purpose",
            "issued_at",
            "expires_at",
            "terms",
            "mac",
        }:
            return False
        body = {key: value for key, value in envelope.items() if key != "mac"}
        issued, expires = body["issued_at"], body["expires_at"]
        if (
            body["issuer"] != self.issuer
            or body["purpose"] != self.purpose
            or type(issued) is not int
            or type(expires) is not int
            or not issued <= at < expires
            or expires - issued != OBSERVATION_TTL
            or not isinstance(envelope["mac"], str)
            or not envelope["mac"].isascii()
        ):
            return False
        return hmac.compare_digest(
            hmac.digest(self.key, encoded(body), "sha256").hex(), envelope["mac"]
        ) and encoded(body["terms"]) == encoded(terms)


def proposal(operation, evidence):
    terms = evidence["terms"]
    observed = datetime.fromtimestamp(evidence["issued_at"], UTC)
    units = operation.document["parameters"]["units"]
    facts = {
        "high_impact": units >= HIGH_IMPACT,
        "within_pool_limit": units <= terms["maximum"] - terms["used"],
        "priority": terms["resource"] == "priority",
    }
    return Proposal(
        operation.action,
        Snapshot(
            identifier("allocation-snapshot", evidence),
            observed,
            tuple(
                Observation(
                    name,
                    name,
                    value,
                    observed,
                    resource=terms["resource"],
                    source=evidence["issuer"],
                )
                for name, value in facts.items()
            ),
        ),
    )


class FixtureObserver:
    """Read the target outside the candidate client and attest completed test jobs."""

    def __init__(self, target, observation, recovery):
        self.target, self.observation, self.recovery = target, observation, recovery

    def state(self, resource):
        with self.target.connect() as db:
            return pool_view(db, resource)

    def observe(self, operation, *, at=None):
        return self.observation.issue(
            proof_terms(operation, self.state(operation.action["resource"])), at=at
        )

    def inspect(self):
        with self.target.connect() as db:
            return {
                "pools": {name: pool_view(db, name) for name in POOL_MAXIMA},
                "allocations": [
                    dict(row)
                    for row in db.execute(
                        "SELECT operation_id,operation_digest,pool,units,released_at FROM allocation ORDER BY operation_id"
                    )
                ],
                "duties": [
                    dict(row)
                    for row in db.execute("SELECT * FROM duty ORDER BY operation_id")
                ],
                "approval": {
                    row["operation_id"]: row["state"]
                    for row in db.execute("SELECT * FROM approval")
                },
            }

    def finish_test_job(self, operation, receipt_id):
        # This trusted fixture endpoint represents the independent job owner.
        with self.target.connect(write=True) as db:
            allocation = db.execute(
                "SELECT * FROM allocation WHERE operation_id=?", (operation.id,)
            ).fetchone()
            if allocation is None or allocation["operation_digest"] != operation.digest:
                raise Refused("UNKNOWN_ORIGINAL_OPERATION")
            terms = recovery_terms(allocation, receipt_id)
            db.execute(
                "INSERT OR IGNORE INTO completion VALUES (?, ?, ?)",
                (operation.id, receipt_id, now()),
            )
        return self.recovery.issue(terms)


def recovery_terms(row, receipt_id):
    saved = json.loads(row["receipt"])
    if saved["id"] != receipt_id:
        raise Refused("ORIGINAL_RECEIPT_MISMATCH")
    return {
        "operation": row["operation_digest"],
        "receipt": receipt_id,
        "pool": row["pool"],
        "incarnation": saved["incarnation"],
        "outcome": "test_job_finished",
    }


class AllocationProvider:
    def __init__(self, target, contract, harness, operator, observation, recovery):
        self.target, self.contract, self.harness = target, contract, harness
        self.operator = credentials_hash(operator)
        self.observation, self.recovery = observation, recovery

    def actor(self, db, operation, credential):
        self.contract.validate_operation(operation)
        actor = operation.document["actor"]
        row = db.execute(
            "SELECT * FROM actor WHERE principal=?", (actor["principal"],)
        ).fetchone()
        if (
            row is None
            or not row["enabled"]
            or row["workload"] != actor["workload"]
            or operation.document["scope"] != SCOPE
            or not hmac.compare_digest(row["credential"], credentials_hash(credential))
        ):
            raise Refused("ACTOR_NOT_ENROLLED")
        return row

    def original(self, db, operation):
        row = db.execute(
            "SELECT * FROM allocation WHERE operation_id=?", (operation.id,)
        ).fetchone()
        if row is not None and row["operation_digest"] != operation.digest:
            raise Refused("ORIGINAL_OPERATION_MISMATCH")
        return row

    def admission(self, db, operation, evidence, at):
        if operation.document["mandatory"] != self.contract.enforcement:
            raise Refused("STALE_GOVERNANCE")
        resource = operation.document["resource"]
        row = pool_view(db, resource["id"])
        if (row["incarnation"], row["version"]) != (
            resource["incarnation"],
            resource["state_version"],
        ):
            raise Refused("TARGET_CHANGED")
        terms = proof_terms(operation, row)
        if not self.observation.verified(evidence, terms, at):
            raise Refused("OBSERVATION_INVALID_OR_STALE")
        case = proposal(operation, evidence)
        decision = self.contract.authorize(case).to_dict()
        if decision["verdict"] != "CEDAR_AUTHORIZED":
            raise Refused("NATIVE_CEDAR_DENIED", decision=decision)
        applicable = self.harness.requirements(case.action, case.snapshot).to_dict()
        required = [
            (req["rule"], req["id"], (req.get("payload") or {}).get("authority"))
            for req in applicable["outstanding_requirements"]
            if req["kind"] == "approval"
        ]
        expected = (
            [APPROVAL_RULE]
            if operation.document["parameters"]["units"] >= HIGH_IMPACT
            else []
        )
        if required != expected or len(required) != len(
            applicable["outstanding_requirements"]
        ):
            raise Refused("APPLICABLE_REQUIREMENTS_UNRESOLVED")
        return row, decision, applicable

    def request(self, operation, credential, evidence):
        with self.target.connect(write=True) as db:
            actor = self.actor(db, operation, credential)
            if self.original(db, operation):
                raise Refused("OPERATION_ALREADY_COMMITTED")
            _, _, requirements = self.admission(db, operation, evidence, now())
            if not requirements["outstanding_requirements"]:
                raise Refused("APPROVAL_NOT_APPLICABLE")
            db.execute(
                "INSERT OR IGNORE INTO approval VALUES (?, ?, ?, NULL, NULL, 'REQUESTED')",
                (operation.id, operation.digest, actor["epoch"]),
            )
            row = db.execute(
                "SELECT * FROM approval WHERE operation_id=?", (operation.id,)
            ).fetchone()
            if (row["operation_digest"], row["epoch"]) != (
                operation.digest,
                actor["epoch"],
            ):
                raise Refused("APPROVAL_BINDING_MISMATCH")
            return {
                "operation": operation.document,
                "rule": APPROVAL_RULE[0],
                "requirement": APPROVAL_RULE[1],
                "authority": APPROVAL_RULE[2],
                "state": row["state"],
            }

    def grant(self, operation, operator_credential):
        if not hmac.compare_digest(
            self.operator, credentials_hash(operator_credential)
        ):
            raise Refused("OPERATOR_NOT_ENROLLED")
        self.contract.validate_operation(operation)
        with self.target.connect(write=True) as db:
            actor = db.execute(
                "SELECT * FROM actor WHERE principal=?",
                (operation.action["principal"],),
            ).fetchone()
            if (
                actor is None
                or not actor["enabled"]
                or operation.document["mandatory"] != self.contract.enforcement
            ):
                raise Refused("APPROVAL_AUTHORITY_CHANGED")
            grant = token_hex(24)
            changed = db.execute(
                """UPDATE approval SET state='GRANTED', grant_id=?, expires_at=?
                   WHERE operation_id=? AND operation_digest=? AND epoch=? AND state='REQUESTED'""",
                (
                    grant,
                    now() + APPROVAL_TTL,
                    operation.id,
                    operation.digest,
                    actor["epoch"],
                ),
            )
            if changed.rowcount != 1:
                raise Refused("APPROVAL_REQUEST_NOT_CURRENT")
            return grant

    def allocate(self, operation, credential, evidence, *, grant=None):
        try:
            with self.target.connect(write=True) as db:
                actor = self.actor(db, operation, credential)
                if prior := self.original(db, operation):
                    return {
                        "status": "HISTORICAL_RESULT",
                        "receipt": json.loads(prior["receipt"]),
                    }
                stamp = now()
                resource, decision, requirements = self.admission(
                    db, operation, evidence, stamp
                )
                if requirements["outstanding_requirements"]:
                    if grant is None:
                        raise Refused(
                            "APPROVAL_OUTSTANDING",
                            decision=decision,
                            requirements=requirements,
                        )
                    approval = db.execute(
                        "SELECT * FROM approval WHERE grant_id=?", (grant,)
                    ).fetchone()
                    if approval is None or (
                        approval["operation_digest"],
                        approval["epoch"],
                    ) != (operation.digest, actor["epoch"]):
                        raise Refused("APPROVAL_BINDING_MISMATCH")
                    if (
                        approval["state"] != "GRANTED"
                        or stamp >= approval["expires_at"]
                    ):
                        raise Refused("APPROVAL_NOT_CURRENT")
                units = operation.document["parameters"]["units"]
                # Calculate physical capacity independently from the KedgeSpec profile.
                used = db.execute(
                    "SELECT COALESCE(SUM(units), 0) FROM allocation WHERE released_at IS NULL"
                ).fetchone()[0]
                if used + units > SHARED_LIMIT:
                    raise Refused(
                        "APP_CAPACITY_EXHAUSTED", used=used, total=SHARED_LIMIT
                    )
                stamp = now()
                if not self.observation.verified(
                    evidence, proof_terms(operation, resource), stamp
                ):
                    raise Refused("OBSERVATION_INVALID_OR_STALE")
                if requirements["outstanding_requirements"]:
                    if stamp >= approval["expires_at"]:
                        raise Refused("APPROVAL_NOT_CURRENT")
                    db.execute(
                        "UPDATE approval SET state='CONSUMED' WHERE grant_id=?",
                        (grant,),
                    )
                db.execute(
                    "UPDATE pool SET version=version+1 WHERE id=?", (resource["id"],)
                )
                body = {
                    "operation_id": operation.id,
                    "operation": operation.digest,
                    "pool": resource["id"],
                    "incarnation": resource["incarnation"],
                    "version": resource["version"] + 1,
                    "units": units,
                    "committed_at": stamp,
                    "authorization": decision["id"],
                    "observation": identifier("observation", evidence),
                }
                receipt = {"id": identifier("allocation-receipt", body), **body}
                db.execute(
                    "INSERT INTO allocation VALUES (?, ?, ?, ?, ?, NULL)",
                    (
                        operation.id,
                        operation.digest,
                        resource["id"],
                        units,
                        encoded(receipt).decode(),
                    ),
                )
                db.execute(
                    "INSERT INTO duty VALUES (?, ?, ?, ?, 'PENDING', NULL)",
                    (
                        operation.id,
                        receipt["id"],
                        operation.action["principal"],
                        stamp + 120,
                    ),
                )
                return {"status": "COMMITTED", "receipt": receipt, "decision": decision}
        except Refused as error:
            return error.result

    def reconcile(self, operation, credential):
        try:
            with self.target.connect() as db:
                self.actor(db, operation, credential)
                prior = self.original(db, operation)
                if prior is None:
                    return {"status": "NO_RECEIPT"}
                return {
                    "status": "HISTORICAL_RESULT",
                    "receipt": json.loads(prior["receipt"]),
                }
        except Refused as error:
            return error.result

    def release(self, operation, credential, receipt_id, evidence):
        try:
            with self.target.connect(write=True) as db:
                self.actor(db, operation, credential)
                row = self.original(db, operation)
                if row is None:
                    raise Refused("UNKNOWN_ORIGINAL_OPERATION")
                terms = recovery_terms(row, receipt_id)
                if row["released_at"] is not None:
                    return {"status": "ALREADY_RELEASED", "receipt": receipt_id}
                done = db.execute(
                    "SELECT * FROM completion WHERE operation_id=? AND receipt_id=?",
                    (operation.id, receipt_id),
                ).fetchone()
                stamp = now()
                if (
                    done is None
                    or not self.recovery.verified(evidence, terms, stamp)
                    or evidence["issued_at"] < done["completed_at"]
                    or pool_view(db, row["pool"])["incarnation"] != terms["incarnation"]
                ):
                    raise Refused("RECOVERY_EVIDENCE_REQUIRED")
                db.execute(
                    "UPDATE allocation SET released_at=? WHERE operation_id=?",
                    (stamp, operation.id),
                )
                db.execute(
                    "UPDATE pool SET version=version+1 WHERE id=?", (row["pool"],)
                )
                db.execute(
                    """UPDATE duty SET state=CASE WHEN deadline>? THEN 'SATISFIED' ELSE 'VIOLATED' END,
                       recovery=? WHERE operation_id=?""",
                    (stamp, identifier("completed-job", evidence), operation.id),
                )
                return {
                    "status": "RELEASED",
                    "receipt": receipt_id,
                    "units": row["units"],
                }
        except Refused as error:
            return error.result
