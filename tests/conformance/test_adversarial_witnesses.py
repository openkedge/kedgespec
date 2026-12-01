"""Adversarial negative-test matrix (Section 11) and single-use durability suite (Section 10.3).

Exercises the native KedgeSpec three-layer witness trust boundary:
  UntrustedWitnessClaim -> TrustedWitnessVerifier -> VerifiedWitness -> admit_verified_witnesses
and validates all 28 required negative witness cases plus all 10 single-use
concurrency, multi-process, multi-approval, crash, and restart scenarios.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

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
ISSUER_KEYS = {
    "auth-svc": b"a" * 32,
    "coord-svc": b"b" * 32,
    "target-svc": b"c" * 32,
}
QUALIFIED_PROVIDERS = {
    ("cedar-ctrl", "4.12.2"): frozenset({"c_auth", "c_lease", "c_imm", "c_hist", "c_cont"}),
    ("coord-svc", "0.8.0a4"): frozenset({"c_resv"}),
    ("target-svc", "0.8.0a4"): frozenset({"c_target", "c_reval"}),
}
TRUSTED_ISSUERS = frozenset({"auth-svc", "coord-svc", "target-svc"})


def _base_claim(**overrides) -> UntrustedWitnessClaim:
    data = dict(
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
    data.update(overrides)
    return UntrustedWitnessClaim(**data)


def _base_verified_witness(verifier: TrustedWitnessVerifier, **overrides) -> VerifiedWitness:
    claim = _base_claim(**overrides)
    sig = verifier.sign_claim(claim)
    return verifier.verify(claim, sig, trusted_issuers=TRUSTED_ISSUERS)


def _base_admit_kwargs(**overrides) -> dict:
    kw = dict(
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
    kw.update(overrides)
    return kw


class TestAdversarialWitnessMatrix28(unittest.TestCase):
    """All 28 required negative witness test cases (Section 11) + trust-boundary enforcement."""

    def setUp(self) -> None:
        self.verifier = TrustedWitnessVerifier(ISSUER_KEYS)

    def test_00_positive_verified_admission_and_trust_boundary(self) -> None:
        vw = _base_verified_witness(self.verifier)
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertTrue(res.admitted, res.reasons)
        self.assertEqual(res.classification, "QUALIFIED_ADMISSION")

        # Forged VerifiedWitness without private verification seal MUST be rejected
        forged = VerifiedWitness(
            witness=vw.witness, verified_issuer="auth-svc", canonical_digest="sha256:fake", _seal=object()
        )
        res_forged = admit_verified_witnesses({"c_auth": "M1"}, [forged], **_base_admit_kwargs())
        self.assertFalse(res_forged.admitted)
        self.assertIn("UNVERIFIED_OR_FORGED_WITNESS:c_auth", res_forged.reasons)

        # Non-qualified structural analysis mode MUST NEVER return admitted=True
        res_ana = analyze_witnesses_structural(
            ["c_auth"],
            [vw.witness],
            commit_op_id="op-1",
            commit_content_digest="sha256:op-i1",
            commit_resource_id="i1",
            commit_resource_incarnation="inc-1",
            commit_mandatory_semantic_id="msid-v1",
            commit_authority_epoch=8,
            commit_boundary="sqlite-tx-1",
            t_eff=T0 + timedelta(seconds=2),
        )
        self.assertFalse(res_ana.admitted)
        self.assertEqual(res_ana.classification, "ANALYSIS_ONLY_NON_QUALIFIED")

    def test_01_omitted_trusted_issuer_registry(self) -> None:
        vw = _base_verified_witness(self.verifier)
        res = validate_runtime_witnesses(
            ["c_auth"],
            [vw.witness],
            **{**_base_admit_kwargs(), "trusted_issuers": None},
        )
        self.assertFalse(res.admitted)
        self.assertIn("MISSING_TRUSTED_ISSUERS_POLICY", res.reasons)

    def test_02_unknown_issuer(self) -> None:
        claim = _base_claim(trusted_issuer="rogue-issuer")
        with self.assertRaises(WitnessVerificationError) as ctx:
            self.verifier.verify(claim, "00" * 32, trusted_issuers=TRUSTED_ISSUERS)
        self.assertEqual(ctx.exception.code, "UNTRUSTED_ISSUER")

        vw = _base_verified_witness(self.verifier)
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(trusted_issuers=frozenset({"other-svc"})),
        )
        self.assertFalse(res.admitted)
        self.assertIn("UNTRUSTED_ISSUER:c_auth", res.reasons)

    def test_03_incorrect_signature(self) -> None:
        claim = _base_claim()
        bad_sig = "ff" * 32
        with self.assertRaises(WitnessVerificationError) as ctx:
            self.verifier.verify(claim, bad_sig, trusted_issuers=TRUSTED_ISSUERS)
        self.assertEqual(ctx.exception.code, "INVALID_WITNESS_SIGNATURE")

    def test_04_missing_authenticated_evaluation(self) -> None:
        claim = _base_claim(claimed_verdict="UNFAVORABLE")
        sig = self.verifier.sign_claim(claim)
        with self.assertRaises(WitnessVerificationError) as ctx:
            self.verifier.verify(claim, sig, trusted_issuers=TRUSTED_ISSUERS)
        self.assertEqual(ctx.exception.code, "UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION")

        vw = _base_verified_witness(self.verifier)
        w_unauth = replace(vw.witness, authenticated_favorable_verdict=False)
        res = validate_runtime_witnesses(["c_auth"], [w_unauth], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:c_auth", res.reasons)

    def test_05_missing_evidence_integrity_verification(self) -> None:
        vw = _base_verified_witness(self.verifier)
        w_no_int = replace(vw.witness, evidence_integrity_verified=False)
        res = validate_runtime_witnesses(["c_auth"], [w_no_int], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("EVIDENCE_INTEGRITY_FAILED:c_auth", res.reasons)

    def test_06_omitted_provider_qualification_registry(self) -> None:
        vw = _base_verified_witness(self.verifier)
        res = validate_runtime_witnesses(
            ["c_auth"],
            [vw.witness],
            **{**_base_admit_kwargs(), "qualified_providers": None},
        )
        self.assertFalse(res.admitted)
        self.assertIn("MISSING_QUALIFIED_PROVIDER_REGISTRY", res.reasons)

    def test_07_unqualified_provider_version(self) -> None:
        vw = _base_verified_witness(self.verifier, provider_version="3.0.0-unqualified")
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:c_auth", res.reasons)

    def test_08_provider_qualified_for_different_clause(self) -> None:
        vw = _base_verified_witness(
            self.verifier,
            provider_id="coord-svc",
            provider_version="0.8.0a4",
        )
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:c_auth", res.reasons)

    def test_09_incorrect_source_rule_identity(self) -> None:
        vw = _base_verified_witness(self.verifier, rule_id="M999-wrong")
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("SOURCE_RULE_MISMATCH:c_auth", res.reasons)

    def test_10_incorrect_idempotency_scope(self) -> None:
        vw = _base_verified_witness(self.verifier, idempotency_scope="staging/restart")
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("IDEMPOTENCY_SCOPE_MISMATCH:c_auth", res.reasons)

    def test_11_replayed_content_digest_under_new_op_id(self) -> None:
        vw = _base_verified_witness(self.verifier, unique_operation_id="op-original")
        res = admit_verified_witnesses(
            {"c_auth": "M1"}, [vw], **_base_admit_kwargs(commit_op_id="op-replayed-new")
        )
        self.assertFalse(res.admitted)
        self.assertIn("UNIQUE_OP_ID_MISMATCH:c_auth", res.reasons)

    def test_12_wrong_resource_incarnation(self) -> None:
        vw = _base_verified_witness(self.verifier, resource_incarnation="inc-old")
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(commit_resource_incarnation="inc-new"),
        )
        self.assertFalse(res.admitted)
        self.assertIn("RESOURCE_BINDING_MISMATCH:c_auth", res.reasons)

    def test_13_old_evaluation_with_current_fence(self) -> None:
        """Critical P0 bug fix: evaluated at epoch 7, revoked to 8, fence attached as 8 without reeval."""
        vw = _base_verified_witness(
            self.verifier,
            authority_epoch=7,
            fenced_epoch_at_commit=8,
            revalidated_at_commit=False,
        )
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(commit_authority_epoch=8),
        )
        self.assertFalse(res.admitted)
        self.assertIn("VALIDATED_EPOCH_MISMATCH:c_auth", res.reasons)
        self.assertIn("REVOCABLE_AUTHORITY_UNFENCED_AT_COMMIT:c_auth", res.reasons)

    def test_14_stale_local_authority_epoch(self) -> None:
        vw = _base_verified_witness(self.verifier, authority_epoch=7, fenced_epoch_at_commit=7)
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(
                commit_authority_epoch=7,
                authority_source_authoritative=False,
            ),
        )
        self.assertFalse(res.admitted)
        self.assertIn("STALE_OR_UNVERIFIED_AUTHORITY_SOURCE", res.reasons)

        # Also test explicit rollback detection via min_authority_epoch
        res_rb = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(
                commit_authority_epoch=7,
                min_authority_epoch=8,
            ),
        )
        self.assertFalse(res_rb.admitted)
        self.assertIn("AUTHORITY_EPOCH_ROLLBACK", res_rb.reasons)

    def test_15_future_dated_evaluation(self) -> None:
        vw = _base_verified_witness(self.verifier, t_eval=T0 + timedelta(seconds=60))
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(t_eff=T0 + timedelta(seconds=2)),
        )
        self.assertFalse(res.admitted)
        self.assertIn("FUTURE_WITNESS_EVAL:c_auth", res.reasons)

    def test_16_expired_lease(self) -> None:
        vw = _base_verified_witness(
            self.verifier,
            clause_id="c_lease",
            preservation_class="non_revocable_lease",
            lease_non_revocable_contract=True,
            t_valid_until=T0 + timedelta(seconds=10),
            clock_skew_bound_sec=2.0,
        )
        res = admit_verified_witnesses(
            {"c_lease": "M1"},
            [vw],
            **_base_admit_kwargs(t_eff=T0 + timedelta(seconds=9)),
        )
        self.assertFalse(res.admitted)
        self.assertIn("LEASE_EXPIRED_WITH_SKEW:c_lease", res.reasons)

    def test_17_invalid_clock_skew_parameter(self) -> None:
        vw_neg = _base_verified_witness(
            self.verifier,
            clause_id="c_lease",
            preservation_class="non_revocable_lease",
            lease_non_revocable_contract=True,
            t_valid_until=T0 + timedelta(seconds=1),
            clock_skew_bound_sec=-100.0,
        )
        res = admit_verified_witnesses(
            {"c_lease": "M1"},
            [vw_neg],
            **_base_admit_kwargs(t_eff=T0 + timedelta(seconds=5)),
        )
        self.assertFalse(res.admitted)
        self.assertIn("INVALID_CLOCK_SKEW_BOUND:c_lease", res.reasons)

    def test_18_incomplete_revalidation(self) -> None:
        vw = _base_verified_witness(
            self.verifier,
            preservation_class="admission_time_revalidation",
            provider_id="target-svc",
            provider_version="0.8.0a4",
            trusted_issuer="target-svc",
            clause_id="c_reval",
            revalidation_state="REQUESTED_INCOMPLETE",
            revalidated_at_commit=False,
            last_valid_index=3,
            commit_index=3,
        )
        res = admit_verified_witnesses({"c_reval": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("REVALIDATION_INCOMPLETE:c_reval", res.reasons)

    def test_19_failed_revalidation(self) -> None:
        vw = _base_verified_witness(
            self.verifier,
            preservation_class="admission_time_revalidation",
            provider_id="target-svc",
            provider_version="0.8.0a4",
            trusted_issuer="target-svc",
            clause_id="c_reval",
            revalidation_state="FAILED",
            revalidated_at_commit=False,
            last_valid_index=3,
            commit_index=3,
        )
        res = admit_verified_witnesses({"c_reval": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("REVALIDATION_FAILED:c_reval", res.reasons)

    def test_20_invalid_validation_index(self) -> None:
        vw = _base_verified_witness(self.verifier, last_valid_index=5, commit_index=3)
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("INVALID_VALIDATION_INDEX:c_auth", res.reasons)

    def test_21_unknown_preservation_class(self) -> None:
        vw = _base_verified_witness(self.verifier, preservation_class="magic_handwave")
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("UNKNOWN_PRESERVATION_CLASS:c_auth", res.reasons)

    def test_22_unknown_revalidation_state_and_other_enums(self) -> None:
        vw_rs = _base_verified_witness(self.verifier, revalidation_state="PENDING_MAYBE")
        res_rs = admit_verified_witnesses({"c_auth": "M1"}, [vw_rs], **_base_admit_kwargs())
        self.assertFalse(res_rs.admitted)
        self.assertIn("UNKNOWN_REVALIDATION_STATE:c_auth", res_rs.reasons)

        vw_pk = _base_verified_witness(self.verifier, predicate_kind="bogus_kind")
        res_pk = admit_verified_witnesses({"c_auth": "M1"}, [vw_pk], **_base_admit_kwargs())
        self.assertFalse(res_pk.admitted)
        self.assertIn("UNKNOWN_PREDICATE_KIND:c_auth", res_pk.reasons)

        vw_er = _base_verified_witness(self.verifier, evidence_reusability="SINGLE_USE_TYPO")
        res_er = admit_verified_witnesses({"c_auth": "M1"}, [vw_er], **_base_admit_kwargs())
        self.assertFalse(res_er.admitted)
        self.assertIn("UNKNOWN_EVIDENCE_REUSABILITY:c_auth", res_er.reasons)

    def test_23_conflicting_duplicate_witnesses(self) -> None:
        vw1 = _base_verified_witness(self.verifier, evidence_id="ev-1")
        vw2 = _base_verified_witness(self.verifier, evidence_id="ev-2")
        res = admit_verified_witnesses({"c_auth": "M1"}, [vw1, vw2], **_base_admit_kwargs())
        self.assertFalse(res.admitted)
        self.assertIn("CONFLICTING_DUPLICATE_WITNESS:c_auth", res.reasons)

    def test_24_missing_required_witness(self) -> None:
        vw = _base_verified_witness(self.verifier)
        res = admit_verified_witnesses(
            {"c_auth": "M1", "c_resv": "H2"}, [vw], **_base_admit_kwargs()
        )
        self.assertFalse(res.admitted)
        self.assertIn("MISSING_WITNESS:c_resv", res.reasons)

    def test_25_single_use_witness_without_consumption_mechanism(self) -> None:
        vw = _base_verified_witness(
            self.verifier,
            evidence_reusability="SINGLE_USE",
            single_use_protected_fencing=True,
        )
        res = admit_verified_witnesses(
            {"c_auth": "M1"}, [vw], **_base_admit_kwargs(single_use_store=None)
        )
        self.assertFalse(res.admitted)
        self.assertIn("MISSING_SINGLE_USE_STORE:c_auth", res.reasons)

    def test_26_reused_single_use_evidence_after_restart(self) -> None:
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "single_use.sqlite"
            store1 = SQLiteSingleUseEvidenceStore(db)
            vw1 = _base_verified_witness(
                self.verifier,
                unique_operation_id="op-before-restart",
                evidence_id="ev-single-restart",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            r1 = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw1],
                **_base_admit_kwargs(
                    commit_op_id="op-before-restart",
                    single_use_store=store1,
                    require_durable_single_use=True,
                ),
            )
            self.assertTrue(r1.admitted, r1.reasons)

            # Simulate restart: fresh SQLiteSingleUseEvidenceStore over same db file
            store2 = SQLiteSingleUseEvidenceStore(db)
            vw2 = _base_verified_witness(
                self.verifier,
                unique_operation_id="op-after-restart",
                evidence_id="ev-single-restart",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            r2 = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw2],
                **_base_admit_kwargs(
                    commit_op_id="op-after-restart",
                    single_use_store=store2,
                    require_durable_single_use=True,
                ),
            )
            self.assertFalse(r2.admitted)
            self.assertIn("SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:c_auth", r2.reasons)

    def test_27_valid_witness_bound_to_different_mandatory_semantic_id(self) -> None:
        vw = _base_verified_witness(self.verifier, mandatory_semantic_id="msid-v1")
        res = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw],
            **_base_admit_kwargs(commit_mandatory_semantic_id="msid-v2"),
        )
        self.assertFalse(res.admitted)
        self.assertIn("MANDATORY_SEMANTIC_MISMATCH:c_auth", res.reasons)

    def test_28_individually_valid_witnesses_with_incompatible_boundaries(self) -> None:
        vw_auth = _base_verified_witness(
            self.verifier,
            clause_id="c_auth",
            consistency_boundary="boundary-A",
        )
        vw_tgt = _base_verified_witness(
            self.verifier,
            clause_id="c_target",
            rule_id="T1",
            provider_id="target-svc",
            provider_version="0.8.0a4",
            trusted_issuer="target-svc",
            preservation_class="atomic_target_predicate",
            consistency_boundary="boundary-B",
            last_valid_index=3,
            commit_index=3,
            target_version_checked_atomically=True,
        )
        res = admit_verified_witnesses(
            {"c_auth": "M1", "c_target": "T1"},
            [vw_auth, vw_tgt],
            **_base_admit_kwargs(commit_boundary="boundary-A"),
        )
        self.assertFalse(res.admitted)
        self.assertIn("TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:c_target", res.reasons)

    def test_reservation_quantity_and_accounting_epoch_checks(self) -> None:
        """Section 4.1 vectors 5 & 6: insufficient quantity and incompatible accounting epoch."""
        vw_small = _base_verified_witness(
            self.verifier,
            clause_id="c_resv",
            rule_id="H2",
            provider_id="coord-svc",
            provider_version="0.8.0a4",
            trusted_issuer="coord-svc",
            preservation_class="coordinated_reservation",
            active_reservation_bound_op_id="op-1",
            reservation_id="resv-1",
            budget_id="disruption",
            accounting_epoch=4,
            reserved_quantity=1,
        )
        exp_big = {"c_resv": ExpectedReservation(budget_id="disruption", accounting_epoch=4, required_quantity=2)}
        r_qty = admit_verified_witnesses(
            {"c_resv": "H2"}, [vw_small], **_base_admit_kwargs(expected_reservations=exp_big)
        )
        self.assertFalse(r_qty.admitted)
        self.assertIn("RESERVATION_QUANTITY_INSUFFICIENT:c_resv", r_qty.reasons)

        exp_ep = {"c_resv": ExpectedReservation(budget_id="disruption", accounting_epoch=5, required_quantity=1)}
        r_ep = admit_verified_witnesses(
            {"c_resv": "H2"}, [vw_small], **_base_admit_kwargs(expected_reservations=exp_ep)
        )
        self.assertFalse(r_ep.admitted)
        self.assertIn("RESERVATION_ACCOUNTING_EPOCH_MISMATCH:c_resv", r_ep.reasons)


class TestSingleUseDurabilityAndCrossProcess10(unittest.TestCase):
    """All 10 single-use evidence durability, multi-approval, crash, and cross-process tests (Section 10.3)."""

    def setUp(self) -> None:
        self.verifier = TrustedWitnessVerifier(ISSUER_KEYS)

    def test_01_two_threads_racing_for_one_approval(self) -> None:
        with TemporaryDirectory() as tmp:
            store = SQLiteSingleUseEvidenceStore(Path(tmp) / "su.sqlite")
            barrier = threading.Barrier(2)

            def attempt(i: int) -> bool:
                op_id = f"thr-op-{i}"
                vw = _base_verified_witness(
                    self.verifier,
                    unique_operation_id=op_id,
                    evidence_id="ev-race-1",
                    evidence_reusability="SINGLE_USE",
                    single_use_protected_fencing=True,
                )
                barrier.wait(timeout=5)
                res = admit_verified_witnesses(
                    {"c_auth": "M1"},
                    [vw],
                    **_base_admit_kwargs(commit_op_id=op_id, single_use_store=store),
                )
                return res.admitted

            with ThreadPoolExecutor(max_workers=2) as pool:
                wins = sum(pool.map(attempt, (0, 1)))
            self.assertEqual(wins, 1)

    def test_02_two_os_processes_racing_for_one_approval(self) -> None:
        """Real cross-process OS race against shared SQLiteSingleUseEvidenceStore."""
        src_root = str(Path(__file__).resolve().parents[2] / "src")
        worker_code = (
            "import json, sys, time\n"
            f"sys.path.insert(0, {src_root!r})\n"
            "from kedgespec.execution.witnesses import SQLiteSingleUseEvidenceStore\n"
            "db_path, op_id, start_at = sys.argv[1], sys.argv[2], float(sys.argv[3])\n"
            "store = SQLiteSingleUseEvidenceStore(db_path)\n"
            "while time.time() < start_at: pass\n"
            "ok, conflicts = store.consume_all(('ev-cross-proc-1',), op_id)\n"
            "print(json.dumps({'op_id': op_id, 'ok': ok, 'conflicts': list(conflicts)}))\n"
        )
        with TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cross_proc.sqlite"
            SQLiteSingleUseEvidenceStore(db_path)  # initialize schema before race
            import time

            start_at = time.time() + 0.25
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", worker_code, str(db_path), f"proc-op-{i}", str(start_at)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for i in range(4)
            ]
            outs = []
            for p in procs:
                stdout, stderr = p.communicate(timeout=15)
                self.assertEqual(p.returncode, 0, stderr)
                outs.append(json.loads(stdout.strip()))
            self.assertEqual(sum(1 for o in outs if o["ok"]), 1, outs)

    def test_03_multi_approval_transactional_all_or_nothing(self) -> None:
        """Op requiring [evA, evB] must NOT partially consume evA if evB is already taken."""
        with TemporaryDirectory() as tmp:
            store = SQLiteSingleUseEvidenceStore(Path(tmp) / "multi.sqlite")
            self.assertTrue(store.atomic_consume("ev-B", "op-earlier"))

            vw_a = _base_verified_witness(
                self.verifier,
                clause_id="c_auth",
                evidence_id="ev-A",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            vw_b = _base_verified_witness(
                self.verifier,
                clause_id="c_target",
                rule_id="T1",
                provider_id="target-svc",
                provider_version="0.8.0a4",
                trusted_issuer="target-svc",
                preservation_class="atomic_target_predicate",
                evidence_id="ev-B",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
                last_valid_index=3,
                commit_index=3,
                target_version_checked_atomically=True,
            )
            res = admit_verified_witnesses(
                {"c_auth": "M1", "c_target": "T1"},
                [vw_a, vw_b],
                **_base_admit_kwargs(single_use_store=store),
            )
            self.assertFalse(res.admitted)
            # Critical all-or-nothing check: ev-A MUST remain AVAILABLE (zero partial consumption!)
            self.assertEqual(store.status_of("ev-A"), ("AVAILABLE", None))

            # Direct store-level multi-item race: ev-A + ev-B when ev-B is held
            ok_multi, conflicts = store.consume_all(("ev-A", "ev-B"), "op-multi-fail")
            self.assertFalse(ok_multi)
            self.assertEqual(conflicts, ("ev-B",))
            self.assertEqual(store.status_of("ev-A"), ("AVAILABLE", None))

    def test_04_05_06_07_08_crash_reserve_commit_restart_retry_conflict(self) -> None:
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "lifecycle.sqlite"
            store = SQLiteSingleUseEvidenceStore(db)
            vw = _base_verified_witness(
                self.verifier,
                unique_operation_id="op-crash",
                evidence_id="ev-crash-1",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            # 4. Reserve approval, then simulate crash BEFORE effect commit
            r_res = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw],
                **_base_admit_kwargs(
                    commit_op_id="op-crash",
                    single_use_store=store,
                    single_use_phase="reserve",
                ),
            )
            self.assertTrue(r_res.admitted)
            self.assertEqual(store.status_of("ev-crash-1"), ("RESERVED_FOR_OPERATION", "op-crash"))

            # Simulate restart by reopening SQLite store
            store_restarted = SQLiteSingleUseEvidenceStore(db)
            self.assertEqual(
                store_restarted.status_of("ev-crash-1"), ("RESERVED_FOR_OPERATION", "op-crash")
            )

            # 8. Conflicting operation trying to steal reserved approval MUST fail
            vw_conflict = _base_verified_witness(
                self.verifier,
                unique_operation_id="op-other",
                evidence_id="ev-crash-1",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            r_conf = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw_conflict],
                **_base_admit_kwargs(commit_op_id="op-other", single_use_store=store_restarted),
            )
            self.assertFalse(r_conf.admitted)
            self.assertIn("SINGLE_USE_EVIDENCE_RESERVED_BY_OTHER:c_auth", r_conf.reasons)

            # 7. Duplicate retry of SAME logical operation resumes from RESERVED -> CONSUMED cleanly
            r_commit = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw],
                **_base_admit_kwargs(
                    commit_op_id="op-crash",
                    single_use_store=store_restarted,
                    single_use_phase="consume",
                ),
            )
            self.assertTrue(r_commit.admitted, r_commit.reasons)
            self.assertEqual(store_restarted.status_of("ev-crash-1"), ("CONSUMED", "op-crash"))

            # 5 & 6. Crash after commit (CONSUMED) + restart: replay MUST NOT re-consume authority token
            store_post_commit = SQLiteSingleUseEvidenceStore(db)
            r_replay = admit_verified_witnesses(
                {"c_auth": "M1"},
                [vw],
                **_base_admit_kwargs(commit_op_id="op-crash", single_use_store=store_post_commit),
            )
            self.assertFalse(r_replay.admitted)
            self.assertIn("SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:c_auth", r_replay.reasons)
            # release_reserved MUST NEVER release CONSUMED authority
            self.assertEqual(store_post_commit.release_reserved(("ev-crash-1",), "op-crash"), 0)

    def test_09_10_missing_store_and_historical_receipt_marked_single_use(self) -> None:
        # 9. Missing single-use store fails closed
        vw_su = _base_verified_witness(
            self.verifier,
            evidence_id="ev-no-store",
            evidence_reusability="SINGLE_USE",
            single_use_protected_fencing=True,
        )
        r_no_store = admit_verified_witnesses(
            {"c_auth": "M1"}, [vw_su], **_base_admit_kwargs(single_use_store=None)
        )
        self.assertFalse(r_no_store.admitted)
        self.assertIn("MISSING_SINGLE_USE_STORE:c_auth", r_no_store.reasons)

        # Require durable single-use rejects IN_PROCESS_ONLY store
        r_inproc = admit_verified_witnesses(
            {"c_auth": "M1"},
            [vw_su],
            **_base_admit_kwargs(
                single_use_store=SingleUseEvidenceStore(),
                require_durable_single_use=True,
            ),
        )
        self.assertFalse(r_inproc.admitted)
        self.assertIn("NON_DURABLE_SINGLE_USE_STORE:c_auth", r_inproc.reasons)

        # 10. Reusable historical receipt incorrectly tagged as SINGLE_USE authority fails closed
        vw_hist_su = _base_verified_witness(
            self.verifier,
            clause_id="c_hist",
            preservation_class="monotonic_historical_evidence",
            is_historical_only=True,
            target_requires_current_validity=False,
            evidence_id="rcpt-hist-1",
            evidence_reusability="SINGLE_USE",
            single_use_protected_fencing=True,
        )
        r_hist = admit_verified_witnesses(
            {"c_hist": "M1"},
            [vw_hist_su],
            **_base_admit_kwargs(single_use_store=SingleUseEvidenceStore()),
        )
        self.assertFalse(r_hist.admitted)
        self.assertIn("HISTORICAL_RECEIPT_MARKED_SINGLE_USE:c_hist", r_hist.reasons)


if __name__ == "__main__":
    unittest.main()
