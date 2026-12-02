"""A registered provider for an isolated SQLite configuration value."""

import hmac
import json
import sqlite3
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.execution import approvals, duties
from kedgespec.execution.evidence import SystemClock, timestamp
from kedgespec.execution.extension import (
    BOUNDARY,
    Registry,
    descriptor,
)
from kedgespec.execution.invocation import Phase, outcome
from kedgespec.execution.operations import Operation
from kedgespec.execution.profiles import identity
from kedgespec.execution.target import TargetStore
from kedgespec.judgments import Verdict
from kedgespec.nir import Approval
from kedgespec.reasoning.execution import execution_record
from kedgespec.serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    digest,
)

ACTION = "configuration.set_value"
PROVIDER = "test-configuration"
UNIT = "local-configuration"
APPROVAL = {
    "approval_type": "change-owner-review",
    "authority": "change-owner",
    "binding": "exact_action",
}
CAPABILITIES = [
    "exact_local_authority",
    "native_snapshot_authorization",
    "durable_effect_and_duty",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS config_resource (
    id TEXT PRIMARY KEY, incarnation TEXT NOT NULL, version INTEGER NOT NULL,
    value TEXT NOT NULL, writable INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS installed_governance (
    slot INTEGER PRIMARY KEY CHECK(slot=1), generation INTEGER NOT NULL,
    document TEXT NOT NULL, plan TEXT NOT NULL, binding TEXT NOT NULL, epoch INTEGER NOT NULL,
    mandatory TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config_deployment (
    generation INTEGER PRIMARY KEY, plan TEXT NOT NULL, binding TEXT NOT NULL, mandatory TEXT NOT NULL
);
"""


def registration(
    evidence: str, *, artifact: Path | None = None
) -> tuple[dict, dict, dict]:
    action = descriptor(
        action=ACTION,
        version="1",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["value"],
            "properties": {
                "value": {"type": "string", "minLength": 1, "maxLength": 64}
            },
        },
        facts={"writable": "boolean"},
        capabilities=CAPABILITIES,
        outcome={
            "type": "object",
            "additionalProperties": False,
            "required": ["disposition"],
            "properties": {
                "disposition": {
                    "type": "string",
                    "enum": ["COMMITTED", "NO_EFFECT", "UNKNOWN"],
                }
            },
        },
    )
    manifest = {
        "version": "0.1",
        "provider": PROVIDER,
        "implementation": bytes_digest((artifact or Path(__file__)).read_bytes()),
        "implementation_version": "1",
        "descriptor": action["id"],
        "action": action["action"],
        "profiles": ["0.6"],
        "capabilities": CAPABILITIES,
        "audience": UNIT,
        "trust_boundary": BOUNDARY,
    }
    qualification = {
        "version": "0.1",
        "provider": digest(manifest),
        "descriptor": action["id"],
        "scopes": ["sandbox"],
        "resources": ["test-config", "protected-config"],
        "principals": ["developer"],
        "facts": {"writable": "target_transaction"},
        "requirements": [
            {
                "rule": "update-test-configuration",
                "id": "owner-approval",
                "kind": "approval",
                "payload": APPROVAL,
            }
        ],
        "contracts": {
            "bound_authority": "local_credential_epoch",
            "accounting": "none",
            "receipt": "same_transaction",
            "approval": "local_operation_single_use",
        },
        "evidence": [evidence],
    }
    return action, manifest, qualification


def install_registry(record, approved: set[str]) -> Registry:
    action, manifest, qualification = record
    registry = Registry(approved)
    registry.register_descriptor(action)
    registry.register_provider(Path(__file__), manifest, qualification)
    return registry


class ConfigurationProvider:
    """All mutations, consumptions, and durable receipts share SQLite's writer."""

    def __init__(self, path, registry, projections, *, clock=None):
        self.target, self.registry, self.projections = (
            TargetStore(path),
            registry,
            projections,
        )
        self.clock = clock or SystemClock()
        with self.target.transaction() as db:
            for statement in (SCHEMA + approvals.SCHEMA).split(";"):
                if statement.strip():
                    db.execute(statement)

    def seed(
        self,
        identifier,
        *,
        incarnation="test-incarnation",
        value="initial",
        writable=True,
    ):
        with self.target.transaction() as db:
            db.execute(
                "INSERT INTO config_resource VALUES (?, ?, 0, ?, ?)",
                (identifier, incarnation, value, int(writable)),
            )

    def enroll_approver(self, authority, scope, credential):
        with self.target.transaction() as db:
            approvals.enroll(db, authority, scope, credential)

    def _compile(self, document):
        return self.registry.compile(PROVIDER, UNIT, document, self.projections)

    @staticmethod
    def _plan(db, compiled):
        prior = db.execute(
            "SELECT generation,plan FROM installed_governance"
        ).fetchone()
        body = {
            "contract": compiled.contract["id"],
            "provider_binding": compiled.installed.id,
            "predecessor": prior["plan"] if prior else None,
            "generation": prior["generation"] + 1 if prior else 1,
            "approval_impact": [
                {
                    "request": row["id"],
                    "state": row["state"],
                    "review": "POTENTIAL_REVALIDATION"
                    if row["mandatory"] != compiled.enforcement
                    else "SAME_MANDATORY_IDENTITY",
                }
                for row in db.execute(
                    """SELECT a.id,a.state,json_extract(o.data,'$.scope.mandatory_digest') AS mandatory
                       FROM operation_approval a JOIN operation o ON a.operation=o.digest
                       WHERE a.state IN ('REQUESTED','GRANTED') ORDER BY a.id"""
                )
            ],
        }
        return {"id": identity("configuration-activation", body), **body}

    def plan(self, document):
        compiled = self._compile(document)
        with self.target.transaction() as db:
            return self._plan(db, compiled)

    def activate(self, document, reviewed_plan: str):
        compiled = self._compile(document)
        with self.target.transaction() as db:
            plan = self._plan(db, compiled)
            if plan["id"] != reviewed_plan:
                raise ValidationError(
                    "activation requires the exact current reviewed plan"
                )
            prior = db.execute(
                "SELECT epoch,mandatory FROM installed_governance"
            ).fetchone()
            epoch = (
                prior["epoch"] + (prior["mandatory"] != compiled.enforcement)
                if prior
                else 1
            )
            db.execute(
                "INSERT OR REPLACE INTO installed_governance VALUES (1,?,?,?,?,?,?)",
                (
                    plan["generation"],
                    canonical_json(document),
                    reviewed_plan,
                    compiled.installed.id,
                    epoch,
                    compiled.enforcement,
                ),
            )
            db.execute(
                "INSERT INTO config_deployment VALUES (?,?,?,?)",
                (
                    plan["generation"],
                    reviewed_plan,
                    compiled.installed.id,
                    compiled.enforcement,
                ),
            )
            return plan

    def _active(self, db):
        state = db.execute("SELECT * FROM installed_governance").fetchone()
        if state is None:
            raise ValidationError("no active governance")
        compiled = self._compile(json.loads(state["document"]))
        if (
            state["binding"] != compiled.installed.id
            or state["mandatory"] != compiled.enforcement
        ):
            raise ValidationError("active provider binding changed")
        return compiled, state["epoch"]

    def construct(self, **fields):
        with self.target.transaction() as db:
            return self._active(db)[0].operation(**fields)

    def adoption(self):
        with self.target.transaction() as db:
            row = db.execute("SELECT * FROM installed_governance").fetchone()
            if row is None:
                return {"status": "UNKNOWN", "reason": "NO_ACTIVE_ACTIVATION"}
            try:
                compiled, epoch = self._active(db)
            except (OSError, ValidationError):
                return {"status": "UNKNOWN", "reason": "ACTIVE_BINDING_UNVERIFIED"}
            return {
                "status": "OBSERVED_LOCAL",
                "provider": PROVIDER,
                "generation": row["generation"],
                "approval_plan": row["plan"],
                "policy_epoch": epoch,
                "observed": compiled.compatibility(),
                "governance": compiled.contract["governance"],
            }

    @staticmethod
    def _actor(db, operation, credential):
        actor = TargetStore.authenticated(db, operation.document["actor"], credential)
        if actor is None:
            raise ValidationError("operation actor is unauthenticated")
        return actor

    @staticmethod
    def _requirements(compiled, operation, writable):
        spec, action = compiled.compilation.spec, operation.action
        return [
            (rule.id, req.id, req.payload)
            for rule in (*spec.mandates, *spec.hard_policies)
            if rule.selector.matches(action)
            and rule.when.evaluate(lambda _: writable, action) is True
            for req in rule.requirements
        ]

    @staticmethod
    def _journal(db, compiled, operation, event, now, **kwargs):
        contract = {
            **compiled.contract,
            "provider": compiled.provider,
            "governance": {
                **compiled.contract["governance"],
                "enforcement_digest": compiled.enforcement,
            },
        }
        contract["governance"].pop("mandatory_digest")
        row = execution_record(contract, operation, event, now, **kwargs)
        db.execute(
            "INSERT OR IGNORE INTO journal(id, operation_id, record) VALUES (?,?,?)",
            (row["id"], operation.id, canonical_json(row)),
        )
        return row["id"]

    def _prepare(self, db, compiled, epoch, operation, actor, now):
        compiled.validate_operation(operation)
        row = db.execute(
            "SELECT * FROM operation WHERE id=?", (operation.id,)
        ).fetchone()
        if row:
            if row["digest"] != operation.digest:
                raise ValidationError(
                    "operation identifier is already bound to different content"
                )
            return row
        if (
            not actor["enabled"]
            or operation.document["mandatory"] != compiled.enforcement
        ):
            raise ValidationError(
                "operation requires current authority and mandatory governance"
            )
        scope = {
            **compiled.contract["governance"],
            "authority_epoch": actor["epoch"],
            "policy_epoch": epoch,
        }
        binding = identity(
            "configuration-binding", {"operation": operation.digest, "scope": scope}
        )
        item = self._journal(
            db,
            compiled,
            operation,
            "OPERATION_BOUND",
            now,
            explanation={"binding": binding},
        )
        db.execute(
            "INSERT INTO operation(id,digest,binding,data) VALUES (?,?,?,?)",
            (
                operation.id,
                operation.digest,
                binding,
                canonical_json(
                    {"scope": scope, "operation": operation.document, "record": item}
                ),
            ),
        )
        return db.execute(
            "SELECT * FROM operation WHERE id=?", (operation.id,)
        ).fetchone()

    def _result(
        self,
        compiled,
        operation,
        phase,
        row,
        *,
        code=None,
        receipt=None,
        requests=(),
        records=(),
        obligations=(),
        next_action="COMPLETE",
    ):
        data = json.loads(row["data"])
        result = outcome(
            phase,
            operation,
            provider=PROVIDER,
            governance=receipt["governance"] if receipt else data["scope"],
            state={
                "authority": {
                    key: data["scope"][key]
                    for key in ("authority_epoch", "policy_epoch")
                },
                "liability": [],
            },
            reference=receipt["id"]
            if receipt
            else records[-1]
            if records
            else data["record"],
            obligations=list(obligations),
            next_action=next_action,
        )
        return {
            **result,
            "code": code,
            "receipt": receipt,
            "requests": list(requests),
            "records": list(records),
        }

    def decide(
        self,
        identifier,
        operation,
        credential,
        *,
        decision="GRANTED",
        lifetime=approvals.MAX_AGE,
    ):
        with self.target.transaction() as db:
            compiled, epoch = self._active(db)
            compiled.validate_operation(operation)
            row = db.execute(
                "SELECT data FROM operation WHERE id=? AND digest=?",
                (operation.id, operation.digest),
            ).fetchone()
            if row is None:
                raise ValidationError("operation has no original approval request")
            scope = json.loads(row["data"])["scope"]
            actor = operation.document["actor"]
            current = db.execute(
                "SELECT epoch,enabled FROM authority WHERE principal=? AND workload=?",
                (actor["principal"], actor["workload"]),
            ).fetchone()
            if decision == "GRANTED" and (
                current is None
                or not current["enabled"]
                or current["epoch"] != scope["authority_epoch"]
                or scope["policy_epoch"] != epoch
                or compiled.enforcement != scope["mandatory_digest"]
            ):
                raise ValidationError("approval requires current bound authority")
            return approvals.decide(
                db,
                identifier,
                operation,
                credential,
                self.clock.now(),
                decision=decision,
                authority_context={
                    key: scope[key] for key in ("authority_epoch", "policy_epoch")
                },
                lifetime=lifetime,
            )

    def request_approvals(self, operation, credential):
        """Stage operator review for a mapped candidate before any effect dispatch."""
        operation = Operation(json.loads(canonical_json(operation.document)))
        with self.target.transaction() as db:
            compiled, epoch = self._active(db)
            actor = self._actor(db, operation, credential)
            now = self.clock.now()
            self._prepare(db, compiled, epoch, operation, actor, now)
            resource = db.execute(
                "SELECT writable FROM config_resource WHERE id=?",
                (operation.action["resource"],),
            ).fetchone()
            if resource is None:
                raise ValidationError(
                    "approval requires an existing configuration resource"
                )
            return [
                approvals.request(db, operation, rule, req, payload.authority, now)
                for rule, req, payload in self._requirements(
                    compiled, operation, bool(resource["writable"])
                )
                if isinstance(payload, Approval)
            ]

    def invoke(self, operation, credential, *, grants=()):
        # Copy and revalidate at the provider boundary, including nested fields.
        operation = Operation(json.loads(canonical_json(operation.document)))
        try:
            with self.target.transaction() as db:
                result = self._invoke(db, operation, credential, frozenset(grants))
        except sqlite3.Error:
            return outcome(
                Phase.OUTCOME_UNKNOWN,
                operation,
                provider=PROVIDER,
                governance={"mandatory_digest": operation.document["mandatory"]},
                next_action="QUERY_ORIGINAL_OPERATION",
            )
        if result["phase"] == Phase.EFFECT_COMMITTED:
            try:
                self.acknowledge()
            except OSError:
                return {
                    **result,
                    "phase": Phase.OUTCOME_UNKNOWN.value,
                    "receipt": None,
                    "code": "COMMIT_ACK_UNKNOWN",
                    "obligations": None,
                    "next_action": "QUERY_ORIGINAL_OPERATION",
                }
        return result

    def acknowledge(self):
        """Fault injection boundary after the authoritative commit."""

    def _invoke(self, db, operation, credential, presented):
        compiled, epoch = self._active(db)
        now = self.clock.now()
        actor = self._actor(db, operation, credential)
        row = self._prepare(db, compiled, epoch, operation, actor, now)
        if row["receipt"]:
            return self._historical(
                db, compiled, operation, row, Phase.HISTORICAL_RESULT
            )
        data = json.loads(row["data"])
        scope = data["scope"]
        records = [data["record"]]

        def reject(code, phase=Phase.MANDATORY_REFUSAL, requests=()):
            records.append(
                self._journal(
                    db,
                    compiled,
                    operation,
                    "ADMISSION_REJECTED",
                    now,
                    dependencies=(records[-1],),
                    explanation={"code": code},
                )
            )
            return self._result(
                compiled,
                operation,
                phase,
                row,
                code=code,
                requests=requests,
                records=records,
                next_action="REVIEW_CURRENT_REQUIREMENTS",
            )

        if (
            not actor["enabled"]
            or actor["epoch"] != scope["authority_epoch"]
            or epoch != scope["policy_epoch"]
            or scope["mandatory_digest"] != compiled.enforcement
        ):
            return reject("STALE_AUTHORITY")
        bound = operation.document["resource"]
        target = db.execute(
            "SELECT * FROM config_resource WHERE id=?", (bound["id"],)
        ).fetchone()
        if target is None or (target["incarnation"], target["version"]) != (
            bound["incarnation"],
            bound["state_version"],
        ):
            return reject("TARGET_VERSION_CHANGED")
        writable = bool(target["writable"])
        observation = Observation(
            "target-writable",
            "writable",
            writable,
            now,
            resource=bound["id"],
            source=PROVIDER,
        )
        judgment = compiled.authorize(
            Proposal(
                operation.action,
                Snapshot("protected-configuration", now, (observation,)),
            )
        )
        records.append(
            self._journal(
                db,
                compiled,
                operation,
                "MANDATORY_AUTHORIZATION_EVALUATED",
                now,
                rules=judgment.rule_references,
                dependencies=(records[-1],),
                plane="control",
                assurance="NATIVE_PROVIDER",
                explanation={"judgment": judgment.to_dict()},
            )
        )
        if judgment.verdict != Verdict.CEDAR_AUTHORIZED:
            return reject("CURRENT_MANDATORY_DENIED")

        required = self._requirements(compiled, operation, writable)
        requests = [
            approvals.request(db, operation, rule, req, payload.authority, now)
            for rule, req, payload in required
            if isinstance(payload, Approval)
        ]
        if len(requests) != len(required):
            return reject("UNSUPPORTED_EXECUTION_REQUIREMENT")
        if not presented and requests:
            return reject(
                "APPROVAL_OUTSTANDING", Phase.REQUIREMENT_OUTSTANDING, requests
            )
        accepted = []
        try:
            for identifier in requests:
                grant = db.execute(
                    "SELECT envelope FROM operation_approval WHERE id=?", (identifier,)
                ).fetchone()
                expected = (
                    json.loads(grant["envelope"])["id"] if grant["envelope"] else None
                )
                accepted.append(
                    approvals.verify(
                        db,
                        identifier,
                        expected if expected in presented else "",
                        operation,
                        now,
                    )
                )
            if {grant["id"] for grant in accepted} != presented:
                raise approvals.ApprovalError("APPROVAL_BINDING_MISMATCH")
        except approvals.ApprovalError as exc:
            return reject(exc.code, Phase.REQUIREMENT_OUTSTANDING, requests)
        for grant in accepted:
            approvals.consume(db, grant, now)

        admitted = self._journal(
            db,
            compiled,
            operation,
            "ADMISSION_PERMITTED",
            now,
            rules=judgment.rule_references,
            dependencies=(records[-1],),
            evidence=tuple(grant["id"] for grant in accepted),
            explanation={"approval_requests": requests},
        )
        records.append(admitted)
        updated = db.execute(
            """UPDATE config_resource SET value=?,version=version+1
               WHERE id=? AND incarnation=? AND version=? AND writable=1""",
            (
                operation.document["parameters"]["value"],
                bound["id"],
                bound["incarnation"],
                bound["state_version"],
            ),
        )
        if updated.rowcount != 1:
            raise sqlite3.IntegrityError("configuration compare-and-swap failed")
        body = {
            "operation": operation.digest,
            "admission": admitted,
            "provider": PROVIDER,
            "governance": compiled.contract["governance"],
            "resource": bound,
            "new_version": bound["state_version"] + 1,
            "committed_at": timestamp(now),
        }
        receipt = {"id": identity("configuration-receipt", body), **body}
        db.execute(
            "UPDATE operation SET receipt=? WHERE id=?",
            (canonical_json(receipt), operation.id),
        )
        duties.create(db, compiled.compilation.spec, operation, receipt, now)
        records.append(
            self._journal(
                db,
                compiled,
                operation,
                "EFFECT_COMMITTED",
                now,
                plane="target",
                assurance="LOCAL_EFFECT_RECEIPT",
                dependencies=(admitted,),
                explanation={"receipt": receipt["id"]},
            )
        )
        self.before_commit()
        return self._result(
            compiled,
            operation,
            Phase.EFFECT_COMMITTED,
            row,
            receipt=receipt,
            records=records,
            obligations=self._duties(db, operation),
            next_action="INSPECT_DUTIES",
        )

    def before_commit(self):
        """Fault injection boundary inside the same provider transaction."""

    @staticmethod
    def _duties(db, operation):
        return [
            dict(row)
            for row in db.execute(
                "SELECT id,deadline,state FROM duty WHERE operation_id=? ORDER BY id",
                (operation.id,),
            )
        ]

    def _historical(self, db, compiled, operation, row, phase):
        return self._result(
            compiled,
            operation,
            phase,
            row,
            receipt=json.loads(row["receipt"]),
            obligations=self._duties(db, operation),
            next_action="INSPECT_DUTIES",
        )

    def reconcile(self, operation, credential):
        with self.target.transaction() as db:
            compiled, _ = self._active(db)
            compiled.validate_operation(operation)
            self._actor(db, operation, credential)
            row = db.execute(
                "SELECT * FROM operation WHERE id=? AND digest=?",
                (operation.id, operation.digest),
            ).fetchone()
            if row and row["receipt"]:
                return self._historical(
                    db, compiled, operation, row, Phase.HISTORICAL_RESULT
                )
            # This query does not fence a future dispatch or supply reissue authority.
            return {
                "phase": Phase.OUTCOME_UNKNOWN.value,
                "operation": operation.digest,
                "next_action": "REVIEW_ORIGINAL_OPERATION",
            }

    def _operator(self, db, authority, scope, credential):
        row = db.execute(
            "SELECT * FROM operation_approver WHERE id=? AND scope=?",
            (authority, scope),
        ).fetchone()
        if row is None or not hmac.compare_digest(
            row["credential"], sha256(credential).hexdigest()
        ):
            raise ValidationError("the scoped approval operator is not enrolled")
        return row

    def inspect_approvals(self, authority, scope, credential):
        with self.target.transaction() as db:
            operator = self._operator(db, authority, scope, credential)
            now = self.clock.now()
            compiled, epoch = self._active(db)
            rows = []
            for row in db.execute(
                """SELECT a.id,a.operation,a.rule,a.requirement,a.state,a.expires,a.epoch,o.id AS operation_id,
                          o.data,o.receipt FROM operation_approval a JOIN operation o ON a.operation=o.digest
                   WHERE a.authority=? AND a.scope=? ORDER BY a.id""",
                (authority, scope),
            ):
                stored = json.loads(row["data"])["scope"]
                active = row["state"] == "GRANTED"
                expired = active and now >= datetime.fromisoformat(row["expires"])
                state = (
                    "REVOKED"
                    if active and row["epoch"] != operator["epoch"]
                    else "EXPIRED"
                    if expired
                    else row["state"]
                )
                rows.append(
                    {
                        "request": row["id"],
                        "operation": row["operation"],
                        "operation_id": row["operation_id"],
                        "rule": row["rule"],
                        "requirement": row["requirement"],
                        "state": state,
                        "expires": row["expires"],
                        "receipt": json.loads(row["receipt"])["id"]
                        if row["receipt"]
                        else None,
                        "revalidation": (
                            "HISTORICAL_EFFECT"
                            if row["receipt"]
                            else "POTENTIAL_REVALIDATION"
                            if stored["policy_epoch"] != epoch
                            or stored["mandatory_digest"] != compiled.enforcement
                            else "SAME_MANDATORY_IDENTITY"
                        ),
                    }
                )
            return {
                "status": "OBSERVED_LOCAL",
                "provider": PROVIDER,
                "scope": scope,
                "approvals": rows,
            }

    def review_approval(self, identifier, authority, scope, credential):
        with self.target.transaction() as db:
            self._operator(db, authority, scope, credential)
            row = db.execute(
                """SELECT a.rule,a.requirement,a.state,o.data FROM operation_approval a
                   JOIN operation o ON o.digest=a.operation
                   WHERE a.id=? AND a.authority=? AND a.scope=?""",
                (identifier, authority, scope),
            ).fetchone()
            if row is None:
                return {"status": "UNKNOWN", "reason": "NO_SCOPED_APPROVAL"}
            data = json.loads(row["data"])
            return {
                "status": "FOUND",
                "request": identifier,
                "rule": row["rule"],
                "requirement": row["requirement"],
                "state": row["state"],
                "operation": data["operation"],
                "authority_context": data["scope"],
            }

    def load_original(self, identifier, principal, workload, scope, credential):
        with self.target.transaction() as db:
            row = db.execute(
                "SELECT data FROM operation WHERE id=?", (identifier,)
            ).fetchone()
            if not row:
                return None
            operation = Operation(json.loads(row["data"])["operation"])
            if (
                operation.document["actor"]
                != {"principal": principal, "workload": workload}
                or operation.action["scope"] != scope
            ):
                return None
            self._actor(db, operation, credential)
            return operation

    def journal(self):
        with self.target.transaction() as db:
            return [
                json.loads(row["record"])
                for row in db.execute("SELECT record FROM journal ORDER BY sequence")
            ]
