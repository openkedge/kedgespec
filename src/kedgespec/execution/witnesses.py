"""Commit-time runtime witness validation (Procedure 1b) and atomic single-use fencing."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..compiler.coverage import VALID_PRESERVATION_CLASSES


class SingleUseEvidenceStore:
    """Thread-safe atomic single-use evidence fence inside a consistency boundary."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._consumed_by: dict[str, str] = {}

    def atomic_consume(self, evidence_id: str, op_id: str) -> bool:
        """Atomically claim evidence_id for op_id; return False if already claimed."""
        with self._lock:
            if evidence_id in self._consumed_by:
                return False
            self._consumed_by[evidence_id] = op_id
            return True

    def consumed_by(self, evidence_id: str) -> str | None:
        with self._lock:
            return self._consumed_by.get(evidence_id)


@dataclass(frozen=True)
class CoverageWitness:
    """Fourteen-field operational coverage witness with suffix-revalidation metadata."""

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
    authority_epoch: int
    evidence_id: str
    trusted_issuer: str
    preservation_class: str
    consistency_boundary: str
    t_eval: datetime
    # C2 local clause soundness and integrity fields
    authenticated_favorable_verdict: bool = True
    evidence_integrity_verified: bool = True
    delegated_authority_id: str = "M1"
    # Temporal / preservation contract fields
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    # Suffix preservation & revalidation fields (C3)
    predicate_kind: str = "boundary_predicate"  # or "continuous_invariant"
    last_valid_index: int = 0
    commit_index: int = 1
    temporarily_false_before_last_valid: bool = False
    invalidated_after_last_valid: bool = False
    revalidation_state: str = "NOT_NEEDED"  # NOT_NEEDED | SUCCEEDED | REQUESTED_INCOMPLETE | FAILED
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    target_version_checked_atomically: bool = False
    # Single-use vs reusable authority distinction
    evidence_reusability: str = "REUSABLE"  # REUSABLE | SINGLE_USE
    single_use_protected_fencing: bool = True


@dataclass(frozen=True)
class RuntimeWitnessValidationResult:
    admitted: bool
    reasons: tuple[str, ...]
    consumed_single_use_evidence: tuple[str, ...] = ()


def validate_runtime_witnesses(
    required_clauses: list[str],
    witnesses: list[CoverageWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str = "act-restart",
    commit_content_digest: str,
    commit_principal: str = "sre-agent",
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    qualified_providers: dict[tuple[str, str], frozenset[str]] | None = None,
    trusted_issuers: frozenset[str] | None = None,
    revoked_epochs: set[int] | None = None,
    single_use_store: SingleUseEvidenceStore | None = None,
    used_single_use_evidence: set[str] | None = None,
) -> RuntimeWitnessValidationResult:
    """Commit-time ValidateRuntimeWitnesses(operation, witnesses, commit_context).

    Enforces C1 unique operation/governance binding, C2 qualified local clause
    soundness and authenticated favorable evaluation, C3 suffix preservation from
    last successful validation l_k through commitment boundary n, atomic single-use
    evidence fencing, and C4 joint consistency-boundary compatibility.
    """
    revoked = revoked_epochs or set()
    used_ev = used_single_use_evidence or set()
    reasons: list[str] = []
    by_clause = {w.clause_id: w for w in witnesses}
    single_use_to_consume: list[CoverageWitness] = []

    for cid in required_clauses:
        if cid not in by_clause:
            reasons.append(f"MISSING_WITNESS:{cid}")
            continue
        w = by_clause[cid]

        # C1: Exact governed-operation, action, principal, resource, and composite msid binding
        if w.action_descriptor_id != commit_action_descriptor_id:
            reasons.append(f"ACTION_DESCRIPTOR_MISMATCH:{cid}")
        if w.operation_content_digest != commit_content_digest:
            reasons.append(f"CONTENT_DIGEST_MISMATCH:{cid}")
        if w.unique_operation_id != commit_op_id:
            reasons.append(f"UNIQUE_OP_ID_MISMATCH:{cid}")
        if w.principal != commit_principal:
            reasons.append(f"PRINCIPAL_MISMATCH:{cid}")
        if (
            w.resource_id != commit_resource_id
            or w.resource_incarnation != commit_resource_incarnation
        ):
            reasons.append(f"RESOURCE_BINDING_MISMATCH:{cid}")
        if w.mandatory_semantic_id != commit_mandatory_semantic_id:
            reasons.append(f"MANDATORY_SEMANTIC_MISMATCH:{cid}")

        # C2: Qualified provider local soundness + integrity + authenticated favorable evaluation
        if not w.evidence_integrity_verified:
            reasons.append(f"EVIDENCE_INTEGRITY_FAILED:{cid}")
        if trusted_issuers is not None and w.trusted_issuer not in trusted_issuers:
            reasons.append(f"UNTRUSTED_ISSUER:{cid}")
        if qualified_providers is not None:
            prov_clauses = qualified_providers.get((w.provider_id, w.provider_version))
            if prov_clauses is None or (
                cid not in prov_clauses and "*" not in prov_clauses
            ):
                reasons.append(f"UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:{cid}")
        if not w.authenticated_favorable_verdict:
            reasons.append(f"UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:{cid}")

        # Single-use evidence pre-check
        if w.evidence_reusability == "SINGLE_USE":
            if not w.single_use_protected_fencing:
                reasons.append(f"SINGLE_USE_EVIDENCE_UNFENCED:{cid}")
            if w.evidence_id in used_ev:
                reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")
            if (
                single_use_store is not None
                and single_use_store.consumed_by(w.evidence_id) is not None
            ):
                reasons.append(f"SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:{cid}")
            single_use_to_consume.append(w)
        elif w.evidence_id in used_ev:
            reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")

        # Suffix-induction and revalidation checks
        if w.last_valid_index > w.commit_index:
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

        # C3: Operational preservation class proof obligations
        if w.preservation_class not in VALID_PRESERVATION_CLASSES:
            reasons.append(f"UNKNOWN_PRESERVATION_CLASS:{cid}")
            continue

        pc = w.preservation_class
        if pc == "immutable_operation_binding":
            if w.state_dependencies:
                reasons.append(f"IMMUTABLE_CLAUSE_HAS_MUTABLE_DEPS:{cid}")
        elif pc == "monotonic_historical_evidence":
            if w.target_requires_current_validity and w.is_historical_only:
                reasons.append(f"HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:{cid}")
        elif pc == "non_revocable_lease":
            if w.requires_immediate_revocation:
                reasons.append(f"LEASE_USED_WHERE_IMMEDIATE_REVOCATION_REQUIRED:{cid}")
            if w.t_valid_until is None:
                reasons.append(f"LEASE_MISSING_EXPIRY:{cid}")
            else:
                skew = timedelta(seconds=w.clock_skew_bound_sec)
                if t_eff > w.t_valid_until - skew:
                    reasons.append(f"LEASE_EXPIRED_WITH_SKEW:{cid}")
        elif pc == "revocable_authority":
            if w.authority_epoch in revoked:
                reasons.append(f"AUTHORITY_REVOKED:{cid}")
            if (
                not w.revalidated_at_commit
                and w.fenced_epoch_at_commit != commit_authority_epoch
            ):
                reasons.append(f"REVOCABLE_AUTHORITY_UNFENCED_AT_COMMIT:{cid}")
        elif pc == "coordinated_reservation":
            if w.active_reservation_bound_op_id != commit_op_id:
                reasons.append(f"RESERVATION_NOT_BOUND_TO_UNIQUE_OP:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"INCOMPATIBLE_RESERVATION_BOUNDARY:{cid}")
        elif pc == "admission_time_revalidation":
            if not w.revalidated_at_commit or w.revalidation_state in (
                "REQUESTED_INCOMPLETE",
                "FAILED",
            ):
                reasons.append(f"NOT_REVALIDATED_AT_ADMISSION:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"REVALIDATION_OUTSIDE_COMMIT_BOUNDARY:{cid}")
        elif pc == "atomic_target_predicate":
            if not w.target_version_checked_atomically:
                reasons.append(f"NON_ATOMIC_TARGET_CHECK:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        # C4: Joint consistency boundary compatibility for stateful clauses
        if pc not in ("immutable_operation_binding", "monotonic_historical_evidence"):
            if w.consistency_boundary != commit_boundary:
                tag = f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}"
                if tag not in reasons:
                    reasons.append(tag)

    if reasons:
        return RuntimeWitnessValidationResult(
            admitted=False, reasons=tuple(sorted(set(reasons)))
        )

    consumed: list[str] = []
    if single_use_store is not None and single_use_to_consume:
        for w in single_use_to_consume:
            if not single_use_store.atomic_consume(w.evidence_id, commit_op_id):
                reasons.append(f"SINGLE_USE_EVIDENCE_RACE_LOST:{w.clause_id}")
            else:
                consumed.append(w.evidence_id)
        if reasons:
            return RuntimeWitnessValidationResult(
                admitted=False,
                reasons=tuple(sorted(set(reasons))),
                consumed_single_use_evidence=tuple(consumed),
            )

    return RuntimeWitnessValidationResult(
        admitted=True,
        reasons=(),
        consumed_single_use_evidence=tuple(consumed),
    )
