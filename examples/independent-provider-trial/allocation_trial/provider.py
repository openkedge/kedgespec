"""Own the sample application's SQLite allocation and recovery boundary."""

import hmac
import json
import sqlite3
from contextlib import closing, contextmanager
from copy import deepcopy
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
CREATE TABLE IF NOT EXISTS active_governance (
    slot INTEGER PRIMARY KEY CHECK (slot = 1), enforcement TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval (
    operation_id TEXT PRIMARY KEY, operation_digest TEXT NOT NULL, epoch INTEGER NOT NULL,
    grant_id TEXT UNIQUE, expires_at INTEGER, state TEXT NOT NULL
        CHECK (state IN ('REQUESTED','GRANTED','CONSUMED','REVOKED'))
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

    def activate(self, contract, *, previous=None):
        """Install reviewed governance under the same writer lock as effects."""
        with self.connect(write=True) as db:
            if previous is None:
                changed = db.execute(
                    "INSERT OR IGNORE INTO active_governance VALUES (1, ?)",
                    (contract.enforcement,),
                )
            else:
                changed = db.execute(
                    "UPDATE active_governance SET enforcement=? WHERE slot=1 AND enforcement=?",
                    (contract.enforcement, previous),
                )
            if changed.rowcount != 1:
                raise Refused("GOVERNANCE_INSTALLATION_CONFLICT")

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

    def __init__(self, issuer, purpose, key, *, max_age=OBSERVATION_TTL):
        self.issuer, self.purpose, self.key = issuer, purpose, key
        self.max_age = max_age

    def issue(self, terms, *, at=None):
        issued = now() if at is None else at
        body = {
            "issuer": self.issuer,
            "purpose": self.purpose,
            "issued_at": issued,
            "expires_at": issued + self.max_age,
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
            or expires - issued != self.max_age
            or not isinstance(envelope["mac"], str)
            or not envelope["mac"].isascii()
        ):
            return False
        return hmac.compare_digest(
            hmac.digest(self.key, encoded(body), "sha256").hex(), envelope["mac"]
        ) and encoded(body["terms"]) == encoded(terms)


def proposal(operation, evidence, composition=None):
    terms = evidence["terms"]
    observed = datetime.fromtimestamp(evidence["issued_at"], UTC)
    units = operation.document["parameters"]["units"]
    facts = {
        **(
            {composition["quantity_fact"]: units}
            if composition
            else {"high_impact": units >= HIGH_IMPACT}
        ),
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

    def authority_epoch(self, principal):
        with self.target.connect() as db:
            return db.execute(
                "SELECT epoch FROM actor WHERE principal=?", (principal,)
            ).fetchone()[0]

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
        self.composition = contract.composition
        if self.composition:
            qualified = contract.installed.qualification["requirements"]
            witnesses = [
                item["payload"]
                for item in qualified
                if item["kind"] == "fresh_evidence"
            ]
            if (
                not witnesses
                or self.composition["boundary"] != "allocation-trial-sqlite"
                or harness.capabilities()["digest"] != contract.compilation.spec.digest
                or self.composition["quantity_parameter"] != "units"
                or self.composition["quantity_fact"] != "requested_units"
                or self.composition["obligation"]["outcome"] != "test_job_finished"
                or any(
                    item["fact"] != "within_pool_limit"
                    or item["source_profile"] != observation.issuer
                    or item["max_age_seconds"] != observation.max_age
                    for item in witnesses
                )
            ):
                raise Refused("UNSUPPORTED_PROVIDER_COMPOSITION")
            self.budget = self.composition["budget"]
            self.budget_epoch = identifier("capacity-epoch", self.budget)

    def actor(self, db, operation, credential, *, current=False):
        self.contract.validate_operation(operation)
        actor = operation.document["actor"]
        row = db.execute(
            "SELECT * FROM actor WHERE principal=?", (actor["principal"],)
        ).fetchone()
        if (
            row is None
            or not row["enabled"]
            or row["workload"] != actor["workload"]
            or operation.document["scope"]
            != (self.budget["scope"] if self.composition else SCOPE)
            or not hmac.compare_digest(row["credential"], credentials_hash(credential))
        ):
            raise Refused("ACTOR_NOT_ENROLLED")
        if (
            current
            and self.composition
            and operation.document["parameters"].get("authority_epoch") != row["epoch"]
        ):
            raise Refused("STALE_AUTHORITY")
        return row

    def require_current_governance(self, db, operation):
        active = self.contract.enforcement
        if self.composition:
            row = db.execute(
                "SELECT enforcement FROM active_governance WHERE slot=1"
            ).fetchone()
            if row is None or row["enforcement"] != active:
                raise Refused("STALE_GOVERNANCE")
        if operation.document["mandatory"] != active:
            raise Refused("STALE_GOVERNANCE")

    def original(self, db, operation):
        row = db.execute(
            "SELECT * FROM allocation WHERE operation_id=?", (operation.id,)
        ).fetchone()
        if row is not None and row["operation_digest"] != operation.digest:
            raise Refused("ORIGINAL_OPERATION_MISMATCH")
        return row

    def admission(self, db, operation, evidence, at):
        self.require_current_governance(db, operation)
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
        case = proposal(operation, evidence, self.composition)
        decision = self.contract.authorize(case).to_dict()
        if decision["verdict"] != "CEDAR_AUTHORIZED":
            raise Refused("NATIVE_CEDAR_DENIED", decision=decision)
        applicable = self.harness.requirements(case.action, case.snapshot).to_dict()
        outstanding = applicable["outstanding_requirements"]
        approvals = [req for req in outstanding if req["kind"] == "approval"]
        required = [
            (req["rule"], req["id"], (req.get("payload") or {}).get("authority"))
            for req in approvals
        ]
        if self.composition:
            if len(approvals) > 1 or (required and required[0][2] != APPROVAL_RULE[2]):
                raise Refused("APPROVING_AUTHORITY_UNRESOLVED")
            if {req["kind"] for req in outstanding} - {
                "approval",
                "reservation",
                "fresh_evidence",
            }:
                raise Refused("APPLICABLE_REQUIREMENTS_UNRESOLVED")
        else:
            expected = (
                [APPROVAL_RULE]
                if operation.document["parameters"]["units"] >= HIGH_IMPACT
                else []
            )
            if required != expected or len(required) != len(outstanding):
                raise Refused("APPLICABLE_REQUIREMENTS_UNRESOLVED")
        return row, decision, approvals

    def request(self, operation, credential, evidence):
        with self.target.connect(write=True) as db:
            actor = self.actor(db, operation, credential, current=True)
            if self.original(db, operation):
                raise Refused("OPERATION_ALREADY_COMMITTED")
            _, _, requirements = self.admission(db, operation, evidence, now())
            if not requirements:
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
                "rule": requirements[0]["rule"],
                "requirement": requirements[0]["id"],
                "authority": requirements[0]["payload"]["authority"],
                "state": row["state"],
            }

    def grant(self, operation, operator_credential):
        if not hmac.compare_digest(
            self.operator, credentials_hash(operator_credential)
        ):
            raise Refused("OPERATOR_NOT_ENROLLED")
        self.contract.validate_operation(operation)
        with self.target.connect(write=True) as db:
            self.require_current_governance(db, operation)
            actor = db.execute(
                "SELECT * FROM actor WHERE principal=?",
                (operation.action["principal"],),
            ).fetchone()
            if (
                actor is None
                or not actor["enabled"]
                or (
                    self.composition
                    and operation.document["parameters"].get("authority_epoch")
                    != actor["epoch"]
                )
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

    def revoke(self, operation, operator_credential):
        if not hmac.compare_digest(
            self.operator, credentials_hash(operator_credential)
        ):
            raise Refused("OPERATOR_NOT_ENROLLED")
        self.contract.validate_operation(operation)
        with self.target.connect(write=True) as db:
            self.require_current_governance(db, operation)
            updated = db.execute(
                "UPDATE approval SET state='REVOKED' WHERE operation_digest=? AND state='GRANTED'",
                (operation.digest,),
            )
            if updated.rowcount != 1:
                raise Refused("APPROVAL_NOT_CURRENT")

    def capacity(self, db, operation, units):
        used = db.execute(
            "SELECT COALESCE(SUM(units), 0) FROM allocation WHERE released_at IS NULL"
        ).fetchone()[0]
        limit = self.budget["limit"] if self.composition else SHARED_LIMIT
        if used + units > limit:
            raise Refused("APP_CAPACITY_EXHAUSTED", used=used, total=limit)
        if self.composition:
            principal = operation.action["principal"]
            occupied = db.execute(
                """SELECT json_extract(receipt, '$.principal') AS principal,
                          SUM(units) AS used FROM allocation WHERE released_at IS NULL
                   GROUP BY principal"""
            ).fetchall()
            ceilings = self.budget["ceilings"]
            if any(
                item["used"] > ceilings.get(item["principal"], 0) for item in occupied
            ):
                raise Refused("CAPACITY_DRAINING")
            own = next(
                (item["used"] for item in occupied if item["principal"] == principal), 0
            )
            if own + units > ceilings.get(principal, 0):
                raise Refused("DELEGATED_CEILING_EXCEEDED")

    def allocate(
        self, operation, credential, evidence, *, grant=None, publish_reasoning=None
    ):
        try:
            with self.target.connect(write=True) as db:
                actor = self.actor(db, operation, credential)
                if prior := self.original(db, operation):
                    return {
                        "status": "HISTORICAL_RESULT",
                        "receipt": json.loads(prior["receipt"]),
                    }
                if (
                    self.composition
                    and operation.document["parameters"].get("authority_epoch")
                    != actor["epoch"]
                ):
                    raise Refused("STALE_AUTHORITY")
                stamp = now()
                resource, decision, requirements = self.admission(
                    db, operation, evidence, stamp
                )
                if requirements:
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
                self.capacity(db, operation, units)
                stamp = now()
                if not self.observation.verified(
                    evidence, proof_terms(operation, resource), stamp
                ):
                    raise Refused("OBSERVATION_INVALID_OR_STALE")
                if requirements:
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
                if self.composition:
                    body.update(
                        principal=operation.action["principal"],
                        budget_epoch=self.budget_epoch,
                        budget=self.budget["id"],
                    )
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
                        stamp
                        + (
                            self.composition["obligation"]["deadline_seconds"]
                            if self.composition
                            else 120
                        ),
                    ),
                )
                result = {
                    "status": "COMMITTED",
                    "receipt": receipt,
                    "decision": decision,
                }
        except Refused as error:
            return error.result
        if publish_reasoning is not None:
            try:
                publish_reasoning(deepcopy(result))
            except (OSError, RuntimeError, ValueError):
                result["reasoning_publication"] = "FAILED"
        return result

    def reconcile(self, operation, credential):
        try:
            with self.target.connect() as db:
                self.actor(db, operation, credential)
                prior = self.original(db, operation)
                if prior is None:
                    return {
                        "status": "OUTCOME_UNKNOWN"
                        if self.composition
                        else "NO_RECEIPT"
                    }
                return {
                    "status": "HISTORICAL_RESULT",
                    "receipt": json.loads(prior["receipt"]),
                }
        except Refused as error:
            return error.result
        except sqlite3.OperationalError:
            if self.composition is None:
                raise
            return {"status": "OUTCOME_UNKNOWN", "code": "ORIGINAL_QUERY_UNAVAILABLE"}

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
                changed = db.execute(
                    """UPDATE duty SET state=CASE WHEN deadline>? THEN 'SATISFIED' ELSE 'VIOLATED' END,
                       recovery=? WHERE operation_id=?""",
                    (stamp, identifier("completed-job", evidence), operation.id),
                )
                if changed.rowcount != 1:
                    raise Refused("RECOVERY_DUTY_MISSING")
                return {
                    "status": "RELEASED",
                    "receipt": receipt_id,
                    "units": row["units"],
                }
        except Refused as error:
            return error.result
