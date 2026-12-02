"""Protected restart admission serialized with governance activation and target state."""

import hashlib
import json
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ..adapters.cedar import CedarAdapter
from ..case import Case, Observation, Proposal, Snapshot
from ..compiler.analysis import MandatoryRule
from ..compiler.pipeline import Compilation, read_compilation_from_bytes
from ..evaluation import evaluate
from ..judgments import JudgmentType, Verdict
from ..lifecycle.providers import verify_execution
from ..lifecycle.state import StateStore
from ..lifecycle.workspace import VERSION as LIFECYCLE_VERSION
from ..lifecycle.workspace import Workspace
from ..nir import (
    AGGREGATE_VERSION,
    Approval,
    FreshEvidence,
    Reservation,
    TargetPrecondition,
)
from ..reasoning.execution import dependency, execution_record
from ..serialization import ValidationError, canonical_json, digest, validate_structure
from . import aggregate, approvals, duties
from .contracts import ATOMIC_APPROVAL, FACT, VERSION, identity
from .evidence import (
    Clock,
    EvidenceError,
    EvidenceVerifier,
    SystemClock,
    VerifiedEvidence,
    check_freshness,
    freshness_expiry,
    timestamp,
)
from .operations import Operation, load_operation
from .profiles import RESTART_PROFILE
from .target import TargetStore


class EffectProvider(Protocol):
    def prepare(
        self,
        operation: Operation,
        credential: bytes,
        *,
        proposal_dependencies: tuple[str, ...] = (),
    ) -> dict: ...
    def execute(
        self,
        operation: Operation,
        binding: str,
        credential: bytes,
        evidence: tuple[dict, ...],
    ) -> dict: ...
    def reconcile(
        self, operation: Operation, binding: str, credential: bytes
    ) -> dict: ...


class AdmissionError(ValidationError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ActivePolicy:
    compiled: Compilation
    contract: dict
    epoch: int

    @property
    def atomic_approval(self) -> bool:
        return (
            self.compiled.manifest["execution"]["configuration"].get(
                "requirement_composition"
            )
            == ATOMIC_APPROVAL
        )


def _result(status: str, records: list[dict], **fields) -> dict:
    return {"version": VERSION, "status": status, "records": records, **fields}


def _append(db: sqlite3.Connection, operation: Operation, *records: dict) -> None:
    for item in records:
        db.execute(
            "INSERT OR IGNORE INTO journal (id, operation_id, record) VALUES (?, ?, ?)",
            (item["id"], operation.id, canonical_json(item)),
        )


def _health(row: sqlite3.Row) -> bool:
    return bool(row["unhealthy"])


def _eligible_for_preparation(
    active: ActivePolicy, operation: Operation, target: sqlite3.Row, now: datetime
) -> bool:
    snapshot = Snapshot(
        "reservation-preflight",
        now,
        (
            Observation(
                "current-target",
                FACT,
                _health(target),
                now,
                resource=operation.action["resource"],
                source="local_sqlite_target",
            ),
        ),
    )
    authorization = next(
        row
        for row in evaluate(
            active.compiled.spec,
            Case(Proposal(operation.action, snapshot), version="0.2"),
        )
        if row.type is JudgmentType.AUTHORIZATION
    )
    return authorization.verdict is Verdict.AUTHORIZED


class LocalRestart:
    """One actual SQLite mutation; administrative enrollment stays outside agent input."""

    def __init__(
        self,
        workspace: Workspace,
        evidence: EvidenceVerifier,
        *,
        clock: Clock | None = None,
        cache_active_policy: bool = True,
    ):
        self.workspace = workspace
        self.evidence = evidence
        self.clock = clock or SystemClock()
        self.target = TargetStore(workspace.path("state_dir") / "restart.sqlite")
        self.state = StateStore(workspace)
        self.monitor = duties.Monitor(self.target, self.clock)
        self._cache_active_policy = cache_active_policy
        self._cache_lock = threading.Lock()
        self._cached_entry: (
            tuple[str, bytes, Path, tuple[tuple[str, bytes], ...], int, ActivePolicy]
            | None
        ) = None
        self._high_water_generation: int = -1
        self._high_water_policy_epoch: int = -1

    @staticmethod
    def _read_release_snapshot(directory: Path) -> dict[str, bytes]:
        entries = sorted(p for p in directory.rglob("*") if p.is_file())
        return {p.relative_to(directory).as_posix(): p.read_bytes() for p in entries}

    @staticmethod
    def _hashes_from_snapshot(
        snapshot: dict[str, bytes],
    ) -> tuple[tuple[str, bytes], ...]:
        return tuple(
            (name, hashlib.sha256(data).digest())
            for name, data in sorted(snapshot.items())
        )

    @staticmethod
    def _release_hashes(directory: Path) -> tuple[tuple[str, bytes], ...] | None:
        try:
            entries = sorted(p for p in directory.rglob("*") if p.is_file())
            return tuple(
                (
                    p.relative_to(directory).as_posix(),
                    hashlib.sha256(p.read_bytes()).digest(),
                )
                for p in entries
            )
        except OSError:
            return None

    def _active(self) -> ActivePolicy:
        """Load or content-validate active policy using read-once byte snapshots.

        Must be called while holding self.state.locked() for cooperating-writer
        serialization. Computes cache digests strictly from the exact bytes
        reconstructed into ActivePolicy (eliminating cache-miss double-read
        TOCTOU) and rejects generation or policy-epoch rollbacks.
        """
        raw_state = self.state.read_raw()
        try:
            raw_pointer = self.workspace.pointer.read_bytes()
        except OSError:
            raw_pointer = None

        if (
            self._cache_active_policy
            and raw_state is not None
            and raw_pointer is not None
        ):
            with self._cache_lock:
                entry = self._cached_entry
            if entry is not None and entry[0] == raw_state and entry[1] == raw_pointer:
                current_hashes = self._release_hashes(entry[2])
                if current_hashes == entry[3]:
                    return entry[5]

        # Cache miss or detected drift: parse strictly from the exact read-once bytes
        if raw_state is None or raw_pointer is None:
            with self._cache_lock:
                self._cached_entry = None
            raise AdmissionError(
                "GOVERNANCE_UNRESOLVED", "no fully verified effect generation is active"
            )
        try:
            state = json.loads(raw_state)
            validate_structure(
                "governance-state", state, state.get("version", LIFECYCLE_VERSION)
            )
            if state["workspace"] != self.workspace.id:
                raise ValidationError(
                    "the state backend belongs to a different workspace"
                )
            pointer = json.loads(raw_pointer)
            validate_structure("active-generation", pointer, LIFECYCLE_VERSION)
            if pointer["workspace"] != self.workspace.id:
                raise ValidationError(
                    "active generation belongs to a different workspace"
                )
        except (ValueError, UnicodeError, ValidationError) as exc:
            with self._cache_lock:
                self._cached_entry = None
            raise AdmissionError("GOVERNANCE_UNRESOLVED", str(exc)) from exc

        deployed = state["deployed"]
        if (
            state["pending"] is not None
            or deployed is None
            or pointer != deployed["pointer"]
        ):
            with self._cache_lock:
                self._cached_entry = None
            raise AdmissionError(
                "GOVERNANCE_UNRESOLVED", "no fully verified effect generation is active"
            )

        generation = int(state["generation"])
        policy_epoch = int(state["policy_epoch"])
        with self._cache_lock:
            if (
                generation < self._high_water_generation
                or policy_epoch < self._high_water_policy_epoch
            ):
                self._cached_entry = None
                raise AdmissionError(
                    "GOVERNANCE_GENERATION_ROLLBACK",
                    "active governance generation or policy epoch regressed",
                )

        release_dir = self.workspace.release_dir(pointer["release"])
        try:
            raw_files = self._read_release_snapshot(release_dir)
            compiled = read_compilation_from_bytes(raw_files)
            if digest(compiled.manifest) != pointer["compilation"]:
                raise ValidationError(
                    "active compilation differs from the pointer identity"
                )
            if compiled.manifest != deployed["manifest"]:
                raise ValidationError(
                    "active artifact manifest differs from verified deployment"
                )
            contract = verify_execution(compiled)
        except (OSError, ValidationError) as exc:
            with self._cache_lock:
                self._cached_entry = None
            raise AdmissionError("GOVERNANCE_UNRESOLVED", str(exc)) from exc

        active = ActivePolicy(compiled, contract, policy_epoch)
        hashes = self._hashes_from_snapshot(raw_files)
        with self._cache_lock:
            self._high_water_generation = max(self._high_water_generation, generation)
            self._high_water_policy_epoch = max(
                self._high_water_policy_epoch, policy_epoch
            )
            if self._cache_active_policy:
                self._cached_entry = (
                    raw_state,
                    raw_pointer,
                    release_dir,
                    hashes,
                    generation,
                    active,
                )
        return active

    def current_contract(self) -> dict:
        with self.state.locked():
            return self._active().contract

    def _lookup(
        self, db: sqlite3.Connection, operation: Operation, binding: str
    ) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM operation WHERE id=?", (operation.id,)
        ).fetchone()
        if row is None:
            raise AdmissionError(
                "OPERATION_UNBOUND", "no exact operation binding has been prepared"
            )
        if row["digest"] != operation.digest or row["binding"] != binding:
            raise AdmissionError(
                "OPERATION_SUBSTITUTION",
                "the supplied identity is bound to a different operation",
            )
        return row

    def _authority(
        self, db: sqlite3.Connection, operation: Operation, credential: bytes
    ) -> sqlite3.Row:
        actor = self.target.authenticated(db, operation.document["actor"], credential)
        if actor is None:
            raise AdmissionError(
                "ACTOR_UNAUTHENTICATED",
                "principal/workload credential could not be verified",
            )
        return actor

    @staticmethod
    def _invocation_phase(db: sqlite3.Connection, operation: Operation) -> str | None:
        row = db.execute(
            "SELECT phase FROM invocation_progress WHERE operation_id=?",
            (operation.id,),
        ).fetchone()
        return row["phase"] if row else None

    def inspect_invocation(self, operation: Operation, credential: bytes) -> dict:
        """Inspect references and liabilities for the exact enrolled operation."""
        operation = load_operation(operation.document)
        with self.target.transaction() as db:
            self._authority(db, operation, credential)
            row = db.execute(
                "SELECT * FROM operation WHERE id=?", (operation.id,)
            ).fetchone()
            if row is None:
                return {"phase": "UNBOUND", "liability": []}
            if row["digest"] != operation.digest:
                raise AdmissionError(
                    "OPERATION_SUBSTITUTION", "operation identity has different content"
                )
            metadata = json.loads(row["data"])
            receipt = json.loads(row["receipt"]) if row["receipt"] else None
            phase = self._invocation_phase(db, operation)
            return {
                "phase": "COMMITTED"
                if receipt
                else "OUTCOME_UNKNOWN"
                if row["uncertain"]
                else phase or "PREPARED",
                "binding": row["binding"],
                "receipt": receipt["id"] if receipt else None,
                "governance": receipt["governance"]
                if receipt
                else metadata["contract_record"]["governance"],
                "authority": {
                    key: metadata[key] for key in ("authority_epoch", "policy_epoch")
                },
                "liability": [
                    {key: hold[key] for key in ("id", "budget", "quantity", "state")}
                    for hold in aggregate.holdings(db, operation)
                    if hold["state"] not in {"RELEASED", "RECONCILED"}
                ],
            }

    def mark_dispatch(
        self, operation: Operation, binding: str, credential: bytes
    ) -> str:
        """Record possible dispatch before the trusted adapter calls the target."""
        operation = load_operation(operation.document)
        with self.target.transaction() as db:
            self._authority(db, operation, credential)
            row = self._lookup(db, operation, binding)
            if row["receipt"]:
                return "COMMITTED"
            phase = self._invocation_phase(db, operation)
            if phase or row["uncertain"]:
                return phase or "RECONCILIATION_REQUIRED"
            db.execute(
                "INSERT INTO invocation_progress VALUES (?, 'DISPATCH_PENDING')",
                (operation.id,),
            )
            return "DISPATCH_CLAIMED"

    def reserve(
        self,
        operation: Operation,
        binding: str,
        credential: bytes,
        *,
        grants: Mapping[str, str] | None = None,
    ) -> dict:
        """Coordinate capacity for an operation already bound to active authority."""
        operation = load_operation(operation.document)
        with self.state.locked(), self.target.transaction() as db:
            active = self._active()
            actor = self._authority(db, operation, credential)
            bound = self._lookup(db, operation, binding)
            original = json.loads(bound["data"])
            now = self.clock.now()
            try:
                if self._invocation_phase(db, operation) == "PROVEN_NON_COMMIT":
                    raise aggregate.CapacityError(
                        "OPERATION_FENCED", "the original dispatch was fenced"
                    )
                if active.compiled.spec.version != AGGREGATE_VERSION:
                    raise aggregate.CapacityError(
                        "UNSUPPORTED_AGGREGATE_PROFILE",
                        "active policy has no aggregate profile",
                    )
                if (
                    not actor["enabled"]
                    or actor["epoch"] != original["authority_epoch"]
                ):
                    raise aggregate.CapacityError(
                        "AUTHORITY_REVOKED",
                        "the reserving actor's authority has changed",
                    )
                if (
                    active.epoch != original["policy_epoch"]
                    or active.contract["governance"]["enforcement_digest"]
                    != original["enforcement_digest"]
                ):
                    raise aggregate.CapacityError(
                        "STALE_EXECUTION_CONTRACT",
                        "the reservation requires current governance",
                    )
                resource = operation.document["resource"]
                target = db.execute(
                    "SELECT * FROM resource WHERE id=?", (resource["id"],)
                ).fetchone()
                if target is None or (target["incarnation"], target["version"]) != (
                    resource["incarnation"],
                    resource["state_version"],
                ):
                    raise aggregate.CapacityError(
                        "TARGET_VERSION_CHANGED", "the requested target state is stale"
                    )
                if not _eligible_for_preparation(active, operation, target, now):
                    raise aggregate.CapacityError(
                        "RESERVATION_INELIGIBLE",
                        "the current mandate and hard constraints do not admit a hold",
                    )
                self._verified_approvals(
                    db, active, operation, target, original, grants, now
                )
                amounts = aggregate.requests(
                    active.compiled.spec, operation, _health(target)
                )
                return aggregate.reserve(
                    db,
                    active.compiled.spec,
                    operation,
                    bound,
                    policy_epoch=active.epoch,
                    authority_epoch=actor["epoch"],
                    amounts=amounts,
                    now=now,
                )
            except (aggregate.CapacityError, approvals.ApprovalError) as exc:
                event = aggregate.judgment(
                    db,
                    "RESERVATION_REFUSED",
                    now,
                    operation=operation.digest,
                    code=exc.code,
                    message=str(exc),
                    governance=active.compiled.manifest["governance"],
                )
                return {"status": "REFUSED", "code": exc.code, "judgment": event}

    @staticmethod
    def _approval_terms(
        active: ActivePolicy, operation: Operation, target: sqlite3.Row
    ):
        if not active.atomic_approval:
            return []
        return [
            (rule.id, requirement.id, requirement.payload.authority)
            for rule in active.compiled.spec.mandates
            if rule.selector.matches(operation.action)
            and rule.when.evaluate(lambda _: _health(target), operation.action) is True
            for requirement in rule.requirements
            if isinstance(requirement.payload, Approval)
        ]

    @staticmethod
    def _approval_context(original: dict) -> dict:
        return {
            key: original[key]
            for key in ("authority_epoch", "policy_epoch", "enforcement_digest")
        }

    def _verified_approvals(self, db, active, operation, target, original, grants, now):
        references = grants if grants is not None else {}
        expected = {
            approvals.request_id(operation, *terms): terms
            for terms in self._approval_terms(active, operation, target)
        }
        if references.keys() - expected.keys():
            raise approvals.ApprovalError("APPROVAL_BINDING_MISMATCH")
        return [
            (
                terms,
                approvals.verify(
                    db,
                    request,
                    references.get(request),
                    operation,
                    now,
                    authority_context=self._approval_context(original),
                ),
            )
            for request, terms in expected.items()
        ]

    def enroll_approver(self, authority: str, scope: str, credential: bytes) -> None:
        """Enroll or rotate an operator credential at the trusted target boundary."""
        with self.target.transaction() as db:
            approvals.enroll(db, authority, scope, credential)

    def _approval_target(self, db, active, operation, row, original):
        if not active.atomic_approval:
            raise approvals.ApprovalError("APPROVAL_PROFILE_UNAVAILABLE")
        if (
            row["receipt"] is not None
            or row["uncertain"]
            or self._invocation_phase(db, operation)
        ):
            raise approvals.ApprovalError("APPROVAL_OPERATION_NOT_PREPARED")
        actor = operation.document["actor"]
        authority = db.execute(
            "SELECT epoch,enabled FROM authority WHERE principal=? AND workload=?",
            (actor["principal"], actor["workload"]),
        ).fetchone()
        if (
            authority is None
            or not authority["enabled"]
            or authority["epoch"] != original["authority_epoch"]
        ):
            raise approvals.ApprovalError("AUTHORITY_REVOKED")
        if (
            active.epoch != original["policy_epoch"]
            or active.contract["governance"]["enforcement_digest"]
            != original["enforcement_digest"]
        ):
            raise approvals.ApprovalError("STALE_EXECUTION_CONTRACT")
        resource = operation.document["resource"]
        target = db.execute(
            "SELECT * FROM resource WHERE id=?", (resource["id"],)
        ).fetchone()
        if target is None or (target["incarnation"], target["version"]) != (
            resource["incarnation"],
            resource["state_version"],
        ):
            raise approvals.ApprovalError("TARGET_VERSION_CHANGED")
        return target

    def request_operation_approvals(
        self,
        operation: Operation,
        binding: str,
        credential: bytes,
    ) -> tuple[str, ...]:
        """Request the applicable approvals for an authenticated prepared operation."""
        operation = load_operation(operation.document)
        with self.state.locked(), self.target.transaction() as db:
            self._authority(db, operation, credential)
            row = self._lookup(db, operation, binding)
            original = json.loads(row["data"])
            active = self._active()
            target = self._approval_target(db, active, operation, row, original)
            now = self.clock.now()
            if not _eligible_for_preparation(active, operation, target, now):
                raise approvals.ApprovalError("APPROVAL_OPERATION_INELIGIBLE")
            return tuple(
                approvals.request(db, operation, *terms, now)
                for terms in self._approval_terms(active, operation, target)
            )

    def decide_operation_approval(
        self,
        operation: Operation,
        request: str,
        credential: bytes,
        *,
        decision: str,
        lifetime: int = approvals.MAX_AGE,
    ) -> dict:
        """Record an enrolled operator's grant, denial or revocation."""
        operation = load_operation(operation.document)
        with self.state.locked(), self.target.transaction() as db:
            row = db.execute(
                "SELECT * FROM operation WHERE id=?", (operation.id,)
            ).fetchone()
            if row is None or row["digest"] != operation.digest:
                raise approvals.ApprovalError("APPROVAL_BINDING_MISMATCH")
            original = json.loads(row["data"])
            now = self.clock.now()
            if decision == "GRANTED":
                active = self._active()
                target = self._approval_target(db, active, operation, row, original)
                if not _eligible_for_preparation(active, operation, target, now):
                    raise approvals.ApprovalError("APPROVAL_OPERATION_INELIGIBLE")
                if request not in {
                    approvals.request_id(operation, *terms)
                    for terms in self._approval_terms(active, operation, target)
                }:
                    raise approvals.ApprovalError("APPROVAL_BINDING_MISMATCH")
            return approvals.decide(
                db,
                request,
                operation,
                credential,
                now,
                decision=decision,
                lifetime=lifetime,
                authority_context=self._approval_context(original),
                descriptor=RESTART_PROFILE.descriptor()["id"],
                mandatory=original["enforcement_digest"],
            )

    def budget_status(self, operation: Operation, credential: bytes) -> dict:
        operation = load_operation(operation.document)
        with self.state.locked(), self.target.transaction() as db:
            active = self._active()
            principal = self._authority(db, operation, credential)
            now = self.clock.now()
            aggregate.expire_unused(db, now)
            return {
                "assurance": "AUTHORITATIVE_ACCOUNTING_AT_READ",
                "as_of": timestamp(now),
                "budgets": [
                    aggregate.usage(db, budget, operation.action["principal"])
                    for budget in active.compiled.spec.budgets.values()
                    if principal["enabled"]
                    and budget.scope == operation.action["scope"]
                    and operation.action["principal"] in budget.ceilings
                ],
            }

    def aggregate_records(self) -> list[dict]:
        with self.target.transaction() as db:
            return [
                json.loads(row["record"])
                for row in db.execute(
                    "SELECT record FROM aggregate_journal ORDER BY sequence"
                )
            ]

    def prepare(
        self,
        operation: Operation,
        credential: bytes,
        *,
        proposal_dependencies: tuple[str, ...] = (),
    ) -> dict:
        operation = load_operation(operation.document)
        with self.state.locked(), self.target.transaction() as db:
            active = self._active()
            authority = self._authority(db, operation, credential)
            contract = active.contract
            row = db.execute(
                "SELECT * FROM operation WHERE id=?", (operation.id,)
            ).fetchone()
            if not authority["enabled"]:
                raise AdmissionError(
                    "AUTHORITY_REVOKED", "principal/workload authority is revoked"
                )
            if row is not None:
                if row["digest"] != operation.digest:
                    raise AdmissionError(
                        "OPERATION_SUBSTITUTION",
                        "the identifier already binds different operation content",
                    )
                phase = self._invocation_phase(db, operation)
                if row["receipt"] is not None:
                    phase = "COMMITTED"
                elif row["uncertain"]:
                    phase = "RECONCILIATION_REQUIRED"
                return _result(
                    "BOUND", [], binding=row["binding"], operation_state=phase
                )
            if (
                operation.document["contract"] != contract["id"]
                or operation.document["audience"] != contract["audience"]
            ):
                raise AdmissionError(
                    "CONTRACT_OR_AUDIENCE_MISMATCH",
                    "new bindings require the active contract and target audience",
                )
            now = self.clock.now()
            linkage = {
                "operation": operation.digest,
                "contract": contract["id"],
                "authority_epoch": authority["epoch"],
                "policy_epoch": active.epoch,
                "enforcement_digest": contract["governance"]["enforcement_digest"],
            }
            binding = identity("operation-binding", linkage)
            proposed = execution_record(
                contract,
                operation,
                "OPERATION_PROPOSED",
                now,
                plane="agent",
                issuer=operation.document["actor"]["workload"],
                assurance="AGENT_REPORTED",
                dependencies=proposal_dependencies,
                explanation={
                    "scope": operation.document["scope"],
                    "parameters": operation.document["parameters"],
                },
            )
            requested = execution_record(
                contract,
                operation,
                "EVIDENCE_REQUESTED",
                now,
                dependencies=(proposed["id"],),
                explanation={
                    "fact": FACT,
                    "binding": operation.digest,
                    "resource": operation.document["resource"],
                },
            )
            issued = execution_record(
                contract,
                operation,
                "OPERATION_BOUND",
                now,
                dependencies=(requested["id"],),
                typed=(
                    dependency("operation_binding", operation.id, binding),
                    dependency("authority_epoch", "principal", authority["epoch"]),
                    dependency("policy", "epoch", active.epoch),
                ),
                explanation={"binding": binding, "scope": "binding_only"},
            )
            db.execute(
                "INSERT INTO operation (id,digest,binding,data) VALUES (?, ?, ?, ?)",
                (
                    operation.id,
                    operation.digest,
                    binding,
                    canonical_json(
                        {
                            **linkage,
                            "contract_record": contract,
                            "bound_record": issued["id"],
                            "operation_document": operation.document,
                            **(
                                {"atomic_approval": True}
                                if active.atomic_approval
                                else {}
                            ),
                        }
                    ),
                ),
            )
            records = [proposed, requested, issued]
            _append(db, operation, *records)
            return _result("BOUND", records, binding=binding)

    def _verified(
        self,
        db: sqlite3.Connection,
        operation: Operation,
        active: ActivePolicy,
        envelopes: tuple[dict, ...],
        now: datetime,
    ) -> tuple[VerifiedEvidence, ...]:
        if not envelopes:
            raise EvidenceError(
                "EVIDENCE_MISSING",
                "an independently authenticated health observation is required",
            )
        revoked = {row["id"] for row in db.execute("SELECT id FROM revoked_issuer")}
        profile = active.compiled.manifest["execution"]["configuration"][
            "evidence_profile"
        ]
        verified = tuple(
            self.evidence.verify(
                item, operation, profile=profile, now=now, revoked=revoked
            )
            for item in envelopes
        )
        if len({item.record["value"] for item in verified}) != 1:
            raise EvidenceError(
                "CONFLICTING_EVIDENCE", "authenticated health observations conflict"
            )
        return verified

    def _mandates(
        self,
        active: ActivePolicy,
        operation: Operation,
        evidence: tuple[VerifiedEvidence, ...],
        now: datetime,
        records: list[dict],
    ) -> tuple[list[FreshEvidence], tuple[str, ...]]:
        contract, compiled = active.contract, active.compiled
        health = evidence[0].record["value"]
        if compiled.cedar is None or compiled.projection is None:
            raise AdmissionError(
                "CONTROL_PROVIDER_UNAVAILABLE",
                "the required verified native Cedar projection is missing",
            )
        snapshot = Snapshot(
            "authenticated-target-admission",
            now,
            tuple(
                Observation(
                    f"verified-{item.id}",
                    FACT,
                    item.record["value"],
                    datetime.fromisoformat(item.record["observed_at"]),
                    resource=operation.action["resource"],
                    source=item.authenticated_source,
                )
                for item in {ref.id: ref for ref in evidence}.values()
            ),
        )
        decision = CedarAdapter(
            compiled.spec,
            compiled.cedar,
            compiled.projection,
            ready=True,
            decision_only=True,
            durable_duties=compiled.spec.version == AGGREGATE_VERSION,
        ).authorize(Proposal(operation.action, snapshot))
        ids = tuple(item.id for item in evidence)
        records.append(
            execution_record(
                contract,
                operation,
                "MANDATORY_AUTHORIZATION_EVALUATED",
                now,
                plane="control",
                issuer=decision.issuer.id,
                assurance="NATIVE_PROVIDER"
                if decision.assurance == "PROVIDER_EVALUATED"
                else "UNRESOLVED",
                rules=decision.rule_references,
                evidence=ids,
                dependencies=(records[-1]["id"], decision.id),
                explanation={"judgment": decision.to_dict()},
            )
        )
        if decision.verdict is not Verdict.CEDAR_AUTHORIZED:
            raise AdmissionError(
                "CURRENT_MANDATORY_DENIED", f"native Cedar returned {decision.verdict}"
            )
        freshness = []
        rules: tuple[MandatoryRule, ...] = (
            *compiled.spec.mandates,
            *compiled.spec.hard_policies,
        )
        for rule in rules:
            if (
                not rule.selector.matches(operation.action)
                or rule.when.evaluate(lambda _: health, operation.action) is not True
            ):
                continue
            for requirement in rule.requirements:
                payload = requirement.payload
                if isinstance(payload, Approval) and active.atomic_approval:
                    # Approval has its own transactional check and journal evidence.
                    continue
                if isinstance(payload, FreshEvidence):
                    for item in evidence:
                        check_freshness(item, now, payload.max_age_seconds)
                    freshness.append(payload)
                elif isinstance(payload, TargetPrecondition):
                    if (
                        payload.predicate.evaluate(lambda _: health, operation.action)
                        is not True
                    ):
                        raise AdmissionError(
                            "TARGET_PREDICATE_UNSATISFIED",
                            f"declared target predicate {requirement.id!r} failed",
                        )
                elif not (
                    isinstance(payload, Reservation)
                    and compiled.spec.version == AGGREGATE_VERSION
                ):
                    raise AdmissionError(
                        "UNSUPPORTED_REQUIREMENT",
                        "an applicable execution requirement is unresolved",
                    )
                records.append(
                    execution_record(
                        contract,
                        operation,
                        "EXECUTION_REQUIREMENT_SATISFIED",
                        now,
                        dependencies=(records[-1]["id"],),
                        rules=(rule.id,),
                        evidence=ids,
                        explanation={
                            "requirement": requirement.id,
                            "kind": requirement.kind,
                        },
                    )
                )
        if not freshness:
            raise AdmissionError(
                "FRESHNESS_REQUIREMENT_UNRESOLVED",
                "no applicable freshness requirement was established",
            )
        return freshness, decision.rule_references

    def _before_commit(self) -> None:
        """Boundary used by the reference failure-injection tests."""

    def _after_approval_consumption(self) -> None:
        """Boundary used to verify rollback of consumed grants and the pending effect."""

    def _acknowledge(self) -> None:
        """Acknowledge only after SQLite transaction completion."""

    def execute(
        self,
        operation: Operation,
        binding: str,
        credential: bytes,
        evidence: tuple[dict, ...],
        *,
        grants: Mapping[str, str] | None = None,
    ) -> dict:
        operation = load_operation(operation.document)
        references = dict(grants) if grants is not None else None
        with self.state.locked():
            return self._execute_locked(
                operation, binding, credential, evidence, references
            )

    def _execute_locked(
        self,
        operation: Operation,
        binding: str,
        credential: bytes,
        evidence: tuple[dict, ...],
        grants: Mapping[str, str] | None,
    ) -> dict:
        contract = None
        recording: list[dict] = []
        commit_started = False
        try:
            with self.target.transaction() as db:
                authority = self._authority(db, operation, credential)
                row = self._lookup(db, operation, binding)
                original = json.loads(row["data"])
                contract = original["contract_record"]
                if row["receipt"] is not None:
                    return _result("REPLAYED", [], receipt=json.loads(row["receipt"]))
                if self._invocation_phase(db, operation) == "PROVEN_NON_COMMIT":
                    return _result("REJECTED", [], code="OPERATION_FENCED")
                if row["uncertain"]:
                    return _result(
                        "OUTCOME_UNKNOWN", [], code="RECONCILIATION_REQUIRED"
                    )
                now = self.clock.now()
                try:
                    active = self._active()
                    contract = active.contract
                    if (
                        not authority["enabled"]
                        or authority["epoch"] != original["authority_epoch"]
                    ):
                        raise AdmissionError(
                            "AUTHORITY_REVOKED",
                            "the bound principal/workload authority epoch is no longer current",
                        )
                    if (
                        active.epoch != original["policy_epoch"]
                        or contract["governance"]["enforcement_digest"]
                        != original["enforcement_digest"]
                        or operation.document["audience"] != contract["audience"]
                    ):
                        raise AdmissionError(
                            "STALE_EXECUTION_CONTRACT",
                            "the authoritative effect policy or boundary has changed",
                        )
                    observed = self._verified(db, operation, active, evidence, now)
                    evidence_ids = tuple(item.id for item in observed)
                    bound_resource = operation.document["resource"]
                    target = db.execute(
                        "SELECT * FROM resource WHERE id=?", (bound_resource["id"],)
                    ).fetchone()
                    expiry = min(
                        datetime.fromisoformat(item.record["expires_at"])
                        for item in observed
                    )
                    recording.append(
                        execution_record(
                            contract,
                            operation,
                            "EVIDENCE_AUTHENTICATED",
                            now,
                            assurance="AUTHENTICATED_EVIDENCE",
                            evidence=evidence_ids,
                            dependencies=(original["bound_record"],),
                            typed=tuple(
                                dependency(
                                    "evidence",
                                    item.authenticated_source,
                                    item.id,
                                    expires_at=item.record["expires_at"],
                                )
                                for item in observed
                            ),
                            valid_until=timestamp(expiry),
                            explanation={
                                "evidence": [item.record for item in observed],
                                "received_at": [item.received_at for item in observed],
                            },
                        )
                    )
                    if target is None or (target["version"], target["incarnation"]) != (
                        bound_resource["state_version"],
                        bound_resource["incarnation"],
                    ):
                        raise AdmissionError(
                            "TARGET_VERSION_CHANGED",
                            "the target incarnation or version differs from the operation",
                        )
                    if (
                        not _health(target)
                        or _health(target) != observed[0].record["value"]
                    ):
                        raise AdmissionError(
                            "TARGET_HEALTH_PRECONDITION",
                            "the target is not currently unhealthy with matching evidence",
                        )
                    spec = active.compiled.spec
                    coordinated = spec.version == AGGREGATE_VERSION
                    if coordinated:
                        amounts = aggregate.requests(spec, operation, _health(target))
                        aggregate.validate(
                            db,
                            spec,
                            operation,
                            row,
                            active.epoch,
                            authority["epoch"],
                            amounts,
                            now,
                        )
                    freshness, applied_rules = self._mandates(
                        active, operation, observed, now, recording
                    )
                    admission_time = self.clock.now()
                    if admission_time < now:
                        raise AdmissionError(
                            "ADMISSION_CLOCK_REGRESSION",
                            "trusted time regressed during the attempt",
                        )
                    for item in observed:
                        if admission_time >= datetime.fromisoformat(
                            item.record["expires_at"]
                        ):
                            raise EvidenceError(
                                "EVIDENCE_EXPIRED",
                                "evidence expired before the target admission point",
                            )
                        for requirement in freshness:
                            check_freshness(
                                item, admission_time, requirement.max_age_seconds
                            )
                    age_limit = min(req.max_age_seconds for req in freshness)
                    expiry = min(
                        freshness_expiry(item.record["observed_at"], age_limit, expiry)
                        for item in observed
                    )
                    checked_grants = self._verified_approvals(
                        db, active, operation, target, original, grants, admission_time
                    )
                    reservation_dependencies = ()
                    if active.atomic_approval:
                        reservation_dependencies = tuple(
                            dependency(
                                "reservation",
                                hold["budget"],
                                hold["id"],
                                expires_at=hold["expires"],
                            )
                            for hold in aggregate.holdings(db, operation)
                        )
                        for (rule, requirement, issuer), grant in checked_grants:
                            recording.append(
                                execution_record(
                                    contract,
                                    operation,
                                    "EXECUTION_REQUIREMENT_SATISFIED",
                                    admission_time,
                                    issuer=issuer,
                                    rules=(rule,),
                                    evidence=(grant["id"],),
                                    dependencies=(recording[-1]["id"],),
                                    valid_until=grant["expires_at"],
                                    explanation={
                                        "requirement": requirement,
                                        "kind": "approval",
                                    },
                                )
                            )
                        evidence_ids += tuple(
                            grant["id"] for _, grant in checked_grants
                        )
                    admission_expiry = min(
                        (
                            expiry,
                            *(
                                datetime.fromisoformat(grant["expires_at"])
                                for _, grant in checked_grants
                            ),
                            *(
                                datetime.fromisoformat(hold["expires_at"])
                                for hold in reservation_dependencies
                            ),
                        )
                    )
                    typed = (
                        dependency("policy", "epoch", active.epoch),
                        dependency("authority_epoch", "principal", authority["epoch"]),
                        dependency("operation_binding", operation.id, binding),
                        dependency(
                            "target_state_version", target["id"], target["version"]
                        ),
                        *(
                            dependency(
                                "mandate",
                                rule,
                                contract["governance"]["enforcement_digest"],
                            )
                            for rule in applied_rules
                            if rule
                            in {entry.id for entry in active.compiled.spec.mandates}
                        ),
                        *(
                            dependency(
                                "evidence",
                                item.authenticated_source,
                                item.id,
                                expires_at=timestamp(expiry),
                            )
                            for item in observed
                        ),
                        *reservation_dependencies,
                        *(
                            dependency(
                                "approval",
                                grant["request"],
                                grant["id"],
                                expires_at=grant["expires_at"],
                            )
                            for _, grant in checked_grants
                        ),
                    )
                    admission = execution_record(
                        contract,
                        operation,
                        "ADMISSION_PERMITTED",
                        admission_time,
                        evidence=evidence_ids,
                        rules=applied_rules,
                        valid_until=timestamp(admission_expiry),
                        dependencies=(recording[-1]["id"],),
                        typed=typed,
                        explanation={
                            "authority_epoch": authority["epoch"],
                            "policy_epoch": active.epoch,
                            "effect_boundary": "sqlite_restart_commit",
                        },
                    )
                except (
                    AdmissionError,
                    EvidenceError,
                    aggregate.CapacityError,
                    approvals.ApprovalError,
                ) as exc:
                    event = (
                        "EVIDENCE_REJECTED"
                        if isinstance(exc, EvidenceError)
                        else "AUTHORITY_STALE"
                        if exc.code in {"AUTHORITY_REVOKED", "STALE_EXECUTION_CONTRACT"}
                        else "EXECUTION_REQUIREMENT_UNRESOLVED"
                    )
                    last = (
                        recording[-1]["id"] if recording else original["bound_record"]
                    )
                    reason = {"code": exc.code, "summary": str(exc)}
                    refs = tuple(recording[0]["evidence"]) if recording else ()
                    rules = tuple(recording[-1]["rules"]) if recording else ()
                    recording.append(
                        execution_record(
                            contract,
                            operation,
                            event,
                            now,
                            evidence=refs,
                            rules=rules,
                            dependencies=(last,),
                            assurance="UNRESOLVED",
                            explanation=reason,
                        )
                    )
                    recording.append(
                        execution_record(
                            contract,
                            operation,
                            "ADMISSION_REJECTED",
                            now,
                            evidence=refs,
                            rules=rules,
                            dependencies=(recording[-1]["id"],),
                            explanation=reason,
                        )
                    )
                    _append(db, operation, *recording)
                    db.execute(
                        "DELETE FROM invocation_progress WHERE operation_id=? AND phase='DISPATCH_PENDING'",
                        (operation.id,),
                    )
                    return _result("REJECTED", recording, code=exc.code)

                if coordinated:
                    aggregate.advance(
                        db, operation, "RESERVED", "EFFECT_PENDING", admission_time
                    )
                updated = db.execute(
                    """UPDATE resource SET version=version+1, unhealthy=0,
                                       restart_count=restart_count+1,last_mode=?
                                       WHERE id=? AND incarnation=? AND version=? AND unhealthy=1""",
                    (
                        operation.document["parameters"]["mode"],
                        target["id"],
                        target["incarnation"],
                        target["version"],
                    ),
                )
                if updated.rowcount != 1:
                    raise sqlite3.IntegrityError("target compare-and-swap failed")
                # The operation and its outcome are still uncommitted and can be rolled back.
                self._before_commit()
                # Re-validate active governance generation & content hashes immediately prior to commit
                rechecked = self._active()
                if (
                    rechecked.epoch != active.epoch
                    or rechecked.contract["governance"]["enforcement_digest"]
                    != contract["governance"]["enforcement_digest"]
                ):
                    raise AdmissionError(
                        "STALE_EXECUTION_CONTRACT",
                        "active governance changed before protected commit",
                    )
                ready_to_commit = self.clock.now()
                if ready_to_commit < admission_time:
                    raise EvidenceError(
                        "ADMISSION_CLOCK_REGRESSION",
                        "trusted time regressed before commit",
                    )
                for observed_item in observed:
                    if ready_to_commit >= datetime.fromisoformat(
                        observed_item.record["expires_at"]
                    ):
                        raise EvidenceError(
                            "EVIDENCE_EXPIRED",
                            "authenticated health expired before commit",
                        )
                    for requirement in freshness:
                        check_freshness(
                            observed_item, ready_to_commit, requirement.max_age_seconds
                        )
                if coordinated:
                    aggregate.validate(
                        db,
                        spec,
                        operation,
                        row,
                        active.epoch,
                        authority["epoch"],
                        amounts,
                        ready_to_commit,
                    )
                if checked_grants:
                    for _, grant in self._verified_approvals(
                        db,
                        rechecked,
                        operation,
                        target,
                        original,
                        grants,
                        ready_to_commit,
                    ):
                        approvals.consume(db, grant, ready_to_commit)
                    self._after_approval_consumption()
                receipt_body = {
                    "version": VERSION,
                    "operation": {"id": operation.id, "digest": operation.digest},
                    "governance": contract["governance"],
                    "contract": contract["id"],
                    "admission": admission["id"],
                    "resource": bound_resource,
                    "new_version": target["version"] + 1,
                    "restart_count": target["restart_count"] + 1,
                    "parameters": operation.document["parameters"],
                    "committed_at": timestamp(ready_to_commit),
                    "evidence": list(evidence_ids),
                }
                receipt = {
                    "id": identity("effect-receipt", receipt_body),
                    **receipt_body,
                }
                validate_structure("effect-receipt", receipt, VERSION)
                if coordinated:
                    aggregate.advance(
                        db,
                        operation,
                        "EFFECT_PENDING",
                        "COMMITTED",
                        ready_to_commit,
                        receipt["id"],
                    )
                    duties.create(db, spec, operation, receipt, ready_to_commit)
                committed = execution_record(
                    contract,
                    operation,
                    "EFFECT_COMMITTED",
                    ready_to_commit,
                    plane="target",
                    assurance="LOCAL_EFFECT_RECEIPT",
                    rules=applied_rules,
                    evidence=evidence_ids,
                    dependencies=(admission["id"],),
                    typed=(
                        *typed,
                        dependency("admission_decision", operation.id, admission["id"]),
                        dependency("effect_receipt", operation.id, receipt["id"]),
                    ),
                    explanation={
                        "receipt": receipt["id"],
                        "new_version": receipt["new_version"],
                    },
                )
                _append(db, operation, *recording, admission, committed)
                db.execute(
                    "UPDATE operation SET receipt=?,uncertain=0 WHERE id=?",
                    (canonical_json(receipt), operation.id),
                )
                commit_started = True
            self._acknowledge()
            return _result(
                "COMMITTED", [*recording, admission, committed], receipt=receipt
            )
        except AdmissionError as exc:
            return self._record_unbound_rejection(operation, exc)
        except (
            OSError,
            sqlite3.Error,
            EvidenceError,
            aggregate.CapacityError,
            approvals.ApprovalError,
        ) as exc:
            if contract is None:
                return _result("OUTCOME_UNKNOWN", [], code="TARGET_UNAVAILABLE")
            return self._record_failed_io(operation, contract, commit_started, exc)

    def _record_unbound_rejection(
        self, operation: Operation, exc: AdmissionError
    ) -> dict:
        try:
            with self.target.transaction() as db:
                row = db.execute(
                    "SELECT data FROM operation WHERE id=?", (operation.id,)
                ).fetchone()
                if row:
                    original = json.loads(row["data"])
                    contract = original["contract_record"]
                    causal: tuple[str, ...] = (original["bound_record"],)
                else:
                    contract = self._active().contract
                    causal = ()
                item = execution_record(
                    contract,
                    operation,
                    "ADMISSION_REJECTED",
                    self.clock.now(),
                    assurance="UNRESOLVED",
                    dependencies=causal,
                    explanation={"code": exc.code, "summary": str(exc)},
                )
                _append(db, operation, item)
        except (AdmissionError, sqlite3.Error):
            return _result("REJECTED", [], code=exc.code, detail=str(exc))
        return _result("REJECTED", [item], code=exc.code)

    def _record_failed_io(
        self, operation: Operation, contract: dict, uncertain: bool, exc: Exception
    ) -> dict:
        event = "EFFECT_OUTCOME_UNKNOWN" if uncertain else "EFFECT_REJECTED"
        status = "OUTCOME_UNKNOWN" if uncertain else "REJECTED"
        item = execution_record(
            contract,
            operation,
            event,
            self.clock.now(),
            assurance="UNRESOLVED",
            explanation={
                "code": "COMMIT_ACK_UNKNOWN"
                if uncertain
                else getattr(exc, "code", "TARGET_TRANSACTION_FAILED"),
                "error": str(exc),
            },
        )
        try:
            with self.target.transaction() as db:
                if uncertain:
                    aggregate.advance(
                        db, operation, "RESERVED", "OUTCOME_UNKNOWN", self.clock.now()
                    )
                    db.execute(
                        """UPDATE operation SET uncertain=1 WHERE id=? AND receipt IS NULL
                           AND NOT EXISTS (
                               SELECT 1 FROM invocation_progress
                               WHERE operation_id=operation.id AND phase='PROVEN_NON_COMMIT'
                           )""",
                        (operation.id,),
                    )
                if not uncertain:
                    db.execute(
                        "DELETE FROM invocation_progress WHERE operation_id=? AND phase='DISPATCH_PENDING'",
                        (operation.id,),
                    )
                _append(db, operation, item)
        except sqlite3.Error:
            return _result("OUTCOME_UNKNOWN", [], code="TARGET_JOURNAL_UNAVAILABLE")
        return _result(status, [item], code=item["explanation"]["code"])

    def reconcile(self, operation: Operation, binding: str, credential: bytes) -> dict:
        operation = load_operation(operation.document)
        with self.target.transaction() as db:
            self._authority(db, operation, credential)
            row = self._lookup(db, operation, binding)
            metadata = json.loads(row["data"])
            receipt = json.loads(row["receipt"]) if row["receipt"] else None
            earlier = [
                json.loads(item["record"])
                for item in db.execute(
                    "SELECT record FROM journal WHERE operation_id=? ORDER BY sequence",
                    (operation.id,),
                )
            ]
            basis = tuple(
                item["id"]
                for item in earlier
                if item["event"] in {"EFFECT_COMMITTED", "EFFECT_OUTCOME_UNKNOWN"}
            )
            typed = (
                (dependency("effect_receipt", operation.id, receipt["id"]),)
                if receipt
                else ()
            )
            item = execution_record(
                (
                    {
                        **metadata["contract_record"],
                        "id": receipt["contract"],
                        "governance": receipt["governance"],
                    }
                    if receipt
                    else metadata["contract_record"]
                ),
                operation,
                "EFFECT_RECONCILED",
                self.clock.now(),
                plane="target",
                assurance="LOCAL_EFFECT_RECEIPT",
                typed=typed,
                dependencies=basis or (metadata["bound_record"],),
                evidence=tuple(receipt["evidence"]) if receipt else (),
                explanation={
                    "outcome": "COMMITTED" if receipt else "NO_EFFECT_COMMITTED",
                    "receipt": receipt["id"] if receipt else None,
                },
            )
            db.execute("UPDATE operation SET uncertain=0 WHERE id=?", (operation.id,))
            if receipt is None:
                if metadata.get("atomic_approval"):
                    db.execute(
                        """INSERT INTO invocation_progress VALUES (?, 'PROVEN_NON_COMMIT')
                           ON CONFLICT(operation_id) DO UPDATE SET phase=excluded.phase""",
                        (operation.id,),
                    )
                else:
                    db.execute(
                        "UPDATE invocation_progress SET phase='PROVEN_NON_COMMIT' WHERE operation_id=?",
                        (operation.id,),
                    )
                for prior in ("RESERVED", "OUTCOME_UNKNOWN"):
                    aggregate.advance(
                        db, operation, prior, "RELEASED", self.clock.now()
                    )
            _append(db, operation, item)
            return _result("RECONCILED", [item], receipt=receipt)

    def records(self) -> list[dict]:
        with self.target.transaction() as db:
            return [
                json.loads(row["record"])
                for row in db.execute("SELECT record FROM journal ORDER BY sequence")
            ]
