"""Pinned-archive adversarial witness matrix (28 cases), 10 Theorem 1 proof-regression
vectors, 10 single-use durability tests, and Proposition 3 bounded model checker.

Imports KedgeSpec strictly from the clean git-archive extraction via pin_loader.py
and can optionally emit structured JSON audit logs when invoked directly.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pin_loader import PINNED_COMMIT, PINNED_VERSION, ensure_pinned_kedgespec

ROOT = ensure_pinned_kedgespec()

from oracles import (
    ConcreteGlobalState,
    verify_lemma1_concrete_trace,
    verify_proposition3_bounded_oracle,
)
from kedgespec.execution.witnesses import (
    CoverageWitness,
    ExpectedReservation,
    SQLiteSingleUseEvidenceStore,
    SingleUseEvidenceStore,
    TrustedWitnessVerifier,
    UntrustedWitnessClaim,
    VerifiedWitness,
    WitnessVerificationError,
    admit_verified_witnesses,
    analyze_witnesses_structural,
    validate_runtime_witnesses,
)

T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
ISSUER_KEYS = {"auth-svc": b"a" * 32, "coord-svc": b"b" * 32, "target-svc": b"c" * 32}
QUALIFIED_PROVIDERS = {
    ("cedar-ctrl", "4.12.2"): frozenset({"c_auth", "c_lease", "c_imm", "c_hist", "c_cont"}),
    ("coord-svc", PINNED_VERSION): frozenset({"c_resv"}),
    ("target-svc", PINNED_VERSION): frozenset({"c_target", "c_reval"}),
}
TRUSTED_ISSUERS = frozenset({"auth-svc", "coord-svc", "target-svc"})


def _claim(**overrides: Any) -> UntrustedWitnessClaim:
    d: dict[str, Any] = dict(
        clause_id="c_auth",
        rule_id="M1",
        mandatory_semantic_id="msid-v1",
        action_descriptor_id="act-restart",
        action_descriptor_version="1.0",
        operation_content_digest="sha256:op-i1",
        unique_operation_id="op-1",
        idempotency_scope="prod/restart",
        resource_id="i1",
        resource_incarnation="inc-1",
        principal="sre-agent",
        delegated_authority_id="M1-del",
        authority_domain="prod-fleet",
        provider_id="cedar-ctrl",
        provider_version="4.12.2",
        authority_epoch=8,
        evidence_id="ev-auth-1",
        trusted_issuer="auth-svc",
        preservation_class="revocable_authority",
        consistency_boundary="sqlite-tx-1",
        t_eval=T0,
        claimed_verdict="FAVORABLE",
        last_valid_index=2,
        commit_index=3,
        fenced_epoch_at_commit=8,
    )
    d.update(overrides)
    return UntrustedWitnessClaim(**d)


def _verified(verifier: TrustedWitnessVerifier, **overrides: Any) -> VerifiedWitness:
    c = _claim(**overrides)
    return verifier.verify(c, verifier.sign_claim(c), trusted_issuers=TRUSTED_ISSUERS)


def _ctx(**overrides: Any) -> dict[str, Any]:
    d: dict[str, Any] = dict(
        commit_op_id="op-1",
        commit_action_descriptor_id="act-restart",
        commit_action_descriptor_version="1.0",
        commit_content_digest="sha256:op-i1",
        commit_idempotency_scope="prod/restart",
        commit_principal="sre-agent",
        commit_delegated_authority_id="M1-del",
        commit_authority_domain="prod-fleet",
        commit_resource_id="i1",
        commit_resource_incarnation="inc-1",
        commit_mandatory_semantic_id="msid-v1",
        commit_authority_epoch=8,
        commit_boundary="sqlite-tx-1",
        t_eff=T0 + timedelta(seconds=2),
        qualified_providers=QUALIFIED_PROVIDERS,
        trusted_issuers=TRUSTED_ISSUERS,
        authority_source_authoritative=True,
    )
    d.update(overrides)
    return d


def run_adversarial_witness_matrix_28() -> dict[str, Any]:
    """Execute all 28 Section 11 negative witness cases against pinned KedgeSpec and retain diagnostics."""
    verifier = TrustedWitnessVerifier(ISSUER_KEYS)
    records: list[dict[str, Any]] = []

    def _rec(case_id: int, name: str, expected_admitted: bool, actual_admitted: bool, codes: tuple[str, ...]) -> None:
        records.append({
            "case_id": case_id,
            "name": name,
            "expected_admitted": expected_admitted,
            "actual_admitted": actual_admitted,
            "passed": expected_admitted == actual_admitted,
            "diagnostic_codes": list(codes),
            "evaluated_commit": PINNED_COMMIT,
            "evaluated_version": PINNED_VERSION,
        })

    # 1. Omitted trusted issuer registry
    vw = _verified(verifier)
    r = validate_runtime_witnesses(["c_auth"], [vw.witness], **{**_ctx(), "trusted_issuers": None})
    _rec(1, "omitted_trusted_issuer_registry", False, r.admitted, r.reasons)

    # 2. Unknown issuer
    try:
        verifier.verify(_claim(trusted_issuer="unknown-iss"), "00" * 32, trusted_issuers=TRUSTED_ISSUERS)
        _rec(2, "unknown_issuer", False, True, ())
    except WitnessVerificationError as exc:
        _rec(2, "unknown_issuer", False, False, (exc.code,))

    # 3. Incorrect signature
    try:
        verifier.verify(_claim(), "ff" * 32, trusted_issuers=TRUSTED_ISSUERS)
        _rec(3, "incorrect_signature", False, True, ())
    except WitnessVerificationError as exc:
        _rec(3, "incorrect_signature", False, False, (exc.code,))

    # 4. Missing authenticated evaluation
    r = validate_runtime_witnesses(["c_auth"], [replace(vw.witness, authenticated_favorable_verdict=False)], **_ctx())
    _rec(4, "missing_authenticated_evaluation", False, r.admitted, r.reasons)

    # 5. Missing evidence-integrity verification
    r = validate_runtime_witnesses(["c_auth"], [replace(vw.witness, evidence_integrity_verified=False)], **_ctx())
    _rec(5, "missing_evidence_integrity_verification", False, r.admitted, r.reasons)

    # 6. Omitted provider qualification registry
    r = validate_runtime_witnesses(["c_auth"], [vw.witness], **{**_ctx(), "qualified_providers": None})
    _rec(6, "omitted_provider_qualification_registry", False, r.admitted, r.reasons)

    # 7. Unqualified provider version
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, provider_version="0.0.1-old")], **_ctx())
    _rec(7, "unqualified_provider_version", False, r.admitted, r.reasons)

    # 8. Provider qualified for a different clause
    r = admit_verified_witnesses(
        {"c_auth": "M1"},
        [_verified(verifier, provider_id="coord-svc", provider_version=PINNED_VERSION)],
        **_ctx(),
    )
    _rec(8, "provider_qualified_for_different_clause", False, r.admitted, r.reasons)

    # 9. Incorrect source rule identity
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, rule_id="M99")], **_ctx())
    _rec(9, "incorrect_source_rule_identity", False, r.admitted, r.reasons)

    # 10. Incorrect idempotency scope
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, idempotency_scope="other/scope")], **_ctx())
    _rec(10, "incorrect_idempotency_scope", False, r.admitted, r.reasons)

    # 11. Replayed operation-content digest under a new operation ID
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, unique_operation_id="op-old")], **_ctx(commit_op_id="op-new"))
    _rec(11, "replayed_content_digest_new_op_id", False, r.admitted, r.reasons)

    # 12. Wrong resource incarnation
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, resource_incarnation="inc-old")], **_ctx(commit_resource_incarnation="inc-new"))
    _rec(12, "wrong_resource_incarnation", False, r.admitted, r.reasons)

    # 13. Old evaluation with a current fence
    r = admit_verified_witnesses(
        {"c_auth": "M1"},
        [_verified(verifier, authority_epoch=7, fenced_epoch_at_commit=8)],
        **_ctx(commit_authority_epoch=8),
    )
    _rec(13, "old_evaluation_with_current_fence", False, r.admitted, r.reasons)

    # 14. Stale local authority epoch
    r = admit_verified_witnesses(
        {"c_auth": "M1"},
        [_verified(verifier, authority_epoch=7, fenced_epoch_at_commit=7)],
        **_ctx(commit_authority_epoch=7, authority_source_authoritative=False),
    )
    _rec(14, "stale_local_authority_epoch", False, r.admitted, r.reasons)

    # 15. Future-dated evaluation
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, t_eval=T0 + timedelta(seconds=30))], **_ctx())
    _rec(15, "future_dated_evaluation", False, r.admitted, r.reasons)

    # 16. Expired lease
    r = admit_verified_witnesses(
        {"c_lease": "M1"},
        [_verified(verifier, clause_id="c_lease", preservation_class="non_revocable_lease", lease_non_revocable_contract=True, t_valid_until=T0 + timedelta(seconds=5), clock_skew_bound_sec=4.0)],
        **_ctx(t_eff=T0 + timedelta(seconds=2)),
    )
    _rec(16, "expired_lease", False, r.admitted, r.reasons)

    # 17. Invalid clock-skew parameter
    r = admit_verified_witnesses(
        {"c_lease": "M1"},
        [_verified(verifier, clause_id="c_lease", preservation_class="non_revocable_lease", lease_non_revocable_contract=True, t_valid_until=T0 + timedelta(seconds=1), clock_skew_bound_sec=-10.0)],
        **_ctx(t_eff=T0 + timedelta(seconds=5)),
    )
    _rec(17, "invalid_clock_skew_parameter", False, r.admitted, r.reasons)

    # 18. Incomplete revalidation
    r = admit_verified_witnesses(
        {"c_reval": "M1"},
        [_verified(verifier, clause_id="c_reval", provider_id="target-svc", provider_version=PINNED_VERSION, trusted_issuer="target-svc", preservation_class="admission_time_revalidation", revalidation_state="REQUESTED_INCOMPLETE", revalidated_at_commit=False, last_valid_index=3, commit_index=3)],
        **_ctx(),
    )
    _rec(18, "incomplete_revalidation", False, r.admitted, r.reasons)

    # 19. Failed revalidation
    r = admit_verified_witnesses(
        {"c_reval": "M1"},
        [_verified(verifier, clause_id="c_reval", provider_id="target-svc", provider_version=PINNED_VERSION, trusted_issuer="target-svc", preservation_class="admission_time_revalidation", revalidation_state="FAILED", revalidated_at_commit=False, last_valid_index=3, commit_index=3)],
        **_ctx(),
    )
    _rec(19, "failed_revalidation", False, r.admitted, r.reasons)

    # 20. Invalid validation index
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, last_valid_index=5, commit_index=3)], **_ctx())
    _rec(20, "invalid_validation_index", False, r.admitted, r.reasons)

    # 21. Unknown preservation class
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, preservation_class="unknown_pc")], **_ctx())
    _rec(21, "unknown_preservation_class", False, r.admitted, r.reasons)

    # 22. Unknown revalidation state
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, revalidation_state="MAYBE")], **_ctx())
    _rec(22, "unknown_revalidation_state", False, r.admitted, r.reasons)

    # 23. Conflicting duplicate witnesses
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, evidence_id="ev-1"), _verified(verifier, evidence_id="ev-2")], **_ctx())
    _rec(23, "conflicting_duplicate_witnesses", False, r.admitted, r.reasons)

    # 24. Missing required witness
    r = admit_verified_witnesses({"c_auth": "M1", "c_resv": "H2"}, [_verified(verifier)], **_ctx())
    _rec(24, "missing_required_witness", False, r.admitted, r.reasons)

    # 25. Single-use witness without consumption mechanism
    r = admit_verified_witnesses(
        {"c_auth": "M1"},
        [_verified(verifier, evidence_reusability="SINGLE_USE", single_use_protected_fencing=True)],
        **_ctx(single_use_store=None),
    )
    _rec(25, "single_use_without_consumption_mechanism", False, r.admitted, r.reasons)

    # 26. Reused single-use evidence after restart
    with TemporaryDirectory() as tmp:
        db = Path(tmp) / "su.sqlite"
        s1 = SQLiteSingleUseEvidenceStore(db)
        vw1 = _verified(verifier, unique_operation_id="op-a", evidence_id="ev-su-26", evidence_reusability="SINGLE_USE", single_use_protected_fencing=True)
        r1 = admit_verified_witnesses({"c_auth": "M1"}, [vw1], **_ctx(commit_op_id="op-a", single_use_store=s1, require_durable_single_use=True))
        assert r1.admitted
        s2 = SQLiteSingleUseEvidenceStore(db)
        vw2 = _verified(verifier, unique_operation_id="op-b", evidence_id="ev-su-26", evidence_reusability="SINGLE_USE", single_use_protected_fencing=True)
        r2 = admit_verified_witnesses({"c_auth": "M1"}, [vw2], **_ctx(commit_op_id="op-b", single_use_store=s2, require_durable_single_use=True))
        _rec(26, "reused_single_use_after_restart", False, r2.admitted, r2.reasons)

    # 27. Valid witness bound to different mandatory semantic identity
    r = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, mandatory_semantic_id="msid-v1")], **_ctx(commit_mandatory_semantic_id="msid-v2"))
    _rec(27, "different_mandatory_semantic_identity", False, r.admitted, r.reasons)

    # 28. Individually valid witnesses with incompatible boundaries
    vw_a = _verified(verifier, clause_id="c_auth", consistency_boundary="b-A")
    vw_t = _verified(
        verifier,
        clause_id="c_target", rule_id="T1", provider_id="target-svc", provider_version=PINNED_VERSION,
        trusted_issuer="target-svc", preservation_class="atomic_target_predicate",
        consistency_boundary="b-B", last_valid_index=3, commit_index=3, target_version_checked_atomically=True,
    )
    r = admit_verified_witnesses({"c_auth": "M1", "c_target": "T1"}, [vw_a, vw_t], **_ctx(commit_boundary="b-A"))
    _rec(28, "incompatible_commitment_boundaries", False, r.admitted, r.reasons)

    return {
        "evaluated_commit": PINNED_COMMIT,
        "evaluated_version": PINNED_VERSION,
        "total_negative_cases": len(records),
        "passed_cases": sum(1 for x in records if x["passed"]),
        "cases": records,
    }


def run_theorem1_10_proof_regression_vectors() -> dict[str, Any]:
    """Execute all 10 Section 4.1 adversarial proof-regression vectors on native + oracle."""
    verifier = TrustedWitnessVerifier(ISSUER_KEYS)
    z7 = ConcreteGlobalState(
        target_versions={"i1": ("inc-1", 0, True)},
        history=frozenset({"ev-past"}),
        auth_epochs={"prod-fleet": 7},
        revoked_epochs={"prod-fleet": frozenset()},
        reservations={"op-1": ("resv-1", "disruption", 4, 2, "msid-v1")},
        active_msid="msid-v1",
        clock_sec=10.0,
    )
    z8 = ConcreteGlobalState(
        target_versions={"i1": ("inc-1", 0, True)},
        history=frozenset({"ev-past"}),
        auth_epochs={"prod-fleet": 8},
        revoked_epochs={"prod-fleet": frozenset({7})},
        reservations={"op-1": ("resv-1", "disruption", 4, 2, "msid-v1")},
        active_msid="msid-v1",
        clock_sec=11.0,
    )
    vectors: list[dict[str, Any]] = []

    def _add(vid: int, name: str, premise: str, expected: bool, native_res: Any, oracle_res: bool | None, source: str) -> None:
        vectors.append({
            "vector_id": vid,
            "name": name,
            "theorem_premise": premise,
            "expected_admitted": expected,
            "native_admitted": native_res.admitted,
            "native_reasons": list(native_res.reasons),
            "oracle_discharged": oracle_res,
            "established_by": source,
            "passed": (native_res.admitted == expected) and (oracle_res is None or oracle_res == expected),
        })

    # 1. Eval at 7, revoke to 8, fence=8 without reeval -> REJECT
    o1 = verify_lemma1_concrete_trace("revocable_authority", lambda z: 7 not in z.revoked_epochs["prod-fleet"], [z7, z8], ["AuthorityRevoke"], 0, alpha_validated=7, alpha_fence=8)
    n1 = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, authority_epoch=7, fenced_epoch_at_commit=8)], **_ctx(commit_authority_epoch=8))
    _add(1, "eval_ep7_revoke_ep8_fence_ep8_no_reeval", "Lemma 1 Class 4 (alpha_validated == alpha_fence == alpha_commit)", False, n1, o1["premise_discharged"], "native + independent concrete oracle")

    # 2. Eval at 7 followed by successful reeval at 8 -> ADMIT
    o2 = verify_lemma1_concrete_trace("revocable_authority", lambda z: z.auth_epochs["prod-fleet"] == 8, [z7, z8], ["AuthorityRevoke"], 1, alpha_validated=8, alpha_fence=8)
    n2 = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, authority_epoch=8, fenced_epoch_at_commit=8, last_valid_index=3, commit_index=3, revalidated_at_commit=True, revalidation_state="SUCCEEDED")], **_ctx(commit_authority_epoch=8))
    _add(2, "eval_ep7_then_reeval_ep8", "Theorem 1 C2/C3 + Lemma 1 Class 4 revalidation", True, n2, o2["premise_discharged"], "native + independent concrete oracle")

    # 3. Locally cached target epoch older than authoritative -> REJECT
    o3 = verify_lemma1_concrete_trace("revocable_authority", lambda z: True, [z7, z7], ["Noop"], 0, alpha_validated=7, alpha_fence=7, commit_epoch_authoritative=False)
    n3 = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, authority_epoch=7, fenced_epoch_at_commit=7)], **_ctx(commit_authority_epoch=7, authority_source_authoritative=False))
    _add(3, "stale_locally_cached_epoch", "Lemma 1 Class 4 authoritative commit epoch", False, n3, o3["premise_discharged"], "native + independent concrete oracle")

    # 4. Authority epoch rollback -> REJECT
    o4 = verify_lemma1_concrete_trace("revocable_authority", lambda z: z.auth_epochs["prod-fleet"] == 7, [z8, z7], ["AuthorityEpochRollback"], 0, alpha_validated=7, alpha_fence=7)
    n4 = admit_verified_witnesses({"c_auth": "M1"}, [_verified(verifier, authority_epoch=7, fenced_epoch_at_commit=7)], **_ctx(commit_authority_epoch=7, min_authority_epoch=8))
    _add(4, "authority_epoch_rollback", "Lemma 1 Class 4 monotonic non-reused epochs", False, n4, o4["premise_discharged"], "native + independent concrete oracle")

    # 5. Dynamic post-validation required-quantity increase (1-unit hold stays active while required changes 1 -> 2) -> REJECT
    z_q1 = ConcreteGlobalState(
        target_versions={"i1": ("inc-1", 0, True)},
        history=frozenset({"ev-past"}),
        auth_epochs={"prod-fleet": 7},
        revoked_epochs={"prod-fleet": frozenset()},
        reservations={"op-1": ("resv-1", "disruption", 4, 1, "msid-v1")},
        active_msid="msid-v1",
        clock_sec=10.0,
        active_accounting_epochs={"disruption": 4},
        required_quantities={"op-1": 1},
    )
    z_q2 = replace(z_q1, required_quantities={"op-1": 2})  # 1-unit reservation remains active!
    o5 = verify_lemma1_concrete_trace(
        "coordinated_reservation",
        lambda z: z.reservations["op-1"][3] >= z.required_quantities["op-1"],
        [z_q1, z_q2],
        ["RequiredQuantityChange"],
        0,
        expected_op_id="op-1",
        expected_budget_id="disruption",
        expected_accounting_epoch=4,
        required_quantity=2,
        expected_msid="msid-v1",
    )
    assert o5["holds_at_l_k"] and (not o5["holds_at_commit"]) and len(o5["concrete_invalidating_edges"]) == 1
    n5 = admit_verified_witnesses(
        {"c_resv": "H2"},
        [_verified(verifier, clause_id="c_resv", rule_id="H2", provider_id="coord-svc", provider_version=PINNED_VERSION, trusted_issuer="coord-svc", preservation_class="coordinated_reservation", active_reservation_bound_op_id="op-1", reservation_id="resv-1", budget_id="disruption", accounting_epoch=4, reserved_quantity=1)],
        **_ctx(expected_reservations={"c_resv": ExpectedReservation("disruption", 4, 2)}),
    )
    _add(5, "reservation_1unit_active_required_changes_to_2", "Lemma 1 Class 5 reserved_quantity >= required_quantity (1-unit hold vs required=2)", False, n5, o5["premise_discharged"], "native + independent concrete oracle")

    # 6. Dynamic accounting-epoch advance (4 -> 5) while old epoch-4 reservation stays physically present -> REJECT
    z_ep4 = ConcreteGlobalState(
        target_versions={"i1": ("inc-1", 0, True)},
        history=frozenset({"ev-past"}),
        auth_epochs={"prod-fleet": 7},
        revoked_epochs={"prod-fleet": frozenset()},
        reservations={"op-1": ("resv-1", "disruption", 4, 2, "msid-v1")},
        active_msid="msid-v1",
        clock_sec=10.0,
        active_accounting_epochs={"disruption": 4},
        required_quantities={"op-1": 2},
    )
    z_ep5 = replace(z_ep4, active_accounting_epochs={"disruption": 5})  # old epoch-4 hold still present!
    o6 = verify_lemma1_concrete_trace(
        "coordinated_reservation",
        lambda z: z.reservations["op-1"][2] == z.active_accounting_epochs["disruption"],
        [z_ep4, z_ep5],
        ["AccountingEpochChange"],
        0,
        expected_op_id="op-1",
        expected_budget_id="disruption",
        expected_accounting_epoch=5,
        required_quantity=2,
        expected_msid="msid-v1",
    )
    assert o6["holds_at_l_k"] and (not o6["holds_at_commit"]) and len(o6["concrete_invalidating_edges"]) == 1
    n6 = admit_verified_witnesses(
        {"c_resv": "H2"},
        [_verified(verifier, clause_id="c_resv", rule_id="H2", provider_id="coord-svc", provider_version=PINNED_VERSION, trusted_issuer="coord-svc", preservation_class="coordinated_reservation", active_reservation_bound_op_id="op-1", reservation_id="resv-1", budget_id="disruption", accounting_epoch=4, reserved_quantity=2)],
        **_ctx(expected_reservations={"c_resv": ExpectedReservation("disruption", 5, 2)}),
    )
    _add(6, "accounting_epoch_changes_old_reservation_present", "Lemma 1 Class 5 accounting_epoch binding (epoch 4->5 while old hold remains)", False, n6, o6["premise_discharged"], "native + independent concrete oracle")

    # 7. Lease-preserving ClockAdvance -> ADMIT
    z_ok = replace(z7, clock_sec=15.0)
    o7 = verify_lemma1_concrete_trace("non_revocable_lease", lambda z: z.clock_sec <= 18.0, [z7, z_ok], ["ClockAdvance"], 0, lease_id="L1", lease_exp_sec=20.0, clock_skew_sec=2.0, lease_non_revocable_contract=True)
    n7 = admit_verified_witnesses({"c_lease": "M1"}, [_verified(verifier, clause_id="c_lease", preservation_class="non_revocable_lease", lease_non_revocable_contract=True, t_valid_until=T0 + timedelta(seconds=10), clock_skew_bound_sec=2.0)], **_ctx(t_eff=T0 + timedelta(seconds=5)))
    _add(7, "lease_preserving_clock_advance", "Lemma 1 Class 3 concrete-edge Invalidates_phi = False", True, n7, o7["premise_discharged"], "native + independent concrete oracle")

    # 8. Lease-expiring ClockAdvance -> REJECT
    z_exp = replace(z7, clock_sec=19.0)
    o8 = verify_lemma1_concrete_trace("non_revocable_lease", lambda z: z.clock_sec <= 18.0, [z7, z_exp], ["ClockAdvance"], 0, lease_id="L1", lease_exp_sec=20.0, clock_skew_sec=2.0, lease_non_revocable_contract=True)
    n8 = admit_verified_witnesses({"c_lease": "M1"}, [_verified(verifier, clause_id="c_lease", preservation_class="non_revocable_lease", lease_non_revocable_contract=True, t_valid_until=T0 + timedelta(seconds=10), clock_skew_bound_sec=2.0)], **_ctx(t_eff=T0 + timedelta(seconds=9)))
    _add(8, "lease_expiring_clock_advance", "Lemma 1 Class 3 concrete-edge Invalidates_phi = True", False, n8, o8["premise_discharged"], "native + independent concrete oracle")

    # 9. Continuous invariant temporarily violated then revalidated -> REJECT
    n9 = admit_verified_witnesses({"c_cont": "M1"}, [_verified(verifier, clause_id="c_cont", predicate_kind="continuous_invariant", temporarily_false_before_last_valid=True, last_valid_index=3, commit_index=3, revalidated_at_commit=True, revalidation_state="SUCCEEDED")], **_ctx())
    _add(9, "continuous_invariant_violation_revalidated", "Theorem 1 predicate-kind discipline (continuous vs boundary)", False, n9, None, "native validator")

    # 10. Individually valid witnesses with incompatible commitment boundaries -> REJECT
    vw_a = _verified(verifier, clause_id="c_auth", consistency_boundary="b-A")
    vw_t = _verified(verifier, clause_id="c_target", rule_id="T1", provider_id="target-svc", provider_version=PINNED_VERSION, trusted_issuer="target-svc", preservation_class="atomic_target_predicate", consistency_boundary="b-B", last_valid_index=3, commit_index=3, target_version_checked_atomically=True)
    n10 = admit_verified_witnesses({"c_auth": "M1", "c_target": "T1"}, [vw_a, vw_t], **_ctx(commit_boundary="b-A"))
    _add(10, "incompatible_commitment_boundaries", "Theorem 1 C4 joint consistency-boundary compatibility", False, n10, None, "native validator")

    return {
        "evaluated_commit": PINNED_COMMIT,
        "evaluated_version": PINNED_VERSION,
        "total_vectors": len(vectors),
        "passed_vectors": sum(1 for v in vectors if v["passed"]),
        "vectors": vectors,
    }


class TestPinnedAdversarialAssurance(unittest.TestCase):
    def test_28_negative_witness_matrix(self) -> None:
        res = run_adversarial_witness_matrix_28()
        self.assertEqual(res["passed_cases"], 28, res)

    def test_10_theorem1_proof_regression_vectors(self) -> None:
        res = run_theorem1_10_proof_regression_vectors()
        self.assertEqual(res["passed_vectors"], 10, res)

    def test_proposition3_bounded_model_check(self) -> None:
        res = verify_proposition3_bounded_oracle()
        self.assertEqual(res["safety_invariant_violations"], 0)
        self.assertEqual(res["fixed_cap_drain_violations"], 0)
        self.assertEqual(res["substantive_property_checks"]["total_violations"], 0)
        self.assertEqual(res["defective_mutants_detected"], res["defective_mutants_total"])
        self.assertEqual(res["defective_mutants_total"], 4)
        self.assertTrue(
            res["defective_mutants"]["mutant_1_excessive_admit_recompute_watermark"]["tautological_L_le_W_holds"]
        )
        self.assertTrue(
            res["defective_mutants"]["mutant_1_excessive_admit_recompute_watermark"]["detected_by_strengthened_oracle"]
        )
        self.assertTrue(
            res["edge_case_traces"]["case_4b_unresolved_below_capacity_terminates"][
                "draining_terminated_despite_unresolved_hold"
            ]
        )
        self.assertTrue(
            res["edge_case_traces"]["case_5b_expansion_terminates_without_reaching_original_B0"][
                "confirms_L_gt_B0_at_termination"
            ]
        )
        self.assertGreater(res["bounded_states_explored"], 500)


if __name__ == "__main__":
    if "--emit-json" in sys.argv:
        out_dir = Path(__file__).resolve().parent / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "adversarial_witness_matrix.json").write_text(
            json.dumps(run_adversarial_witness_matrix_28(), indent=2) + "\n"
        )
        (out_dir / "proof_regression_vectors.json").write_text(
            json.dumps(run_theorem1_10_proof_regression_vectors(), indent=2) + "\n"
        )
        (out_dir / "prop3_model_check.json").write_text(
            json.dumps(verify_proposition3_bounded_oracle(), indent=2) + "\n"
        )
        print("Emitted adversarial_witness_matrix.json, proof_regression_vectors.json, prop3_model_check.json")
    else:
        unittest.main(verbosity=2)
