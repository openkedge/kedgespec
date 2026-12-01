"""Commit-time runtime witness verification, admission (Procedure 1b), and single-use fencing.

Establishes an explicit three-layer trust boundary:
  1. UntrustedWitnessClaim: serialized external claim containing zero self-asserted
     authenticity booleans.
  2. TrustedWitnessVerifier -> VerifiedWitness: cryptographic canonical verification
     (HMAC-SHA256 / pluggable signature verification) producing a module-sealed
     VerifiedWitness object.
  3. Protected Runtime Admission (admit_verified_witnesses / validate_runtime_witnesses):
     fail-closed qualified admission enforcing complete clause-to-rule binding,
     validated-epoch alignment (alpha_validated == alpha_fence == alpha_commit),
     strict preservation-class obligations, unknown-enum rejection, duplicate-witness
     rejection, and transactional single-use evidence consumption.

Single-use durability profiles are separated explicitly:
  - InProcessSingleUseStore (SingleUseEvidenceStore): IN_PROCESS_ONLY
  - SQLiteSingleUseEvidenceStore: DURABLE_SINGLE_HOST (flock + SQLite BEGIN IMMEDIATE)
  - Cross-host / geo-distributed single-use protection is not claimed here.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Protocol

from ..compiler.coverage import VALID_PREDICATE_KINDS, VALID_PRESERVATION_CLASSES
from ..serialization import canonical_json

VALID_EVIDENCE_REUSABILITY: frozenset[str] = frozenset({"REUSABLE", "SINGLE_USE"})
VALID_REVALIDATION_STATES: frozenset[str] = frozenset(
    {"NOT_NEEDED", "SUCCEEDED", "REQUESTED_INCOMPLETE", "FAILED"}
)
VALID_CLAIMED_VERDICTS: frozenset[str] = frozenset({"FAVORABLE", "UNFAVORABLE", "INDETERMINATE"})

# Private module-level verification seal preventing callers from forging VerifiedWitness
_VERIFICATION_SEAL = object()


class WitnessVerificationError(ValueError):
    """Raised when an untrusted witness claim fails trusted verification."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class SingleUseStoreProtocol(Protocol):
    """Contract for single-use consumable authority stores."""

    durability_profile: str  # "IN_PROCESS_ONLY" | "DURABLE_SINGLE_HOST"

    def status_of(self, evidence_id: str) -> tuple[str, str | None]: ...
    def consumed_by(self, evidence_id: str) -> str | None: ...
    def reserve_all(self, evidence_ids: Sequence[str], op_id: str) -> tuple[bool, tuple[str, ...]]: ...
    def consume_all(self, evidence_ids: Sequence[str], op_id: str) -> tuple[bool, tuple[str, ...]]: ...
    def release_reserved(self, evidence_ids: Sequence[str], op_id: str) -> int: ...
    def atomic_consume(self, evidence_id: str, op_id: str) -> bool: ...


class SingleUseEvidenceStore:
    """Thread-safe in-process single-use evidence store (profile: IN_PROCESS_ONLY).

    Lifecycle per evidence_id:
      AVAILABLE -> RESERVED_FOR_OPERATION(op_id) -> CONSUMED(op_id)
      RESERVED_FOR_OPERATION(op_id) -> AVAILABLE (via release_reserved on safe cancel)

    Multi-evidence acquisition (reserve_all / consume_all) is all-or-nothing under
    a single lock acquisition: if any item conflicts, no item is modified.
    Process restarts clear this store; use SQLiteSingleUseEvidenceStore for
    durable single-host persistence across restarts or OS processes.
    """

    durability_profile: str = "IN_PROCESS_ONLY"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # evidence_id -> (state, op_id) where state in {"RESERVED_FOR_OPERATION", "CONSUMED"}
        self._records: dict[str, tuple[str, str]] = {}

    def status_of(self, evidence_id: str) -> tuple[str, str | None]:
        with self._lock:
            entry = self._records.get(evidence_id)
            if entry is None:
                return ("AVAILABLE", None)
            return entry

    def consumed_by(self, evidence_id: str) -> str | None:
        with self._lock:
            entry = self._records.get(evidence_id)
            if entry is None:
                return None
            return entry[1]

    def reserve_all(
        self, evidence_ids: Sequence[str], op_id: str
    ) -> tuple[bool, tuple[str, ...]]:
        """Atomically reserve all evidence_ids for op_id (all-or-nothing)."""
        unique_ids = tuple(dict.fromkeys(evidence_ids))
        if not unique_ids:
            return True, ()
        with self._lock:
            conflicts: list[str] = []
            for ev_id in unique_ids:
                existing = self._records.get(ev_id)
                if existing is not None:
                    st, owner = existing
                    # Idempotent re-reservation allowed only when RESERVED_FOR_OPERATION by same op_id
                    if not (st == "RESERVED_FOR_OPERATION" and owner == op_id):
                        conflicts.append(ev_id)
            if conflicts:
                return False, tuple(conflicts)
            for ev_id in unique_ids:
                self._records[ev_id] = ("RESERVED_FOR_OPERATION", op_id)
            return True, ()

    def consume_all(
        self, evidence_ids: Sequence[str], op_id: str
    ) -> tuple[bool, tuple[str, ...]]:
        """Atomically consume all evidence_ids for op_id (all-or-nothing).

        Succeeds iff every item is AVAILABLE or RESERVED_FOR_OPERATION for op_id.
        Already-CONSUMED items (even for the same op_id) cannot be re-consumed to
        authorize a second distinct effect; idempotent effect replay is handled at
        the target receipt table rather than by re-consuming authority tokens.
        """
        unique_ids = tuple(dict.fromkeys(evidence_ids))
        if not unique_ids:
            return True, ()
        with self._lock:
            conflicts: list[str] = []
            for ev_id in unique_ids:
                existing = self._records.get(ev_id)
                if existing is not None:
                    st, owner = existing
                    if not (st == "RESERVED_FOR_OPERATION" and owner == op_id):
                        conflicts.append(ev_id)
            if conflicts:
                return False, tuple(conflicts)
            for ev_id in unique_ids:
                self._records[ev_id] = ("CONSUMED", op_id)
            return True, ()

    def release_reserved(self, evidence_ids: Sequence[str], op_id: str) -> int:
        """Release RESERVED_FOR_OPERATION entries owned by op_id; never releases CONSUMED."""
        released = 0
        with self._lock:
            for ev_id in dict.fromkeys(evidence_ids):
                existing = self._records.get(ev_id)
                if existing is not None and existing == ("RESERVED_FOR_OPERATION", op_id):
                    del self._records[ev_id]
                    released += 1
        return released

    def atomic_consume(self, evidence_id: str, op_id: str) -> bool:
        """Atomically claim evidence_id for op_id; return False if already claimed."""
        ok, _ = self.consume_all((evidence_id,), op_id)
        return ok


InProcessSingleUseStore = SingleUseEvidenceStore


class SQLiteSingleUseEvidenceStore:
    """Durable single-host single-use evidence store (profile: DURABLE_SINGLE_HOST).

    Serializes concurrent OS threads and OS processes on a single host via POSIX
    fcntl.flock(LOCK_EX) combined with SQLite BEGIN IMMEDIATE and PRAGMA
    synchronous=FULL. Survives process crashes and restarts. Multi-evidence
    reserve_all / consume_all execute inside one atomic SQLite transaction.
    """

    durability_profile: str = "DURABLE_SINGLE_HOST"

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.lock_path = self.db_path.with_suffix(self.db_path.suffix + ".lock")
        self._thread_lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._locked(), self._tx() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS single_use_evidence (
                    evidence_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL CHECK (state IN ('RESERVED_FOR_OPERATION', 'CONSUMED')),
                    op_id TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    @contextmanager
    def _locked(self) -> Iterator[None]:
        import fcntl

        with self._thread_lock:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            with self.lock_path.open("a") as lock_file:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def status_of(self, evidence_id: str) -> tuple[str, str | None]:
        with self._locked(), closing(sqlite3.connect(self.db_path, timeout=30.0)) as conn:
            row = conn.execute(
                "SELECT state, op_id FROM single_use_evidence WHERE evidence_id=?",
                (evidence_id,),
            ).fetchone()
            if row is None:
                return ("AVAILABLE", None)
            return (str(row[0]), str(row[1]))

    def consumed_by(self, evidence_id: str) -> str | None:
        _, owner = self.status_of(evidence_id)
        return owner

    def reserve_all(
        self, evidence_ids: Sequence[str], op_id: str
    ) -> tuple[bool, tuple[str, ...]]:
        unique_ids = tuple(dict.fromkeys(evidence_ids))
        if not unique_ids:
            return True, ()
        now = datetime.now(UTC).isoformat()
        with self._locked(), self._tx() as db:
            conflicts: list[str] = []
            for ev_id in unique_ids:
                row = db.execute(
                    "SELECT state, op_id FROM single_use_evidence WHERE evidence_id=?",
                    (ev_id,),
                ).fetchone()
                if row is not None and not (
                    row["state"] == "RESERVED_FOR_OPERATION" and row["op_id"] == op_id
                ):
                    conflicts.append(ev_id)
            if conflicts:
                return False, tuple(conflicts)
            for ev_id in unique_ids:
                db.execute(
                    """
                    INSERT INTO single_use_evidence(evidence_id, state, op_id, updated_at)
                    VALUES (?, 'RESERVED_FOR_OPERATION', ?, ?)
                    ON CONFLICT(evidence_id) DO UPDATE SET
                        state='RESERVED_FOR_OPERATION',
                        updated_at=excluded.updated_at
                    WHERE op_id=excluded.op_id AND state='RESERVED_FOR_OPERATION'
                    """,
                    (ev_id, op_id, now),
                )
            return True, ()

    def consume_all(
        self, evidence_ids: Sequence[str], op_id: str
    ) -> tuple[bool, tuple[str, ...]]:
        unique_ids = tuple(dict.fromkeys(evidence_ids))
        if not unique_ids:
            return True, ()
        now = datetime.now(UTC).isoformat()
        with self._locked(), self._tx() as db:
            conflicts: list[str] = []
            for ev_id in unique_ids:
                row = db.execute(
                    "SELECT state, op_id FROM single_use_evidence WHERE evidence_id=?",
                    (ev_id,),
                ).fetchone()
                if row is not None and not (
                    row["state"] == "RESERVED_FOR_OPERATION" and row["op_id"] == op_id
                ):
                    conflicts.append(ev_id)
            if conflicts:
                return False, tuple(conflicts)
            for ev_id in unique_ids:
                db.execute(
                    """
                    INSERT INTO single_use_evidence(evidence_id, state, op_id, updated_at)
                    VALUES (?, 'CONSUMED', ?, ?)
                    ON CONFLICT(evidence_id) DO UPDATE SET
                        state='CONSUMED',
                        updated_at=excluded.updated_at
                    WHERE op_id=excluded.op_id AND state='RESERVED_FOR_OPERATION'
                    """,
                    (ev_id, op_id, now),
                )
            return True, ()

    def release_reserved(self, evidence_ids: Sequence[str], op_id: str) -> int:
        unique_ids = tuple(dict.fromkeys(evidence_ids))
        if not unique_ids:
            return 0
        released = 0
        with self._locked(), self._tx() as db:
            for ev_id in unique_ids:
                cur = db.execute(
                    "DELETE FROM single_use_evidence WHERE evidence_id=? AND state='RESERVED_FOR_OPERATION' AND op_id=?",
                    (ev_id, op_id),
                )
                released += cur.rowcount
        return released

    def atomic_consume(self, evidence_id: str, op_id: str) -> bool:
        ok, _ = self.consume_all((evidence_id,), op_id)
        return ok


@dataclass(frozen=True)
class ExpectedReservation:
    """Authoritative reservation expectation for Class 5 (coordinated_reservation)."""

    budget_id: str
    accounting_epoch: int
    required_quantity: int
    reservation_id: str | None = None


@dataclass(frozen=True)
class UntrustedWitnessClaim:
    """Layer 1: Untrusted serialized witness claim carrying zero self-asserted trust flags."""

    clause_id: str
    rule_id: str
    mandatory_semantic_id: str
    action_descriptor_id: str
    operation_content_digest: str
    unique_operation_id: str
    idempotency_scope: str
    resource_id: str
    resource_incarnation: str
    principal: str
    provider_id: str
    provider_version: str
    authority_epoch: int  # Validated authority epoch bound directly to this evaluation
    evidence_id: str
    trusted_issuer: str
    preservation_class: str
    consistency_boundary: str
    t_eval: datetime
    claimed_verdict: str = "FAVORABLE"
    action_descriptor_version: str = "1.0"
    delegated_authority_id: str = "M1"
    authority_domain: str = "default"
    # Temporal / preservation contract fields
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    lease_non_revocable_contract: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    immutable_dependency_verified: bool = False
    # Suffix preservation & revalidation fields (C3)
    predicate_kind: str = "boundary_predicate"
    last_valid_index: int = 0
    commit_index: int = 1
    temporarily_false_before_last_valid: bool = False
    invalidated_after_last_valid: bool = False
    revalidation_state: str = "NOT_NEEDED"
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    reservation_id: str | None = None
    budget_id: str | None = None
    accounting_epoch: int | None = None
    reserved_quantity: int | None = None
    target_version_checked_atomically: bool = False
    # Single-use vs reusable authority distinction
    evidence_reusability: str = "REUSABLE"
    single_use_protected_fencing: bool = False

    def canonical_payload(self) -> dict[str, Any]:
        """Deterministic canonical dictionary covered by issuer authentication."""
        return {
            "clause_id": self.clause_id,
            "rule_id": self.rule_id,
            "mandatory_semantic_id": self.mandatory_semantic_id,
            "action_descriptor_id": self.action_descriptor_id,
            "action_descriptor_version": self.action_descriptor_version,
            "operation_content_digest": self.operation_content_digest,
            "unique_operation_id": self.unique_operation_id,
            "idempotency_scope": self.idempotency_scope,
            "resource_id": self.resource_id,
            "resource_incarnation": self.resource_incarnation,
            "principal": self.principal,
            "delegated_authority_id": self.delegated_authority_id,
            "authority_domain": self.authority_domain,
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "authority_epoch": self.authority_epoch,
            "evidence_id": self.evidence_id,
            "trusted_issuer": self.trusted_issuer,
            "preservation_class": self.preservation_class,
            "consistency_boundary": self.consistency_boundary,
            "t_eval": self.t_eval.isoformat(),
            "claimed_verdict": self.claimed_verdict,
            "t_valid_until": self.t_valid_until.isoformat() if self.t_valid_until else None,
            "clock_skew_bound_sec": self.clock_skew_bound_sec,
            "requires_immediate_revocation": self.requires_immediate_revocation,
            "lease_non_revocable_contract": self.lease_non_revocable_contract,
            "is_historical_only": self.is_historical_only,
            "target_requires_current_validity": self.target_requires_current_validity,
            "state_dependencies": list(self.state_dependencies),
            "immutable_dependency_verified": self.immutable_dependency_verified,
            "predicate_kind": self.predicate_kind,
            "last_valid_index": self.last_valid_index,
            "commit_index": self.commit_index,
            "temporarily_false_before_last_valid": self.temporarily_false_before_last_valid,
            "invalidated_after_last_valid": self.invalidated_after_last_valid,
            "revalidation_state": self.revalidation_state,
            "revalidated_at_commit": self.revalidated_at_commit,
            "fenced_epoch_at_commit": self.fenced_epoch_at_commit,
            "active_reservation_bound_op_id": self.active_reservation_bound_op_id,
            "reservation_id": self.reservation_id,
            "budget_id": self.budget_id,
            "accounting_epoch": self.accounting_epoch,
            "reserved_quantity": self.reserved_quantity,
            "target_version_checked_atomically": self.target_version_checked_atomically,
            "evidence_reusability": self.evidence_reusability,
            "single_use_protected_fencing": self.single_use_protected_fencing,
        }


@dataclass(frozen=True)
class CoverageWitness:
    """Fourteen-field operational coverage witness with fail-closed security defaults.

    Security-critical flags (authenticated_favorable_verdict, evidence_integrity_verified,
    single_use_protected_fencing, immutable_dependency_verified, lease_non_revocable_contract)
    ALL default to False so missing verification fails closed.
    """

    clause_id: str
    rule_id: str
    mandatory_semantic_id: str
    action_descriptor_id: str
    operation_content_digest: str
    unique_operation_id: str
    idempotency_scope: str
    resource_id: str
    resource_incarnation: str
    principal: str
    provider_id: str
    provider_version: str
    authority_epoch: int  # Validated authority epoch alpha_validated bound to evaluation
    evidence_id: str
    trusted_issuer: str
    preservation_class: str
    consistency_boundary: str
    t_eval: datetime
    # C2 local clause soundness and integrity fields (FAIL CLOSED by default)
    authenticated_favorable_verdict: bool = False
    evidence_integrity_verified: bool = False
    action_descriptor_version: str = "1.0"
    delegated_authority_id: str = "M1"
    authority_domain: str = "default"
    # Temporal / preservation contract fields
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    lease_non_revocable_contract: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    immutable_dependency_verified: bool = False
    # Suffix preservation & revalidation fields (C3)
    predicate_kind: str = "boundary_predicate"
    last_valid_index: int = 0
    commit_index: int = 1
    temporarily_false_before_last_valid: bool = False
    invalidated_after_last_valid: bool = False
    revalidation_state: str = "NOT_NEEDED"
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    reservation_id: str | None = None
    budget_id: str | None = None
    accounting_epoch: int | None = None
    reserved_quantity: int | None = None
    target_version_checked_atomically: bool = False
    # Single-use vs reusable authority distinction (FAIL CLOSED by default)
    evidence_reusability: str = "REUSABLE"
    single_use_protected_fencing: bool = False


@dataclass(frozen=True)
class VerifiedWitness:
    """Layer 2: Module-sealed witness produced exclusively by TrustedWitnessVerifier."""

    witness: CoverageWitness
    verified_issuer: str
    canonical_digest: str
    _seal: object = None

    @property
    def is_sealed(self) -> bool:
        return self._seal is _VERIFICATION_SEAL


class TrustedWitnessVerifier:
    """Layer 2 trusted verification component authenticating untrusted witness claims."""

    def __init__(
        self,
        issuer_keys: Mapping[str, bytes],
        *,
        signature_verifier: Callable[[str, bytes, str], bool] | None = None,
    ) -> None:
        if not issuer_keys and signature_verifier is None:
            raise ValueError("TrustedWitnessVerifier requires issuer_keys or signature_verifier")
        self._issuer_keys = dict(issuer_keys)
        self._signature_verifier = signature_verifier

    @staticmethod
    def _canonical_bytes(claim: UntrustedWitnessClaim) -> bytes:
        return canonical_json(claim.canonical_payload()).encode("utf-8")

    def sign_claim(self, claim: UntrustedWitnessClaim) -> str:
        """Issue an HMAC-SHA256 signature for claim under its issuer's configured key."""
        key = self._issuer_keys.get(claim.trusted_issuer)
        if key is None:
            raise WitnessVerificationError(
                "UNTRUSTED_ISSUER", f"no key registered for issuer {claim.trusted_issuer!r}"
            )
        return hmac.new(key, self._canonical_bytes(claim), hashlib.sha256).hexdigest()

    def verify(
        self,
        claim: UntrustedWitnessClaim,
        signature: str,
        *,
        trusted_issuers: frozenset[str] | None = None,
        fenced_epoch_at_commit: int | None = None,
        single_use_protected_fencing: bool | None = None,
    ) -> VerifiedWitness:
        """Authenticate an UntrustedWitnessClaim and return a sealed VerifiedWitness."""
        if trusted_issuers is not None and claim.trusted_issuer not in trusted_issuers:
            raise WitnessVerificationError(
                "UNTRUSTED_ISSUER",
                f"issuer {claim.trusted_issuer!r} is not in trusted_issuers policy",
            )
        payload_bytes = self._canonical_bytes(claim)
        if self._signature_verifier is not None:
            sig_ok = bool(self._signature_verifier(claim.trusted_issuer, payload_bytes, signature))
        else:
            key = self._issuer_keys.get(claim.trusted_issuer)
            if key is None:
                raise WitnessVerificationError(
                    "UNTRUSTED_ISSUER",
                    f"issuer {claim.trusted_issuer!r} has no registered verification key",
                )
            expected = hmac.new(key, payload_bytes, hashlib.sha256).hexdigest()
            sig_ok = isinstance(signature, str) and hmac.compare_digest(expected, signature)

        if not sig_ok:
            raise WitnessVerificationError(
                "INVALID_WITNESS_SIGNATURE",
                f"signature verification failed for clause {claim.clause_id!r}",
            )
        if claim.claimed_verdict not in VALID_CLAIMED_VERDICTS:
            raise WitnessVerificationError(
                "UNKNOWN_CLAIMED_VERDICT",
                f"unknown verdict {claim.claimed_verdict!r} for clause {claim.clause_id!r}",
            )
        if claim.claimed_verdict != "FAVORABLE":
            raise WitnessVerificationError(
                "UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION",
                f"witness verdict is {claim.claimed_verdict!r}, not FAVORABLE",
            )

        cw = CoverageWitness(
            clause_id=claim.clause_id,
            rule_id=claim.rule_id,
            mandatory_semantic_id=claim.mandatory_semantic_id,
            action_descriptor_id=claim.action_descriptor_id,
            action_descriptor_version=claim.action_descriptor_version,
            operation_content_digest=claim.operation_content_digest,
            unique_operation_id=claim.unique_operation_id,
            idempotency_scope=claim.idempotency_scope,
            resource_id=claim.resource_id,
            resource_incarnation=claim.resource_incarnation,
            principal=claim.principal,
            delegated_authority_id=claim.delegated_authority_id,
            authority_domain=claim.authority_domain,
            provider_id=claim.provider_id,
            provider_version=claim.provider_version,
            authority_epoch=claim.authority_epoch,
            evidence_id=claim.evidence_id,
            trusted_issuer=claim.trusted_issuer,
            preservation_class=claim.preservation_class,
            consistency_boundary=claim.consistency_boundary,
            t_eval=claim.t_eval,
            authenticated_favorable_verdict=True,
            evidence_integrity_verified=True,
            t_valid_until=claim.t_valid_until,
            clock_skew_bound_sec=claim.clock_skew_bound_sec,
            requires_immediate_revocation=claim.requires_immediate_revocation,
            lease_non_revocable_contract=claim.lease_non_revocable_contract,
            is_historical_only=claim.is_historical_only,
            target_requires_current_validity=claim.target_requires_current_validity,
            state_dependencies=claim.state_dependencies,
            immutable_dependency_verified=claim.immutable_dependency_verified,
            predicate_kind=claim.predicate_kind,
            last_valid_index=claim.last_valid_index,
            commit_index=claim.commit_index,
            temporarily_false_before_last_valid=claim.temporarily_false_before_last_valid,
            invalidated_after_last_valid=claim.invalidated_after_last_valid,
            revalidation_state=claim.revalidation_state,
            revalidated_at_commit=claim.revalidated_at_commit,
            fenced_epoch_at_commit=(
                fenced_epoch_at_commit
                if fenced_epoch_at_commit is not None
                else claim.fenced_epoch_at_commit
            ),
            active_reservation_bound_op_id=claim.active_reservation_bound_op_id,
            reservation_id=claim.reservation_id,
            budget_id=claim.budget_id,
            accounting_epoch=claim.accounting_epoch,
            reserved_quantity=claim.reserved_quantity,
            target_version_checked_atomically=claim.target_version_checked_atomically,
            evidence_reusability=claim.evidence_reusability,
            single_use_protected_fencing=(
                single_use_protected_fencing
                if single_use_protected_fencing is not None
                else claim.single_use_protected_fencing
            ),
        )
        return VerifiedWitness(
            witness=cw,
            verified_issuer=claim.trusted_issuer,
            canonical_digest="sha256:" + hashlib.sha256(payload_bytes).hexdigest(),
            _seal=_VERIFICATION_SEAL,
        )


@dataclass(frozen=True)
class RuntimeWitnessValidationResult:
    admitted: bool
    reasons: tuple[str, ...]
    consumed_single_use_evidence: tuple[str, ...] = ()
    classification: str = "QUALIFIED_ADMISSION"  # or "QUALIFIED_REJECTED" | "ANALYSIS_ONLY_NON_QUALIFIED"
    single_use_profile: str | None = None


def _validate_witness_core(
    required_clauses: Sequence[str],
    witnesses: Sequence[CoverageWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str,
    commit_action_descriptor_version: str | None,
    commit_content_digest: str,
    commit_idempotency_scope: str | None,
    commit_principal: str,
    commit_delegated_authority_id: str | None,
    commit_authority_domain: str | None,
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    required_clause_rules: Mapping[str, str] | None,
    qualified_providers: Mapping[tuple[str, str], frozenset[str]] | None,
    trusted_issuers: frozenset[str] | None,
    revoked_epochs: set[int] | frozenset[int] | None,
    single_use_store: SingleUseStoreProtocol | None,
    used_single_use_evidence: set[str] | frozenset[str] | None,
    expected_reservations: Mapping[str, ExpectedReservation] | None,
    authority_source_authoritative: bool,
    min_authority_epoch: int | None,
    require_durable_single_use: bool,
    qualified_mode: bool,
    single_use_phase: str = "consume",  # "consume" | "reserve"
) -> RuntimeWitnessValidationResult:
    reasons: list[str] = []
    revoked = set(revoked_epochs or ())
    used_ev = set(used_single_use_evidence or ())

    # Fail-closed qualified configuration requirements
    if qualified_mode:
        if not trusted_issuers:
            reasons.append("MISSING_TRUSTED_ISSUERS_POLICY")
        if not qualified_providers:
            reasons.append("MISSING_QUALIFIED_PROVIDER_REGISTRY")
        if not authority_source_authoritative:
            reasons.append("STALE_OR_UNVERIFIED_AUTHORITY_SOURCE")
        if min_authority_epoch is not None and commit_authority_epoch < min_authority_epoch:
            reasons.append("AUTHORITY_EPOCH_ROLLBACK")
        if commit_authority_epoch in revoked:
            reasons.append("COMMIT_AUTHORITY_EPOCH_REVOKED")
        if not required_clauses:
            reasons.append("EMPTY_REQUIRED_CLAUSES")

    # Never silently overwrite duplicate witnesses via dictionary comprehension
    grouped: dict[str, list[CoverageWitness]] = {}
    for w in witnesses:
        grouped.setdefault(w.clause_id, []).append(w)

    single_use_to_acquire: list[CoverageWitness] = []

    for cid in required_clauses:
        candidates = grouped.get(cid, [])
        if not candidates:
            reasons.append(f"MISSING_WITNESS:{cid}")
            continue
        if len(candidates) > 1:
            reasons.append(f"CONFLICTING_DUPLICATE_WITNESS:{cid}")
            continue
        w = candidates[0]

        # Validate closed enums before evaluating preservation logic (no silent fallthrough)
        if w.predicate_kind not in VALID_PREDICATE_KINDS:
            reasons.append(f"UNKNOWN_PREDICATE_KIND:{cid}")
        if w.evidence_reusability not in VALID_EVIDENCE_REUSABILITY:
            reasons.append(f"UNKNOWN_EVIDENCE_REUSABILITY:{cid}")
        if w.revalidation_state not in VALID_REVALIDATION_STATES:
            reasons.append(f"UNKNOWN_REVALIDATION_STATE:{cid}")
        if w.preservation_class not in VALID_PRESERVATION_CLASSES:
            reasons.append(f"UNKNOWN_PRESERVATION_CLASS:{cid}")

        # C1: Full governed-operation, rule, scope, principal, delegation, resource, and msid binding
        if w.action_descriptor_id != commit_action_descriptor_id:
            reasons.append(f"ACTION_DESCRIPTOR_MISMATCH:{cid}")
        if (
            commit_action_descriptor_version is not None
            and w.action_descriptor_version != commit_action_descriptor_version
        ):
            reasons.append(f"ACTION_DESCRIPTOR_VERSION_MISMATCH:{cid}")
        if w.operation_content_digest != commit_content_digest:
            reasons.append(f"CONTENT_DIGEST_MISMATCH:{cid}")
        if w.unique_operation_id != commit_op_id:
            reasons.append(f"UNIQUE_OP_ID_MISMATCH:{cid}")
        if (
            commit_idempotency_scope is not None
            and w.idempotency_scope != commit_idempotency_scope
        ):
            reasons.append(f"IDEMPOTENCY_SCOPE_MISMATCH:{cid}")
        if w.principal != commit_principal:
            reasons.append(f"PRINCIPAL_MISMATCH:{cid}")
        if (
            commit_delegated_authority_id is not None
            and w.delegated_authority_id != commit_delegated_authority_id
        ):
            reasons.append(f"DELEGATED_AUTHORITY_MISMATCH:{cid}")
        if (
            commit_authority_domain is not None
            and w.authority_domain != commit_authority_domain
        ):
            reasons.append(f"AUTHORITY_DOMAIN_MISMATCH:{cid}")
        if (
            w.resource_id != commit_resource_id
            or w.resource_incarnation != commit_resource_incarnation
        ):
            reasons.append(f"RESOURCE_BINDING_MISMATCH:{cid}")
        if w.mandatory_semantic_id != commit_mandatory_semantic_id:
            reasons.append(f"MANDATORY_SEMANTIC_MISMATCH:{cid}")
        if required_clause_rules is not None:
            expected_rule = required_clause_rules.get(cid)
            if expected_rule is None:
                reasons.append(f"MISSING_REQUIRED_RULE_MAPPING:{cid}")
            elif w.rule_id != expected_rule:
                reasons.append(f"SOURCE_RULE_MISMATCH:{cid}")

        # C2: Qualified provider local soundness + integrity + authenticated favorable evaluation
        if not w.evidence_integrity_verified:
            reasons.append(f"EVIDENCE_INTEGRITY_FAILED:{cid}")
        if trusted_issuers is not None and w.trusted_issuer not in trusted_issuers:
            reasons.append(f"UNTRUSTED_ISSUER:{cid}")
        if qualified_providers is not None:
            prov_clauses = qualified_providers.get((w.provider_id, w.provider_version))
            if prov_clauses is None or (cid not in prov_clauses and "*" not in prov_clauses):
                reasons.append(f"UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:{cid}")
        if not w.authenticated_favorable_verdict:
            reasons.append(f"UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:{cid}")

        # Single-use evidence checks
        if w.evidence_reusability == "SINGLE_USE":
            if w.is_historical_only:
                reasons.append(f"HISTORICAL_RECEIPT_MARKED_SINGLE_USE:{cid}")
            if not w.single_use_protected_fencing:
                reasons.append(f"SINGLE_USE_EVIDENCE_UNFENCED:{cid}")
            if qualified_mode and single_use_store is None:
                reasons.append(f"MISSING_SINGLE_USE_STORE:{cid}")
            if (
                qualified_mode
                and require_durable_single_use
                and single_use_store is not None
                and single_use_store.durability_profile != "DURABLE_SINGLE_HOST"
            ):
                reasons.append(f"NON_DURABLE_SINGLE_USE_STORE:{cid}")
            if w.evidence_id in used_ev:
                reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")
            if single_use_store is not None:
                ev_state, ev_owner = single_use_store.status_of(w.evidence_id)
                if ev_state == "CONSUMED":
                    reasons.append(f"SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:{cid}")
                elif ev_state == "RESERVED_FOR_OPERATION" and ev_owner != commit_op_id:
                    reasons.append(f"SINGLE_USE_EVIDENCE_RESERVED_BY_OTHER:{cid}")
            single_use_to_acquire.append(w)
        elif w.evidence_reusability == "REUSABLE" and w.evidence_id in used_ev:
            reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")

        # Suffix-induction and revalidation checks
        if w.last_valid_index < 0 or w.commit_index < 0 or w.last_valid_index > w.commit_index:
            reasons.append(f"INVALID_VALIDATION_INDEX:{cid}")
        if w.t_eval > t_eff:
            reasons.append(f"FUTURE_WITNESS_EVAL:{cid}")

        if (
            w.predicate_kind == "continuous_invariant"
            and w.temporarily_false_before_last_valid
        ):
            reasons.append(f"CONTINUOUS_INVARIANT_TEMPORARILY_VIOLATED:{cid}")

        if w.revalidation_state == "REQUESTED_INCOMPLETE":
            reasons.append(f"REVALIDATION_INCOMPLETE:{cid}")
        elif w.revalidation_state == "FAILED":
            reasons.append(f"REVALIDATION_FAILED:{cid}")
        elif (
            w.temporarily_false_before_last_valid
            and w.revalidation_state != "SUCCEEDED"
        ):
            reasons.append(f"REESTABLISHMENT_REQUIRES_SUCCESSFUL_REVALIDATION:{cid}")

        if w.invalidated_after_last_valid:
            reasons.append(f"INVALIDATED_AFTER_LAST_SUCCESSFUL_VALIDATION:{cid}")

        # C3: Concrete operational preservation-class proof obligations (Lemma 1 repaired)
        pc = w.preservation_class
        if pc not in VALID_PRESERVATION_CLASSES:
            continue

        if pc == "immutable_operation_binding":
            if w.state_dependencies:
                reasons.append(f"IMMUTABLE_CLAUSE_HAS_MUTABLE_DEPS:{cid}")
            if not w.immutable_dependency_verified:
                reasons.append(f"IMMUTABLE_DEPENDENCY_UNVERIFIED:{cid}")

        elif pc == "monotonic_historical_evidence":
            if w.target_requires_current_validity:
                reasons.append(f"HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:{cid}")
            if not w.is_historical_only:
                reasons.append(f"NON_HISTORICAL_CLAIM_IN_MONOTONIC_CLASS:{cid}")

        elif pc == "non_revocable_lease":
            if w.requires_immediate_revocation:
                reasons.append(f"LEASE_USED_WHERE_IMMEDIATE_REVOCATION_REQUIRED:{cid}")
            if not w.lease_non_revocable_contract:
                reasons.append(f"LEASE_MISSING_NON_REVOCABLE_CONTRACT:{cid}")
            if (
                not isinstance(w.clock_skew_bound_sec, (int, float))
                or isinstance(w.clock_skew_bound_sec, bool)
                or not math.isfinite(w.clock_skew_bound_sec)
                or w.clock_skew_bound_sec < 0.0
            ):
                reasons.append(f"INVALID_CLOCK_SKEW_BOUND:{cid}")
            elif w.t_valid_until is None:
                reasons.append(f"LEASE_MISSING_EXPIRY:{cid}")
            else:
                skew = timedelta(seconds=float(w.clock_skew_bound_sec))
                if w.t_valid_until < w.t_eval:
                    reasons.append(f"LEASE_INVALID_INTERVAL:{cid}")
                elif t_eff > w.t_valid_until - skew:
                    reasons.append(f"LEASE_EXPIRED_WITH_SKEW:{cid}")

        elif pc == "revocable_authority":
            if w.authority_epoch in revoked:
                reasons.append(f"AUTHORITY_REVOKED:{cid}")
            if min_authority_epoch is not None and w.authority_epoch < min_authority_epoch:
                reasons.append(f"AUTHORITY_EPOCH_ROLLBACK:{cid}")
            # Require alpha_validated == commit_authority_epoch in BOTH revalidated and fenced paths!
            if w.authority_epoch != commit_authority_epoch:
                reasons.append(f"VALIDATED_EPOCH_MISMATCH:{cid}")
            if w.revalidated_at_commit:
                if w.revalidation_state != "SUCCEEDED":
                    reasons.append(f"REVALIDATION_NOT_SUCCEEDED:{cid}")
                if w.last_valid_index != w.commit_index:
                    reasons.append(f"REVALIDATION_NOT_AT_COMMIT_INDEX:{cid}")
            else:
                # Corrected Class 4 fencing: alpha_validated == alpha_fence == alpha_commit
                if (
                    w.fenced_epoch_at_commit is None
                    or w.fenced_epoch_at_commit != commit_authority_epoch
                    or w.fenced_epoch_at_commit != w.authority_epoch
                ):
                    reasons.append(f"REVOCABLE_AUTHORITY_UNFENCED_AT_COMMIT:{cid}")

        elif pc == "coordinated_reservation":
            if w.active_reservation_bound_op_id != commit_op_id:
                reasons.append(f"RESERVATION_NOT_BOUND_TO_UNIQUE_OP:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"INCOMPATIBLE_RESERVATION_BOUNDARY:{cid}")
            if expected_reservations is not None and cid in expected_reservations:
                exp = expected_reservations[cid]
                if exp.reservation_id is not None and w.reservation_id != exp.reservation_id:
                    reasons.append(f"RESERVATION_ID_MISMATCH:{cid}")
                if w.budget_id != exp.budget_id:
                    reasons.append(f"RESERVATION_BUDGET_MISMATCH:{cid}")
                if w.accounting_epoch != exp.accounting_epoch:
                    reasons.append(f"RESERVATION_ACCOUNTING_EPOCH_MISMATCH:{cid}")
                if w.reserved_quantity is None or w.reserved_quantity < exp.required_quantity:
                    reasons.append(f"RESERVATION_QUANTITY_INSUFFICIENT:{cid}")
            elif qualified_mode and w.reserved_quantity is not None and w.reserved_quantity <= 0:
                reasons.append(f"RESERVATION_QUANTITY_INSUFFICIENT:{cid}")

        elif pc == "admission_time_revalidation":
            if not w.revalidated_at_commit or w.revalidation_state != "SUCCEEDED":
                reasons.append(f"NOT_REVALIDATED_AT_ADMISSION:{cid}")
            if w.last_valid_index != w.commit_index:
                reasons.append(f"REVALIDATION_NOT_AT_COMMIT_INDEX:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"REVALIDATION_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        elif pc == "atomic_target_predicate":
            if not w.target_version_checked_atomically:
                reasons.append(f"NON_ATOMIC_TARGET_CHECK:{cid}")
            if w.last_valid_index != w.commit_index:
                reasons.append(f"TARGET_CHECK_NOT_AT_COMMIT_INDEX:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        # C4: Joint consistency boundary compatibility for all stateful clauses
        if pc not in ("immutable_operation_binding", "monotonic_historical_evidence"):
            if w.consistency_boundary != commit_boundary:
                tag = f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}"
                if tag not in reasons:
                    reasons.append(tag)

    profile_name = single_use_store.durability_profile if single_use_store is not None else None

    if not qualified_mode:
        out_reasons = tuple(sorted(set([*reasons, "NON_QUALIFIED_ANALYSIS_MODE"])))
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=out_reasons,
            classification="ANALYSIS_ONLY_NON_QUALIFIED",
            single_use_profile=profile_name,
        )

    if reasons:
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=tuple(sorted(set(reasons))),
            classification="QUALIFIED_REJECTED",
            single_use_profile=profile_name,
        )

    # All-or-nothing transactional acquisition of all required single-use evidence items
    consumed: tuple[str, ...] = ()
    if single_use_to_acquire:
        assert single_use_store is not None
        ev_ids = tuple(w.evidence_id for w in single_use_to_acquire)
        if single_use_phase == "reserve":
            ok, conflicts = single_use_store.reserve_all(ev_ids, commit_op_id)
        else:
            ok, conflicts = single_use_store.consume_all(ev_ids, commit_op_id)
        if not ok:
            conflict_set = set(conflicts)
            race_reasons = sorted(
                {
                    f"SINGLE_USE_EVIDENCE_RACE_LOST:{w.clause_id}"
                    for w in single_use_to_acquire
                    if w.evidence_id in conflict_set
                }
            )
            return RuntimeWitnessValidationResult(
                admitted=False,
                reasons=tuple(race_reasons),
                consumed_single_use_evidence=(),
                classification="QUALIFIED_REJECTED",
                single_use_profile=profile_name,
            )
        consumed = tuple(dict.fromkeys(ev_ids))

    return RuntimeWitnessValidationResult(
        admitted=True,
        reasons=(),
        consumed_single_use_evidence=consumed,
        classification="QUALIFIED_ADMISSION",
        single_use_profile=profile_name,
    )


def admit_verified_witnesses(
    required_clause_rules: Mapping[str, str],
    verified_witnesses: Sequence[VerifiedWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str,
    commit_action_descriptor_version: str = "1.0",
    commit_content_digest: str,
    commit_idempotency_scope: str,
    commit_principal: str,
    commit_delegated_authority_id: str,
    commit_authority_domain: str = "default",
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    qualified_providers: Mapping[tuple[str, str], frozenset[str]],
    trusted_issuers: frozenset[str],
    revoked_epochs: set[int] | frozenset[int] | None = None,
    single_use_store: SingleUseStoreProtocol | None = None,
    used_single_use_evidence: set[str] | frozenset[str] | None = None,
    expected_reservations: Mapping[str, ExpectedReservation] | None = None,
    authority_source_authoritative: bool = True,
    min_authority_epoch: int | None = None,
    require_durable_single_use: bool = False,
    single_use_phase: str = "consume",
) -> RuntimeWitnessValidationResult:
    """Layer 3: Strict qualified runtime admission accepting ONLY sealed VerifiedWitness records."""
    unsealed = [
        f"UNVERIFIED_OR_FORGED_WITNESS:{vw.witness.clause_id}"
        for vw in verified_witnesses
        if not isinstance(vw, VerifiedWitness) or not vw.is_sealed
    ]
    if unsealed:
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=tuple(sorted(set(unsealed))),
            classification="QUALIFIED_REJECTED",
            single_use_profile=(
                single_use_store.durability_profile if single_use_store is not None else None
            ),
        )
    if not required_clause_rules:
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=("MISSING_REQUIRED_CLAUSE_RULE_MAPPING",),
            classification="QUALIFIED_REJECTED",
            single_use_profile=(
                single_use_store.durability_profile if single_use_store is not None else None
            ),
        )
    return _validate_witness_core(
        required_clauses=list(required_clause_rules.keys()),
        witnesses=[vw.witness for vw in verified_witnesses],
        commit_op_id=commit_op_id,
        commit_action_descriptor_id=commit_action_descriptor_id,
        commit_action_descriptor_version=commit_action_descriptor_version,
        commit_content_digest=commit_content_digest,
        commit_idempotency_scope=commit_idempotency_scope,
        commit_principal=commit_principal,
        commit_delegated_authority_id=commit_delegated_authority_id,
        commit_authority_domain=commit_authority_domain,
        commit_resource_id=commit_resource_id,
        commit_resource_incarnation=commit_resource_incarnation,
        commit_mandatory_semantic_id=commit_mandatory_semantic_id,
        commit_authority_epoch=commit_authority_epoch,
        commit_boundary=commit_boundary,
        t_eff=t_eff,
        required_clause_rules=required_clause_rules,
        qualified_providers=qualified_providers,
        trusted_issuers=trusted_issuers,
        revoked_epochs=revoked_epochs,
        single_use_store=single_use_store,
        used_single_use_evidence=used_single_use_evidence,
        expected_reservations=expected_reservations,
        authority_source_authoritative=authority_source_authoritative,
        min_authority_epoch=min_authority_epoch,
        require_durable_single_use=require_durable_single_use,
        qualified_mode=True,
        single_use_phase=single_use_phase,
    )


def validate_runtime_witnesses(
    required_clauses: Sequence[str],
    witnesses: Sequence[CoverageWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str = "act-restart",
    commit_action_descriptor_version: str | None = None,
    commit_content_digest: str,
    commit_idempotency_scope: str | None = None,
    commit_principal: str = "sre-agent",
    commit_delegated_authority_id: str | None = None,
    commit_authority_domain: str | None = None,
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    required_clause_rules: Mapping[str, str] | None = None,
    qualified_providers: Mapping[tuple[str, str], frozenset[str]] | None = None,
    trusted_issuers: frozenset[str] | None = None,
    revoked_epochs: set[int] | frozenset[int] | None = None,
    single_use_store: SingleUseStoreProtocol | None = None,
    used_single_use_evidence: set[str] | frozenset[str] | None = None,
    expected_reservations: Mapping[str, ExpectedReservation] | None = None,
    authority_source_authoritative: bool = True,
    min_authority_epoch: int | None = None,
    require_durable_single_use: bool = False,
    qualified_mode: bool = True,
    single_use_phase: str = "consume",
) -> RuntimeWitnessValidationResult:
    """Commit-time ValidateRuntimeWitnesses(operation, witnesses, commit_context).

    Defaults to fail-closed qualified_mode=True: missing trusted_issuers,
    missing qualified_providers, unverified authority source, missing single-use
    store for single-use witnesses, duplicate witnesses, unknown enum values, or
    obsolete validated epochs (alpha_validated != alpha_fence != alpha_commit)
    all fail closed.

    For cryptographic trust-boundary enforcement over serialized external claims,
    use TrustedWitnessVerifier.verify() followed by admit_verified_witnesses().
    """
    return _validate_witness_core(
        required_clauses=required_clauses,
        witnesses=witnesses,
        commit_op_id=commit_op_id,
        commit_action_descriptor_id=commit_action_descriptor_id,
        commit_action_descriptor_version=commit_action_descriptor_version,
        commit_content_digest=commit_content_digest,
        commit_idempotency_scope=commit_idempotency_scope,
        commit_principal=commit_principal,
        commit_delegated_authority_id=commit_delegated_authority_id,
        commit_authority_domain=commit_authority_domain,
        commit_resource_id=commit_resource_id,
        commit_resource_incarnation=commit_resource_incarnation,
        commit_mandatory_semantic_id=commit_mandatory_semantic_id,
        commit_authority_epoch=commit_authority_epoch,
        commit_boundary=commit_boundary,
        t_eff=t_eff,
        required_clause_rules=required_clause_rules,
        qualified_providers=qualified_providers,
        trusted_issuers=trusted_issuers,
        revoked_epochs=revoked_epochs,
        single_use_store=single_use_store,
        used_single_use_evidence=used_single_use_evidence,
        expected_reservations=expected_reservations,
        authority_source_authoritative=authority_source_authoritative,
        min_authority_epoch=min_authority_epoch,
        require_durable_single_use=require_durable_single_use,
        qualified_mode=qualified_mode,
        single_use_phase=single_use_phase,
    )


def analyze_witnesses_structural(
    required_clauses: Sequence[str],
    witnesses: Sequence[CoverageWitness],
    *,
    commit_op_id: str,
    commit_content_digest: str,
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    commit_action_descriptor_id: str = "act-restart",
    commit_principal: str = "sre-agent",
    required_clause_rules: Mapping[str, str] | None = None,
    qualified_providers: Mapping[tuple[str, str], frozenset[str]] | None = None,
    trusted_issuers: frozenset[str] | None = None,
    revoked_epochs: set[int] | frozenset[int] | None = None,
) -> RuntimeWitnessValidationResult:
    """Non-qualified structural analysis helper.

    Allows inspecting witness structural compatibility without live registries,
    but NEVER returns admitted=True for protected execution admission.
    """
    return _validate_witness_core(
        required_clauses=required_clauses,
        witnesses=witnesses,
        commit_op_id=commit_op_id,
        commit_action_descriptor_id=commit_action_descriptor_id,
        commit_action_descriptor_version=None,
        commit_content_digest=commit_content_digest,
        commit_idempotency_scope=None,
        commit_principal=commit_principal,
        commit_delegated_authority_id=None,
        commit_authority_domain=None,
        commit_resource_id=commit_resource_id,
        commit_resource_incarnation=commit_resource_incarnation,
        commit_mandatory_semantic_id=commit_mandatory_semantic_id,
        commit_authority_epoch=commit_authority_epoch,
        commit_boundary=commit_boundary,
        t_eff=t_eff,
        required_clause_rules=required_clause_rules,
        qualified_providers=qualified_providers,
        trusted_issuers=trusted_issuers,
        revoked_epochs=revoked_epochs,
        single_use_store=None,
        used_single_use_evidence=None,
        expected_reservations=None,
        authority_source_authoritative=False,
        min_authority_epoch=None,
        require_durable_single_use=False,
        qualified_mode=False,
    )
