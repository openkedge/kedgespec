"""Executable ACaC Revision 5 Conformance & Proof-Regression Test Suite.

Verifies:
  - Section 4.1: CheckStaticCoverage(N, C) across all 5 distinct outcomes
    (including rejection of self-declared feature lists as qualified coverage)
  - Sections 3 & 4.2-4.3: ValidateRuntimeWitnesses(operation, witnesses, commit_context)
    covering CE1-CE6, all 6 Theorem 6 proof-regression cases, explicit C2 local
    clause soundness checks, and concurrent single-use evidence atomic fencing
  - Section 7.4: SCC preference choice (scc_reference over KedgeSpec compare vs oracle)
    across all 8 required topologies
  - Section 5: Separated fulfillment vs. evidence-delivery obligation automaton and
    5-category trace compliance across all 9 required scenarios + KedgeSpec M1 check
  - Section 6: 8-field reservation identity guards, receipt quantity correspondence,
    idempotent replay vs. rejected duplicate vs. conflicting op_id reuse, terminal
    non-commit fencing, and capacity contraction (reject vs drain)
  - Overlapping alternative support sets and 9-condition scoped reasoning reuse
  - Section 8: Bounded Cedar refinement verifier (native 6,144-state run + 5 mutations)
"""

from __future__ import annotations

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import (
    BoundedReservationModel,
    Candidate,
    CommitReceipt,
    ConcreteGlobalState,
    CoverageWitness,
    ExpectedReservation,
    ObligationTracker,
    OracleJudgmentNode,
    OracleTenet,
    ProviderCapabilityContract,
    ReservationIdentity,
    SingleUseEvidenceStore,
    StaticClauseSpec,
    SupportAtom,
    check_static_coverage,
    oracle_can_reuse,
    oracle_node_validity,
    oracle_preference_choice,
    validate_runtime_witnesses,
    verify_lemma1_concrete_trace,
    verify_proposition3_bounded_oracle,
)
from scc_reference import evaluate_scc_over_kedgespec
from verify_cedar_refinement import run_refinement_verification

ensure_pinned_kedgespec()

from kedgespec.case import Event, Fulfillment, Observation, Proposal, Snapshot, Trace
from kedgespec.evidence import inspect_snapshot
from kedgespec.judgments import Issuer, JudgmentProfile, Verdict
from kedgespec.nir import load_governance
from kedgespec.obligations import evaluate_trace as ks_evaluate_trace


T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)


class TestStaticCoverage(unittest.TestCase):
    """Revision 5 Section 4.1: Static coverage analysis across all 5 outcomes."""

    def _base_clauses(self) -> list[StaticClauseSpec]:
        return [
            StaticClauseSpec(
                clause_id="M1_auth",
                rule_id="M1",
                semantic_fragment="L_det",
                required_assurance_profile="P4",
                predicate_kind="boundary_predicate",
                state_dependencies=("authority_epoch",),
                allowed_preservation_classes=("revocable_authority", "admission_time_revalidation"),
                required_boundary="sqlite-tx",
                requires_evidence_mechanism=True,
            ),
            StaticClauseSpec(
                clause_id="H2_cap",
                rule_id="H2",
                semantic_fragment="L_agg_additive",
                required_assurance_profile="P5",
                predicate_kind="boundary_predicate",
                state_dependencies=("disruption_budget",),
                allowed_preservation_classes=("coordinated_reservation",),
                required_boundary="sqlite-tx",
                requires_coordination=True,
            ),
        ]

    def _qualified_providers(self) -> list[ProviderCapabilityContract]:
        return [
            ProviderCapabilityContract(
                provider_id="sre-cedar",
                provider_version="4.12.2",
                supported_fragments=frozenset({"L_det"}),
                qualification_status="QUALIFIED",
                qualified_profiles=frozenset({"P2", "P4"}),
                supported_preservation_classes=frozenset({"revocable_authority", "admission_time_revalidation"}),
                supported_boundaries=frozenset({"sqlite-tx"}),
                trust_assumptions=frozenset({"trusted_issuer_hmac"}),
                has_evidence_verification=True,
            ),
            ProviderCapabilityContract(
                provider_id="local-sqlite-coord",
                provider_version="0.5.0",
                supported_fragments=frozenset({"L_agg_additive"}),
                qualification_status="QUALIFIED",
                qualified_profiles=frozenset({"P4", "P5"}),
                supported_preservation_classes=frozenset({"coordinated_reservation", "atomic_target_predicate"}),
                supported_boundaries=frozenset({"sqlite-tx"}),
                trust_assumptions=frozenset({"single_writer_sqlite"}),
                has_coordination=True,
            ),
        ]

    def test_1_compatible_and_qualified(self) -> None:
        res = check_static_coverage(self._base_clauses(), self._qualified_providers())
        self.assertEqual(res.outcome, "COMPATIBLE_AND_QUALIFIED", res.reasons)
        self.assertEqual(res.clause_assignments["M1_auth"], "sre-cedar")
        self.assertEqual(res.clause_assignments["H2_cap"], "local-sqlite-coord")

    def test_2_self_declared_only_is_statically_compatible_unqualified(self) -> None:
        provs = self._qualified_providers()
        provs[0] = ProviderCapabilityContract(**{**provs[0].__dict__, "qualification_status": "SELF_DECLARED_ONLY"})
        res = check_static_coverage(self._base_clauses(), provs)
        self.assertEqual(res.outcome, "STATICALLY_COMPATIBLE_UNQUALIFIED")
        self.assertEqual(res.clause_outcomes["M1_auth"], "STATICALLY_COMPATIBLE_UNQUALIFIED")

    def test_3_unsupported_fragment(self) -> None:
        clauses = self._base_clauses()
        clauses.append(
            StaticClauseSpec(
                clause_id="H9_nonlinear",
                rule_id="H9",
                semantic_fragment="L_nonlinear_risk",
                required_assurance_profile="P5",
                allowed_preservation_classes=("coordinated_reservation",),
                required_boundary="sqlite-tx",
            )
        )
        res = check_static_coverage(clauses, self._qualified_providers())
        self.assertEqual(res.outcome, "UNSUPPORTED")
        self.assertEqual(res.clause_outcomes["H9_nonlinear"], "UNSUPPORTED")

    def test_4_incompatible_continuous_invariant_and_mutually_incompatible_assumptions(self) -> None:
        # 4a. Continuous invariant cannot be discharged by admission-only revalidation
        cont_clause = [
            StaticClauseSpec(
                clause_id="H_cont",
                rule_id="H_cont",
                semantic_fragment="L_det",
                required_assurance_profile="P4",
                predicate_kind="continuous_invariant",
                allowed_preservation_classes=("admission_time_revalidation",),
                required_boundary="sqlite-tx",
            )
        ]
        res_cont = check_static_coverage(cont_clause, self._qualified_providers())
        self.assertEqual(res_cont.outcome, "INCOMPATIBLE")

        # 4b. Cross-provider trust assumptions conflict
        provs = self._qualified_providers()
        provs[1] = ProviderCapabilityContract(
            **{**provs[1].__dict__, "incompatible_assumptions": frozenset({"trusted_issuer_hmac"})}
        )
        res_conflict = check_static_coverage(self._base_clauses(), provs)
        self.assertEqual(res_conflict.outcome, "INCOMPATIBLE")
        self.assertTrue(any("MUTUALLY_INCOMPATIBLE_ASSUMPTIONS" in r for r in res_conflict.reasons))

    def test_5_unresolved_qualification(self) -> None:
        provs = self._qualified_providers()
        provs[1] = ProviderCapabilityContract(**{**provs[1].__dict__, "qualification_status": "UNKNOWN"})
        res = check_static_coverage(self._base_clauses(), provs)
        self.assertEqual(res.outcome, "UNRESOLVED")
        self.assertEqual(res.clause_outcomes["H2_cap"], "UNRESOLVED")


class TestRuntimeWitnessValidation(unittest.TestCase):
    """Revision 5 Sections 3 & 4.2-4.3: Runtime witness admission, CE1-CE6,
    all 6 Theorem 6 proof-regression cases, C2 soundness, and atomic single-use."""

    QUALIFIED_PROVIDERS = {
        ("sre-cedar", "4.12.2"): frozenset({"M1_auth", "P_cont"}),
        ("sqlite-coord", "0.5.0"): frozenset({"H2_res"}),
        ("sqlite-target", "0.5.0"): frozenset({"T_target"}),
    }
    TRUSTED_ISSUERS = frozenset({"auth-svc", "local-coord", "local-target"})

    def _base_witnesses(self) -> list[CoverageWitness]:
        return [
            CoverageWitness(
                clause_id="M1_auth",
                rule_id="M1",
                mandatory_semantic_id="msid-v1",
                action_descriptor_id="act-restart",
                operation_content_digest="sha256:op-i1",
                unique_operation_id="op-uuid-1",
                idempotency_scope="prod/restart",
                resource_id="i1",
                resource_incarnation="inc-7",
                principal="sre-agent",
                provider_id="sre-cedar",
                provider_version="4.12.2",
                authority_epoch=3,
                evidence_id="ev-auth-1",
                trusted_issuer="auth-svc",
                preservation_class="revocable_authority",
                consistency_boundary="sqlite-tx-1",
                t_eval=T0,
                authenticated_favorable_verdict=True,
                evidence_integrity_verified=True,
                last_valid_index=3,
                commit_index=3,
                revalidation_state="SUCCEEDED",
                revalidated_at_commit=True,
                fenced_epoch_at_commit=3,
            ),
            CoverageWitness(
                clause_id="H2_res",
                rule_id="H2",
                mandatory_semantic_id="msid-v1",
                action_descriptor_id="act-restart",
                operation_content_digest="sha256:op-i1",
                unique_operation_id="op-uuid-1",
                idempotency_scope="prod/restart",
                resource_id="i1",
                resource_incarnation="inc-7",
                principal="sre-agent",
                provider_id="sqlite-coord",
                provider_version="0.5.0",
                authority_epoch=3,
                evidence_id="ev-res-1",
                trusted_issuer="local-coord",
                preservation_class="coordinated_reservation",
                consistency_boundary="sqlite-tx-1",
                t_eval=T0,
                authenticated_favorable_verdict=True,
                evidence_integrity_verified=True,
                last_valid_index=1,
                commit_index=3,
                active_reservation_bound_op_id="op-uuid-1",
                reservation_id="resv-1",
                budget_id="disruption",
                accounting_epoch=1,
                reserved_quantity=2,
            ),
            CoverageWitness(
                clause_id="T_target",
                rule_id="M1",
                mandatory_semantic_id="msid-v1",
                action_descriptor_id="act-restart",
                operation_content_digest="sha256:op-i1",
                unique_operation_id="op-uuid-1",
                idempotency_scope="prod/restart",
                resource_id="i1",
                resource_incarnation="inc-7",
                principal="sre-agent",
                provider_id="sqlite-target",
                provider_version="0.5.0",
                authority_epoch=3,
                evidence_id="ev-tgt-1",
                trusted_issuer="local-target",
                preservation_class="atomic_target_predicate",
                consistency_boundary="sqlite-tx-1",
                t_eval=T0 + timedelta(seconds=1),
                authenticated_favorable_verdict=True,
                evidence_integrity_verified=True,
                last_valid_index=3,
                commit_index=3,
                target_version_checked_atomically=True,
            ),
        ]

    def _validate(self, witnesses: list[CoverageWitness], required: list[str] | None = None, **kwargs: Any):
        defaults: dict[str, Any] = dict(
            commit_op_id="op-uuid-1",
            commit_action_descriptor_id="act-restart",
            commit_content_digest="sha256:op-i1",
            commit_principal="sre-agent",
            commit_resource_id="i1",
            commit_resource_incarnation="inc-7",
            commit_mandatory_semantic_id="msid-v1",
            commit_authority_epoch=3,
            commit_boundary="sqlite-tx-1",
            t_eff=T0 + timedelta(seconds=2),
            qualified_providers=self.QUALIFIED_PROVIDERS,
            trusted_issuers=self.TRUSTED_ISSUERS,
        )
        defaults.update(kwargs)
        req = required if required is not None else ["M1_auth", "H2_res", "T_target"]
        return validate_runtime_witnesses(req, witnesses, **defaults)

    # --- Original CE1-CE6 & replay ---
    def test_valid_compositional_witnesses_pass(self) -> None:
        res = self._validate(self._base_witnesses())
        self.assertTrue(res.admitted, res.reasons)

    def test_ce1_authority_revoked_after_authorization(self) -> None:
        res = self._validate(self._base_witnesses(), revoked_epochs={3})
        self.assertFalse(res.admitted)
        self.assertIn("AUTHORITY_REVOKED:M1_auth", res.reasons)

    def test_ce2_uncoordinated_capacity_check(self) -> None:
        w = self._base_witnesses()
        w[1] = CoverageWitness(**{**w[1].__dict__, "consistency_boundary": "stateless-snap-only"})
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("INCOMPATIBLE_RESERVATION_BOUNDARY:H2_res", res.reasons)

    def test_ce3_operation_parameter_substitution(self) -> None:
        res = self._validate(self._base_witnesses(), commit_content_digest="sha256:op-i2", commit_resource_id="i2")
        self.assertFalse(res.admitted)
        self.assertIn("CONTENT_DIGEST_MISMATCH:M1_auth", res.reasons)
        self.assertIn("RESOURCE_BINDING_MISMATCH:M1_auth", res.reasons)

    def test_ce4_incompatible_mandatory_revision(self) -> None:
        res = self._validate(self._base_witnesses(), commit_mandatory_semantic_id="msid-v2")
        self.assertFalse(res.admitted)
        self.assertIn("MANDATORY_SEMANTIC_MISMATCH:M1_auth", res.reasons)

    def test_ce5_expired_approval_mistaken_for_historical_evidence(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "preservation_class": "monotonic_historical_evidence",
                "is_historical_only": True,
                "target_requires_current_validity": True,
            }
        )
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:M1_auth", res.reasons)

    def test_ce6_locally_valid_clauses_cannot_establish_jointly(self) -> None:
        w = self._base_witnesses()
        w[2] = CoverageWitness(**{**w[2].__dict__, "consistency_boundary": "remote-store-2"})
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:T_target", res.reasons)

    def test_unique_op_id_prevents_reservation_replay_same_content(self) -> None:
        res = self._validate(self._base_witnesses(), commit_op_id="op-uuid-2")
        self.assertFalse(res.admitted)
        self.assertIn("UNIQUE_OP_ID_MISMATCH:H2_res", res.reasons)

    # --- Revision 5 Section 3.5: All 6 Theorem 6 Proof-Regression Cases ---
    def test_thm6_reg1_temp_false_then_successfully_reestablished_admitted(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "predicate_kind": "boundary_predicate",
                "temporarily_false_before_last_valid": True,
                "last_valid_index": 3,
                "commit_index": 3,
                "revalidation_state": "SUCCEEDED",
                "invalidated_after_last_valid": False,
                "revalidated_at_commit": True,
            }
        )
        res = self._validate(w)
        self.assertTrue(res.admitted, res.reasons)

    def test_thm6_reg2_temp_false_and_revalidation_fails_rejected(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "temporarily_false_before_last_valid": True,
                "revalidation_state": "FAILED",
                "authenticated_favorable_verdict": False,
                "revalidated_at_commit": False,
            }
        )
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("REVALIDATION_FAILED:M1_auth", res.reasons)

    def test_thm6_reg3_revalidation_requested_but_incomplete_rejected(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "preservation_class": "admission_time_revalidation",
                "temporarily_false_before_last_valid": True,
                "revalidation_state": "REQUESTED_INCOMPLETE",
                "revalidated_at_commit": False,
            }
        )
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("REVALIDATION_INCOMPLETE:M1_auth", res.reasons)

    def test_thm6_reg4_false_after_earlier_successful_revalidation_rejected(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "last_valid_index": 2,
                "commit_index": 4,
                "revalidation_state": "SUCCEEDED",
                "invalidated_after_last_valid": True,
            }
        )
        res = self._validate(w)
        self.assertFalse(res.admitted)
        self.assertIn("INVALIDATED_AFTER_LAST_SUCCESSFUL_VALIDATION:M1_auth", res.reasons)

    def test_thm6_reg5_two_individually_revalidated_clauses_not_jointly_establishable_rejected(self) -> None:
        w = self._base_witnesses()
        # Both M1_auth and T_target are individually revalidated, but on disjoint commit boundaries!
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "preservation_class": "admission_time_revalidation",
                "revalidation_state": "SUCCEEDED",
                "revalidated_at_commit": True,
                "consistency_boundary": "boundary-A",
            }
        )
        w[2] = CoverageWitness(
            **{
                **w[2].__dict__,
                "consistency_boundary": "boundary-B",
            }
        )
        res = self._validate(w, commit_boundary="boundary-A")
        self.assertFalse(res.admitted)
        self.assertIn("TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:T_target", res.reasons)

    def test_thm6_reg6_continuous_invariant_temporarily_violated_despite_valid_final_state_rejected(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(
            **{
                **w[0].__dict__,
                "clause_id": "P_cont",
                "predicate_kind": "continuous_invariant",
                "temporarily_false_before_last_valid": True,
                "last_valid_index": 3,
                "commit_index": 3,
                "revalidation_state": "SUCCEEDED",
                "invalidated_after_last_valid": False,
            }
        )
        res = self._validate(w, required=["P_cont", "H2_res", "T_target"])
        self.assertFalse(res.admitted)
        self.assertIn("CONTINUOUS_INVARIANT_TEMPORARILY_VIOLATED:P_cont", res.reasons)

    # --- Revision 5 Sections 4.2 & 4.3: C2 soundness & concurrent single-use evidence ---
    def test_c2_local_soundness_rejects_unqualified_provider_or_unfavorable_eval(self) -> None:
        w = self._base_witnesses()
        w[0] = CoverageWitness(**{**w[0].__dict__, "authenticated_favorable_verdict": False})
        r1 = self._validate(w)
        self.assertFalse(r1.admitted)
        self.assertIn("UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:M1_auth", r1.reasons)

        w2 = self._base_witnesses()
        w2[0] = CoverageWitness(**{**w2[0].__dict__, "provider_id": "unqualified-prompt-guard"})
        r2 = self._validate(w2)
        self.assertFalse(r2.admitted)
        self.assertIn("UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:M1_auth", r2.reasons)

    def test_single_use_evidence_atomic_consumption_under_concurrency(self) -> None:
        store = SingleUseEvidenceStore()
        n_threads = 8
        barrier = threading.Barrier(n_threads)

        def attempt(idx: int) -> bool:
            op_id = f"op-race-{idx}"
            w = self._base_witnesses()
            w = [
                CoverageWitness(
                    **{
                        **item.__dict__,
                        "unique_operation_id": op_id,
                        "active_reservation_bound_op_id": op_id if item.clause_id == "H2_res" else None,
                        "evidence_id": "single-use-approval-token-42" if item.clause_id == "M1_auth" else f"{item.evidence_id}-{idx}",
                        "evidence_reusability": "SINGLE_USE" if item.clause_id == "M1_auth" else "REUSABLE",
                        "single_use_protected_fencing": True,
                    }
                )
                for item in w
            ]
            barrier.wait(timeout=5)
            res = self._validate(w, commit_op_id=op_id, single_use_store=store)
            return res.admitted

        with ThreadPoolExecutor(max_workers=n_threads) as pool:
            outcomes = list(pool.map(attempt, range(n_threads)))
        self.assertEqual(sum(1 for ok in outcomes if ok), 1, "Single-use evidence must be consumed by strictly 1 operation")

        # Unfenced single-use evidence must also be rejected even without prior consumption
        w_unfenced = self._base_witnesses()
        w_unfenced[0] = CoverageWitness(
            **{
                **w_unfenced[0].__dict__,
                "evidence_reusability": "SINGLE_USE",
                "single_use_protected_fencing": False,
            }
        )
        res_unf = self._validate(w_unfenced, single_use_store=store)
        self.assertFalse(res_unf.admitted)
        self.assertIn("SINGLE_USE_EVIDENCE_UNFENCED:M1_auth", res_unf.reasons)


class TestSCCPreferenceChoice(unittest.TestCase):
    """All 8 required SCC topologies verifying scc_reference vs oracle."""

    def _make_spec_and_proposals(
        self,
        tenet_defs: list[dict[str, Any]],
        fact_values: dict[str, Any],
        cand_names: list[str],
    ):
        doc = {
            "version": "0.2",
            "revision": "scc-test",
            "facts": {"incident": "boolean", "urgent": "boolean"},
            "mandates": [
                {
                    "id": "M-all",
                    "modality": "MAY",
                    "selector": {"principals": ["sre"], "actions": ["*"], "resources": ["*"], "scopes": ["prod"]},
                    "when": {"op": "literal", "type": "boolean", "value": True},
                }
            ],
            "hard_policies": [],
            "tenets": tenet_defs,
            "obligations": [],
        }
        spec = load_governance(doc)
        obs = tuple(
            Observation(f"o-{k}", k, v, T0, resource="r1")
            for k, v in sorted(fact_values.items())
            if v is not None
        )
        snap = Snapshot(id="s1", at=T0, observations=obs)
        props = {}
        cands = {}
        for name in cand_names:
            action = {"principal": "sre", "type": name, "resource": "r1", "scope": "prod"}
            ev = inspect_snapshot(spec, snap, action)
            prop = Proposal(action=action, snapshot=snap)
            props[name] = (prop, ev)
            cands[name] = Candidate("sre", name, "r1", "prod")
        return spec, props, cands

    def _tenet(self, tid: str, pref: str, over: str, fact: str = "incident") -> dict[str, Any]:
        return {
            "id": tid,
            "modality": "SHOULD",
            "when": {"op": "fact", "name": fact},
            "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": pref}]},
            "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": over}]},
            "exceptions": [],
        }

    def test_1_direct_conflict(self) -> None:
        tdefs = [self._tenet("t1", "a", "b"), self._tenet("t2", "b", "a")]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b"])
        ot = [
            OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b", 0),
            OracleTenet("t2", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "b", lambda c: c.action == "a", 0),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.direct_conflicts, [("a", "b")])
        self.assertEqual(r_ref.choice_set, ["a", "b"])

    def test_2_three_way_cycle(self) -> None:
        tdefs = [self._tenet("t1", "a", "b"), self._tenet("t2", "b", "c"), self._tenet("t3", "c", "a")]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b", "c"])
        ot = [
            OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b"),
            OracleTenet("t2", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "b", lambda c: c.action == "c"),
            OracleTenet("t3", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "c", lambda c: c.action == "a"),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b", "c"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.cycles, [["a", "b", "c"]])
        self.assertEqual(r_ref.choice_set, ["a", "b", "c"])

    def test_3_dominated_cycle(self) -> None:
        tdefs = [
            self._tenet("t0", "d", "a"),
            self._tenet("t1", "a", "b"),
            self._tenet("t2", "b", "c"),
            self._tenet("t3", "c", "a"),
        ]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b", "c", "d"])
        ot = [
            OracleTenet("t0", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "d", lambda c: c.action == "a"),
            OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b"),
            OracleTenet("t2", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "b", lambda c: c.action == "c"),
            OracleTenet("t3", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "c", lambda c: c.action == "a"),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b", "c", "d"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.cycles, [["a", "b", "c"]])
        self.assertEqual(r_ref.choice_set, ["d"])

    def test_4_disconnected_components(self) -> None:
        tdefs = [self._tenet("t1", "a", "b"), self._tenet("t2", "c", "d")]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b", "c", "d"])
        ot = [
            OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b"),
            OracleTenet("t2", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "c", lambda c: c.action == "d"),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b", "c", "d"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.choice_set, ["a", "c"])

    def test_5_isolated_incomparable(self) -> None:
        tdefs = [self._tenet("t1", "a", "b")]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b", "z"])
        ot = [OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b")]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b", "z"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.choice_set, ["a", "z"])

    def test_6_unknown_higher_precedence_tenet_blocks_certainty(self) -> None:
        tdefs = [
            self._tenet("t_low", "a", "b", fact="incident"),
            self._tenet("t_high", "b", "a", fact="urgent"),
        ]
        facts = {"incident": True, "urgent": None}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b"])
        ot = [
            OracleTenet("t_low", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b", precedence=1),
            OracleTenet("t_high", "SHOULD", lambda f: f["urgent"], (), lambda c: c.action == "b", lambda c: c.action == "a", precedence=10),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props, precedence_map={"t_low": 1, "t_high": 10})
        r_ora = oracle_preference_choice(cands, ["a", "b"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.edges, [])
        self.assertEqual(r_ref.unknown_pairs, [("a", "b")])
        self.assertEqual(r_ref.choice_set, ["a", "b"])

    def test_7_unauthorized_preferred_excluded(self) -> None:
        tdefs = [self._tenet("t1", "unauth", "a"), self._tenet("t2", "a", "b")]
        facts = {"incident": True, "urgent": False}
        spec, props, cands = self._make_spec_and_proposals(tdefs, facts, ["a", "b"])
        ot = [
            OracleTenet("t1", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "unauth", lambda c: c.action == "a"),
            OracleTenet("t2", "SHOULD", lambda f: f["incident"], (), lambda c: c.action == "a", lambda c: c.action == "b"),
        ]
        r_ref = evaluate_scc_over_kedgespec(spec, props)
        r_ora = oracle_preference_choice(cands, ["a", "b"], facts, ot)
        self.assertEqual(r_ref, r_ora)
        self.assertEqual(r_ref.choice_set, ["a"])

    def test_8_empty_and_singleton_domains(self) -> None:
        tdefs = [self._tenet("t1", "a", "b")]
        facts = {"incident": True, "urgent": False}
        spec, props_empty, _ = self._make_spec_and_proposals(tdefs, facts, [])
        self.assertEqual(evaluate_scc_over_kedgespec(spec, props_empty).choice_set, [])
        spec2, props_one, _ = self._make_spec_and_proposals(tdefs, facts, ["a"])
        self.assertEqual(evaluate_scc_over_kedgespec(spec2, props_one).choice_set, ["a"])


class TestObligationTiming(unittest.TestCase):
    """Revision 5 Section 5.5: All 9 required obligation timing & epistemic tests +
    pre-trigger/duplicate/completeness/KedgeSpec compatibility."""

    def test_1_fulfillment_exactly_at_deadline(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        ok, tag = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-1",
            subject="sre", outcome="verify_health",
            t_occ=T0 + timedelta(seconds=300),
            t_issue=T0 + timedelta(seconds=300),
            t_ingest=T0 + timedelta(seconds=301),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "TIMELY_FULFILLED")
        self.assertEqual(d.fulfillment_status, "TIMELY_FULFILLED")
        self.assertEqual(tr.trace_compliance(trace_completed=True), "COMPLETED_COMPLIANT_TRACE")

    def test_2_no_actions_following_trigger_yields_overdue_unverified_not_confirmed_nonfulfillment(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        self.assertEqual(d.operational_status, "PENDING")
        self.assertEqual(tr.trace_compliance(trace_completed=False), "ESTABLISHED_COMPLIANT_PREFIX")
        # Terminating before duty resolves is INCONCLUSIVE, NOT completed compliant!
        self.assertEqual(tr.trace_compliance(trace_completed=True), "INCONCLUSIVE_TRACE")
        # Advancing clock well past deadline MUST NOT fabricate CONFIRMED_NONFULFILLMENT!
        tr.clock_tick(T0 + timedelta(seconds=3600))
        self.assertEqual(d.operational_status, "OVERDUE_UNVERIFIED")
        self.assertEqual(d.fulfillment_status, "UNKNOWN")
        self.assertFalse(d.historical_fulfillment_violation)
        self.assertTrue(d.overdue_alert_recorded)
        self.assertEqual(tr.trace_compliance(trace_completed=False), "OVERDUE_UNRESOLVED")
        self.assertEqual(tr.trace_compliance(trace_completed=True), "INCONCLUSIVE_TRACE")

    def test_3_late_evidence_establishing_timely_fulfillment(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        tr.clock_tick(T0 + timedelta(seconds=420))
        self.assertEqual(d.operational_status, "OVERDUE_UNVERIFIED")
        self.assertEqual(d.fulfillment_status, "UNKNOWN")
        ok, tag = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-late-arr",
            subject="sre", outcome="verify_health",
            t_occ=T0 + timedelta(seconds=280),
            t_issue=T0 + timedelta(seconds=285),
            t_ingest=T0 + timedelta(seconds=450),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "CORRECTED_TIMELY_AFTER_OVERDUE")
        self.assertEqual(d.fulfillment_status, "TIMELY_FULFILLED")
        self.assertEqual(d.evidence_delivery_status, "DELIVERED_LATE")
        self.assertTrue(d.overdue_alert_recorded)  # Historical overdue alert preserved!
        self.assertFalse(d.historical_fulfillment_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=True), "COMPLETED_COMPLIANT_TRACE")

    def test_4_late_actual_fulfillment_preserves_violation(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        ok, tag = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-late",
            subject="sre", outcome="verify_health",
            t_occ=T0 + timedelta(seconds=350),
            t_issue=T0 + timedelta(seconds=350),
            t_ingest=T0 + timedelta(seconds=351),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "LATE_FULFILLED")
        self.assertEqual(d.fulfillment_status, "LATE_FULFILLED")
        self.assertTrue(d.historical_fulfillment_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=True), "ESTABLISHED_NONCOMPLIANT_PREFIX")

    def test_5_missing_evidence_without_delivery_obligation(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
            evidence_delivery_deadline_sec=None,
        )
        tr.clock_tick(T0 + timedelta(seconds=600))
        self.assertEqual(d.fulfillment_status, "UNKNOWN")
        self.assertEqual(d.evidence_delivery_status, "AWAITING_EVIDENCE")
        self.assertFalse(d.historical_fulfillment_violation)
        self.assertFalse(d.historical_delivery_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=False), "OVERDUE_UNRESOLVED")
        self.assertEqual(tr.trace_compliance(trace_completed=True), "INCONCLUSIVE_TRACE")

    def test_6_missing_evidence_under_explicit_delivery_obligation(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
            evidence_delivery_deadline_sec=360,
            completeness_assumption_qualified=False,
        )
        tr.clock_tick(T0 + timedelta(seconds=400))
        # Delivery deadline independently violated, WITHOUT falsely declaring underlying fulfillment failed!
        self.assertEqual(d.evidence_delivery_status, "DELIVERY_VIOLATED")
        self.assertTrue(d.historical_delivery_violation)
        self.assertEqual(d.fulfillment_status, "UNKNOWN")
        self.assertFalse(d.historical_fulfillment_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=False), "ESTABLISHED_NONCOMPLIANT_PREFIX")

        # Contrasting case: explicit qualified completeness assumption DOES make missing evidence conclusive
        tr_comp = ObligationTracker()
        d_comp = tr_comp.effect_committed(
            trigger_effect_id="rcpt-2", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
            evidence_delivery_deadline_sec=360,
            completeness_assumption_qualified=True,
        )
        tr_comp.clock_tick(T0 + timedelta(seconds=400))
        self.assertEqual(d_comp.fulfillment_status, "CONFIRMED_NONFULFILLMENT")
        self.assertTrue(d_comp.historical_fulfillment_violation)

    def test_7_authoritatively_established_nonfulfillment(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        ok, tag = tr.authoritative_nonfulfillment_observed(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="audit-log-complete-no-verify",
            t_assess=T0 + timedelta(seconds=310),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "CONFIRMED_NONFULFILLMENT")
        self.assertEqual(d.fulfillment_status, "CONFIRMED_NONFULFILLMENT")
        self.assertTrue(d.historical_fulfillment_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=True), "ESTABLISHED_NONCOMPLIANT_PREFIX")

    def test_8_delayed_reconciliation_of_triggering_commitment(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300,
            t_assess=T0 + timedelta(seconds=400),
        )
        # Anchored to t_commit, NOT t_assess; clock alone sets OVERDUE_UNVERIFIED (not CONFIRMED_NONFULFILLMENT)
        self.assertEqual(d.t_deadline, T0 + timedelta(seconds=300))
        self.assertEqual(d.operational_status, "OVERDUE_UNVERIFIED")
        self.assertEqual(d.fulfillment_status, "UNKNOWN")

    def test_9_authorized_discharge_after_confirmed_violation_preserves_history(self) -> None:
        tr = ObligationTracker()
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        tr.authoritative_nonfulfillment_observed(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="audit-nonful",
            t_assess=T0 + timedelta(seconds=320),
        )
        self.assertTrue(tr.authorized_discharge("rcpt-1", "O1", "op-admin", T0 + timedelta(seconds=420)))
        self.assertEqual(d.operational_status, "DISCHARGED")
        self.assertTrue(d.historical_fulfillment_violation)
        self.assertEqual(tr.trace_compliance(trace_completed=True), "ESTABLISHED_NONCOMPLIANT_PREFIX")

    def test_duplicate_commit_and_pre_trigger_rejection_and_kedgespec_m1(self) -> None:
        tr = ObligationTracker()
        d1 = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        d2 = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0 + timedelta(seconds=5),
        )
        self.assertIs(d1, d2)

        ok_pre, r_pre = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-pre",
            subject="sre", outcome="verify_health",
            t_occ=T0 - timedelta(seconds=10), t_issue=T0 - timedelta(seconds=5), t_ingest=T0 + timedelta(seconds=1),
        )
        self.assertFalse(ok_pre)
        self.assertEqual(r_pre, "IMPERMISSIBLE_PRE_TRIGGER_EVIDENCE")

        # KedgeSpec M1 inclusive boundary check
        doc = {
            "version": "0.2", "revision": "ob-compat", "facts": {}, "mandates": [], "hard_policies": [], "tenets": [],
            "obligations": [
                {
                    "id": "O1-verify",
                    "trigger": {"principals": ["sre"], "actions": ["restart_instance"], "resources": ["*"], "scopes": ["prod"]},
                    "outcome": "verify_health", "deadline_seconds": 300,
                    "responsible": {"event_principal": True}, "violation_disposition": "escalate",
                }
            ],
        }
        spec = load_governance(doc)
        prof = JudgmentProfile(
            version="0.2", plane="reference",
            issuer=Issuer(id="test", kind="reference_evaluator"),
            assurance="REFERENCE_EVALUATION",
        )
        ev = Event(id="e1", action={"principal": "sre", "type": "restart_instance", "resource": "i1", "scope": "prod"}, at=T0)
        ful = Fulfillment(id="f1", trigger="e1", subject="sre", outcome="verify_health", at=T0 + timedelta(seconds=300))
        trace = Trace(id="t1", at=T0 + timedelta(seconds=305), events=(ev,), fulfillments=(ful,), completed=True)
        self.assertEqual(ks_evaluate_trace(spec, trace, prof)[-1].verdict, Verdict.SATISFIED)


class TestReservationCorrespondence(unittest.TestCase):
    """Revision 5 Section 6: 8-field reservation identity, receipt quantity
    correspondence, idempotent vs rejected vs conflicting op_id, fencing, contraction."""

    def _ident(self, op_id: str, res_id: str, qty: int, digest: str = "sha256:op") -> ReservationIdentity:
        return ReservationIdentity(
            reservation_id=f"resv-{op_id}",
            unique_op_id=op_id,
            operation_content_digest=digest,
            principal="sre-agent",
            authority_epoch=3,
            resource_id=res_id,
            resource_incarnation="inc-1",
            budget_id="disruption",
            quantity=qty,
            accounting_epoch=1,
        )

    def test_eight_field_guards_receipt_correspondence_and_replay_semantics(self) -> None:
        m = BoundedReservationModel(budget_id="disruption", cap=3, accounting_epoch=1)
        id1 = self._ident("op-1", "i1", 2, "sha256:i1")

        # 1. Reserve + exact idempotent replay vs conflicting op_id reuse
        self.assertEqual(m.reserve(id1, 30, T0), (True, "RESERVED"))
        self.assertEqual(m.reserve(id1, 30, T0), (True, "IDEMPOTENT_REPLAY"))
        id1_conflict = self._ident("op-1", "i2", 2, "sha256:i2")
        self.assertEqual(m.reserve(id1_conflict, 30, T0), (False, "CONFLICTING_OP_ID_REUSE"))

        # 2. BeginEffect + post-dispatch TTL non-release + terminal non-commit fencing
        self.assertEqual(m.begin_effect(id1, T0 + timedelta(seconds=1)), (True, "EFFECT_PENDING"))
        self.assertEqual(m.begin_effect(id1, T0 + timedelta(seconds=2)), (True, "IDEMPOTENT_REPLAY"))
        self.assertEqual(m.expire_unused(T0 + timedelta(seconds=60)), 0)
        self.assertEqual(m.active_liability, 2)
        self.assertEqual(m.mark_unknown("op-1"), (True, "OUTCOME_UNKNOWN"))
        self.assertEqual(m.expire_unused(T0 + timedelta(seconds=120)), 0)
        self.assertEqual(
            m.release_unknown(id1, terminal_non_commit_fenced=False),
            (False, "NON_FENCED_SNAPSHOT_RELEASE_FORBIDDEN"),
        )
        self.assertEqual(m.release_unknown(id1, terminal_non_commit_fenced=True), (True, "RELEASED"))
        self.assertEqual(m.active_liability, 0)
        rcpt1 = CommitReceipt("r1", "op-1", "sha256:i1", "i1", "inc-1", committed_quantity=2)
        self.assertEqual(m.commit(rcpt1), (False, "OPERATION_TERMINALLY_FENCED"))

        # 3. Receipt quantity <= reserved quantity & binding checks
        id2 = self._ident("op-2", "i2", 2, "sha256:i2")
        self.assertEqual(m.reserve(id2, 30, T0), (True, "RESERVED"))
        self.assertEqual(m.begin_effect(id2, T0 + timedelta(seconds=1)), (True, "EFFECT_PENDING"))
        # Receipt claiming committed_quantity > reserved quantity MUST fail
        bad_qty = CommitReceipt("r2-bad", "op-2", "sha256:i2", "i2", "inc-1", committed_quantity=3)
        self.assertEqual(m.commit(bad_qty), (False, "COMMITTED_QUANTITY_EXCEEDS_RESERVED"))
        # Receipt with wrong resource/digest MUST fail
        bad_res = CommitReceipt("r2-res", "op-2", "sha256:i2", "i99", "inc-1", committed_quantity=2)
        self.assertEqual(m.commit(bad_res), (False, "RECEIPT_BINDING_MISMATCH"))
        # Valid receipt commits; exact replay returns IDEMPOTENT_REPLAY; different receipt returns REJECTED_DUPLICATE_TRANSITION
        good_rcpt = CommitReceipt("r2-ok", "op-2", "sha256:i2", "i2", "inc-1", committed_quantity=2)
        self.assertEqual(m.commit(good_rcpt), (True, "COMMITTED"))
        self.assertEqual(m.commit(good_rcpt), (True, "IDEMPOTENT_REPLAY"))
        second_distinct = CommitReceipt("r2-second", "op-2", "sha256:i2", "i2", "inc-1", committed_quantity=2)
        self.assertEqual(m.commit(second_distinct), (False, "REJECTED_DUPLICATE_TRANSITION"))
        # Physical occupancy <= active accounted liabilities <= budget capacity
        self.assertLessEqual(m.physical_occupancy, m.active_liability)
        self.assertLessEqual(m.active_liability, m.cap)

        # 4. Capacity contraction (reject vs drain) & verified recovery
        self.assertEqual(m.contract_capacity(1, mode="reject"), "REJECTED_EXCEEDS_ACTIVE_LIABILITY")
        self.assertEqual(m.contract_capacity(1, mode="drain"), "DRAINING")
        self.assertEqual(m.drain_watermark, 2)
        self.assertTrue(m.invariant_holds())
        id3 = self._ident("op-3", "i3", 1, "sha256:i3")
        self.assertEqual(m.reserve(id3, 30, T0), (False, "CAPACITY_DRAINING"))
        self.assertEqual(m.recover(id2, verified_recovery_receipt=False), (False, "UNVERIFIED_RECOVERY"))
        self.assertEqual(m.recover(id2, verified_recovery_receipt=True), (True, "RECONCILED"))
        self.assertFalse(m.draining)
        self.assertEqual(m.drain_watermark, 1)
        self.assertTrue(m.invariant_holds())
        self.assertEqual(m.reserve(id3, 30, T0), (True, "RESERVED"))
        self.assertTrue(m.invariant_holds())

    def test_proposition3_dynamic_draining_watermark_monotonic_convergence(self) -> None:
        """Rev 7 Prop. 3: Dynamic capacity contraction B=5 -> B'=2 preserves
        sum(q_j) <= max(B_t, W_t) and strictly decreases W_t across Release/Recover."""
        m = BoundedReservationModel(budget_id="disruption", cap=5, accounting_epoch=1)
        id1 = self._ident("op-d1", "i1", 2, "sha256:d1")
        id2 = self._ident("op-d2", "i2", 2, "sha256:d2")
        id3 = self._ident("op-d3", "i3", 1, "sha256:d3")
        for ident in (id1, id2, id3):
            self.assertEqual(m.reserve(ident, 30, T0), (True, "RESERVED"))
            self.assertTrue(m.invariant_holds())
        self.assertEqual(m.active_liability, 5)
        self.assertEqual(m.begin_effect(id1, T0 + timedelta(seconds=1)), (True, "EFFECT_PENDING"))
        self.assertEqual(
            m.commit(CommitReceipt("rd1", "op-d1", "sha256:d1", "i1", "inc-1", 2)),
            (True, "COMMITTED"),
        )
        self.assertEqual(m.begin_effect(id2, T0 + timedelta(seconds=1)), (True, "EFFECT_PENDING"))
        self.assertEqual(m.mark_unknown("op-d2"), (True, "OUTCOME_UNKNOWN"))

        # Contract B: 5 -> 2 in draining mode; W_t starts at 5 > B'=2
        self.assertEqual(m.contract_capacity(2, mode="drain"), "DRAINING")
        self.assertTrue(m.draining)
        self.assertEqual(m.cap, 2)
        self.assertEqual(m.drain_watermark, 5)
        self.assertEqual(m.effective_bound, 5)
        self.assertTrue(m.invariant_holds())

        # New reservations MUST be blocked while draining
        id4 = self._ident("op-d4", "i4", 1, "sha256:d4")
        self.assertEqual(m.reserve(id4, 30, T0 + timedelta(seconds=2)), (False, "CAPACITY_DRAINING"))

        # Step 1: Unused TTL expiry on id3 reduces active liability 5 -> 4, tightening W_t 5 -> 4
        self.assertEqual(m.expire_unused(T0 + timedelta(seconds=31)), 1)
        self.assertEqual(m.active_liability, 4)
        self.assertEqual(m.drain_watermark, 4)
        self.assertTrue(m.draining)
        self.assertTrue(m.invariant_holds())

        # Step 2: Fenced non-commit release on id2 reduces active liability 4 -> 2 <= B'=2, exiting draining
        self.assertEqual(m.release_unknown(id2, terminal_non_commit_fenced=True), (True, "RELEASED"))
        self.assertEqual(m.active_liability, 2)
        self.assertFalse(m.draining)
        self.assertEqual(m.drain_watermark, 2)
        self.assertEqual(m.effective_bound, 2)
        self.assertTrue(m.invariant_holds())

        # Step 3: Now cap=2 holds directly; q=1 still rejected while 2/2 occupied, succeeds after id1 recovers
        self.assertEqual(m.reserve(id4, 30, T0 + timedelta(seconds=32)), (False, "INSUFFICIENT_CAPACITY"))
        self.assertEqual(m.recover(id1, verified_recovery_receipt=True), (True, "RECONCILED"))
        self.assertEqual(m.active_liability, 0)
        self.assertEqual(m.reserve(id4, 30, T0 + timedelta(seconds=33)), (True, "RESERVED"))
        self.assertTrue(m.invariant_holds())

    def test_proposition3_bounded_model_checker_and_nine_edge_cases(self) -> None:
        """Revision 7 Sec. 4-5: Exhaustive bounded BFS over 12 transitions + substantive transition checks + 4 defective mutants + liveness cases."""
        report = verify_proposition3_bounded_oracle()
        self.assertGreater(report["bounded_states_explored"], 500)
        self.assertGreater(report["transitions_checked"], 5000)
        self.assertEqual(report["safety_invariant_violations"], 0)
        self.assertEqual(report["fixed_cap_drain_violations"], 0)
        self.assertEqual(report["defective_mutants_detected"], 4)
        self.assertTrue(
            report["defective_mutants"]["mutant_1_excessive_admit_recompute_watermark"]["tautological_L_le_W_holds"]
        )
        self.assertTrue(
            report["defective_mutants"]["mutant_1_excessive_admit_recompute_watermark"]["detected_by_strengthened_oracle"]
        )
        cex = report["edge_case_traces"]["counterexample_release_exceeds_excess"]
        self.assertEqual(cex["after"]["L"], 1)
        self.assertEqual(cex["after"]["X"], 0)
        self.assertEqual(cex["after"]["W"], 3)
        self.assertTrue(cex["confirms_delta_W_lt_q"])
        self.assertTrue(
            report["edge_case_traces"]["case_4_unknown_blocks_expiry_and_liveness_cex"][
                "remains_draining_without_progress_assumption"
            ]
        )
        self.assertTrue(
            report["edge_case_traces"]["case_4b_unresolved_below_capacity_terminates"][
                "draining_terminated_despite_unresolved_hold"
            ]
        )
        self.assertTrue(
            report["edge_case_traces"]["case_5b_expansion_terminates_without_reaching_original_B0"][
                "confirms_L_gt_B0_at_termination"
            ]
        )


class TestLemma1ConcreteDischargeAndTheorem1Vectors10(unittest.TestCase):
    """Sections 3 & 4.1: Concrete-edge Lemma 1 discharge across all 7 classes and
    all 10 adversarial Theorem 1 proof-regression vectors cross-checked on native + oracle."""

    def _state(self, **overrides) -> ConcreteGlobalState:
        base = dict(
            target_versions={"i1": ("inc-1", 0, True)},
            history=frozenset({"ev-past-1"}),
            auth_epochs={"prod-fleet": 7},
            revoked_epochs={"prod-fleet": frozenset()},
            reservations={"op-1": ("resv-1", "disruption", 4, 2, "msid-v1")},
            active_msid="msid-v1",
            clock_sec=10.0,
            lease_revoked=frozenset(),
        )
        base.update(overrides)
        return ConcreteGlobalState(**base)

    def test_all_seven_classes_concrete_edge_discharge(self) -> None:
        # 1. Immutable operation binding (invariant under arbitrary state mutations)
        z0 = self._state()
        z1 = self._state(clock_sec=99.0, auth_epochs={"prod-fleet": 9})
        r1 = verify_lemma1_concrete_trace(
            "immutable_operation_binding", lambda _z: True, [z0, z1], ["MutateAll"], 0, immutable_ast_verified=True
        )
        self.assertTrue(r1["premise_discharged"] and r1["concrete_preserved"] and r1["lemma1_implication_holds"])
        r1_unv = verify_lemma1_concrete_trace(
            "immutable_operation_binding", lambda _z: True, [z0, z1], ["MutateAll"], 0, immutable_ast_verified=False
        )
        self.assertFalse(r1_unv["premise_discharged"])

        # 2. Monotonic historical evidence (append-only preserves vs truncation breaks)
        z2 = self._state(history=frozenset({"ev-past-1", "ev-past-2"}))
        r2 = verify_lemma1_concrete_trace(
            "monotonic_historical_evidence",
            lambda z: "ev-past-1" in z.history,
            [z0, z2],
            ["AppendEvent"],
            0,
            history_append_only=True,
        )
        self.assertTrue(r2["premise_discharged"] and r2["concrete_preserved"])
        z2_trunc = self._state(history=frozenset())
        r2_bad = verify_lemma1_concrete_trace(
            "monotonic_historical_evidence",
            lambda z: "ev-past-1" in z.history,
            [z0, z2_trunc],
            ["HistoryTruncate"],
            0,
            history_append_only=True,
        )
        self.assertFalse(r2_bad["premise_discharged"])
        self.assertEqual(r2_bad["concrete_invalidating_edges"], [(1, "HistoryTruncate")])

        # 3. Non-revocable lease: ClockAdvance is statically potentially invalidating,
        #    yet concretely preserving when t <= t_exp - skew and concretely invalidating when t > t_exp - skew!
        lease_pred = lambda z: ("lease-1" not in z.lease_revoked) and (z.clock_sec <= 20.0 - 2.0)
        z_ok = self._state(clock_sec=17.0)
        r3_ok = verify_lemma1_concrete_trace(
            "non_revocable_lease",
            lease_pred,
            [z0, z_ok],
            ["ClockAdvance"],
            0,
            lease_id="lease-1",
            lease_exp_sec=20.0,
            clock_skew_sec=2.0,
            lease_non_revocable_contract=True,
        )
        self.assertTrue(r3_ok["premise_discharged"] and r3_ok["concrete_preserved"])
        self.assertEqual(r3_ok["static_potentially_invalidating_labels_seen"], ["ClockAdvance"])
        self.assertEqual(r3_ok["concrete_invalidating_edges"], [])

        z_exp = self._state(clock_sec=19.0)
        r3_exp = verify_lemma1_concrete_trace(
            "non_revocable_lease",
            lease_pred,
            [z0, z_exp],
            ["ClockAdvance"],
            0,
            lease_id="lease-1",
            lease_exp_sec=20.0,
            clock_skew_sec=2.0,
            lease_non_revocable_contract=True,
        )
        self.assertFalse(r3_exp["premise_discharged"])
        self.assertEqual(r3_exp["concrete_invalidating_edges"], [(1, "ClockAdvance")])

        # 4. Revocable authority: alpha_validated == alpha_fence == alpha_commit
        auth_pred = lambda z: z.auth_epochs["prod-fleet"] == 7 and 7 not in z.revoked_epochs["prod-fleet"]
        r4_ok = verify_lemma1_concrete_trace(
            "revocable_authority",
            auth_pred,
            [z0, z0],
            ["UnrelatedTick"],
            0,
            authority_domain="prod-fleet",
            alpha_validated=7,
            alpha_fence=7,
            expected_msid="msid-v1",
        )
        self.assertTrue(r4_ok["premise_discharged"] and r4_ok["concrete_preserved"])

        # 5. Coordinated reservation
        resv_pred = lambda z: ("op-1" in z.reservations and z.reservations["op-1"][3] >= 2 and z.reservations["op-1"][2] == 4)
        r5_ok = verify_lemma1_concrete_trace(
            "coordinated_reservation",
            resv_pred,
            [z0, z0],
            ["UnrelatedOp"],
            0,
            expected_op_id="op-1",
            expected_budget_id="disruption",
            expected_accounting_epoch=4,
            required_quantity=2,
            expected_msid="msid-v1",
        )
        self.assertTrue(r5_ok["premise_discharged"] and r5_ok["concrete_preserved"])

        # 6-7. Admission-time revalidation & atomic target predicate (empty suffix l_k = n)
        r6_ok = verify_lemma1_concrete_trace(
            "admission_time_revalidation", auth_pred, [z0, z0], ["PriorStep"], 1, evaluated_at_commit_boundary=True
        )
        self.assertTrue(r6_ok["premise_discharged"] and r6_ok["concrete_preserved"])
        tgt_pred = lambda z: z.target_versions["i1"] == ("inc-1", 0, True)
        r7_ok = verify_lemma1_concrete_trace(
            "atomic_target_predicate", tgt_pred, [z0, z0], ["PriorStep"], 1, atomic_target_checked_at_commit=True
        )
        self.assertTrue(r7_ok["premise_discharged"] and r7_ok["concrete_preserved"])

    def test_all_ten_adversarial_theorem1_vectors_native_and_oracle(self) -> None:
        """Section 4.1: All 10 adversarial proof-regression vectors checked on both oracle & native 0.8.0a4."""
        from kedgespec.execution.witnesses import (
            CoverageWitness as NativeWitness,
            ExpectedReservation as NativeExpResv,
            validate_runtime_witnesses as native_validate,
        )

        qprovs = {
            ("cedar", "4.12.2"): frozenset({"c_auth", "c_lease", "c_cont"}),
            ("coord", "0.8.0a4"): frozenset({"c_resv"}),
            ("target", "0.8.0a4"): frozenset({"c_tgt"}),
        }
        issuers = frozenset({"iss"})

        def _nw(**kw) -> NativeWitness:
            base = dict(
                clause_id="c_auth", rule_id="M1", mandatory_semantic_id="msid-v1",
                action_descriptor_id="act-restart", operation_content_digest="sha256:op",
                unique_operation_id="op-1", idempotency_scope="idem-1",
                resource_id="i1", resource_incarnation="inc-1", principal="sre-agent",
                provider_id="cedar", provider_version="4.12.2", authority_epoch=8,
                evidence_id="ev-1", trusted_issuer="iss", preservation_class="revocable_authority",
                consistency_boundary="b1", t_eval=T0,
                authenticated_favorable_verdict=True, evidence_integrity_verified=True,
                last_valid_index=0, commit_index=1, fenced_epoch_at_commit=8,
            )
            base.update(kw)
            return NativeWitness(**base)

        def _common(**kw) -> dict[str, Any]:
            base = dict(
                commit_op_id="op-1", commit_content_digest="sha256:op",
                commit_resource_id="i1", commit_resource_incarnation="inc-1",
                commit_mandatory_semantic_id="msid-v1", commit_authority_epoch=8,
                commit_boundary="b1", t_eff=T0 + timedelta(seconds=5),
                qualified_providers=qprovs, trusted_issuers=issuers,
                authority_source_authoritative=True,
            )
            base.update(kw)
            return base

        # V1: Favorable eval at epoch 7, revocation to 8, fence=8 without reevaluation -> REJECT
        z7 = self._state(auth_epochs={"prod-fleet": 7})
        z8 = self._state(auth_epochs={"prod-fleet": 8}, revoked_epochs={"prod-fleet": frozenset({7})})
        o1 = verify_lemma1_concrete_trace(
            "revocable_authority", lambda z: 7 not in z.revoked_epochs["prod-fleet"],
            [z7, z8], ["AuthorityRevoke"], 0, alpha_validated=7, alpha_fence=8,
        )
        n1 = native_validate(["c_auth"], [_nw(authority_epoch=7, fenced_epoch_at_commit=8)], **_common(commit_authority_epoch=8))
        self.assertFalse(o1["premise_discharged"])
        self.assertFalse(n1.admitted)
        self.assertIn("VALIDATED_EPOCH_MISMATCH:c_auth", n1.reasons)

        # V2: Favorable eval at epoch 7 followed by successful reevaluation at epoch 8 -> ADMIT
        o2 = verify_lemma1_concrete_trace(
            "revocable_authority", lambda z: z.auth_epochs["prod-fleet"] == 8 and 8 not in z.revoked_epochs["prod-fleet"],
            [z7, z8], ["AuthorityRevoke"], 1, alpha_validated=8, alpha_fence=8,
        )
        n2 = native_validate(
            ["c_auth"],
            [_nw(authority_epoch=8, fenced_epoch_at_commit=8, last_valid_index=1, commit_index=1, revalidated_at_commit=True, revalidation_state="SUCCEEDED")],
            **_common(commit_authority_epoch=8),
        )
        self.assertTrue(o2["premise_discharged"] and o2["concrete_preserved"])
        self.assertTrue(n2.admitted, n2.reasons)

        # V3: Locally cached target epoch older than authoritative epoch -> REJECT
        o3 = verify_lemma1_concrete_trace(
            "revocable_authority", lambda z: True, [z7, z7], ["Noop"], 0,
            alpha_validated=7, alpha_fence=7, commit_epoch_authoritative=False,
        )
        n3 = native_validate(
            ["c_auth"], [_nw(authority_epoch=7, fenced_epoch_at_commit=7)],
            **_common(commit_authority_epoch=7, authority_source_authoritative=False),
        )
        self.assertFalse(o3["premise_discharged"])
        self.assertFalse(n3.admitted)

        # V4: Authority epoch rollback or reuse -> REJECT
        o4 = verify_lemma1_concrete_trace(
            "revocable_authority", lambda z: z.auth_epochs["prod-fleet"] == 7,
            [z8, z7], ["AuthorityEpochRollback"], 0, alpha_validated=7, alpha_fence=7,
        )
        n4 = native_validate(
            ["c_auth"], [_nw(authority_epoch=7, fenced_epoch_at_commit=7)],
            **_common(commit_authority_epoch=7, min_authority_epoch=8),
        )
        self.assertFalse(o4["premise_discharged"])
        self.assertFalse(n4.admitted)

        # V5: Reservation with correct op_id but insufficient quantity -> REJECT
        o5 = verify_lemma1_concrete_trace(
            "coordinated_reservation", lambda z: z.reservations["op-1"][3] >= 3,
            [z7, z7], ["Noop"], 0, expected_op_id="op-1", expected_budget_id="disruption",
            expected_accounting_epoch=4, required_quantity=3, expected_msid="msid-v1",
        )
        n5 = native_validate(
            ["c_resv"],
            [_nw(clause_id="c_resv", rule_id="H2", provider_id="coord", provider_version="0.8.0a4",
                 preservation_class="coordinated_reservation", active_reservation_bound_op_id="op-1",
                 budget_id="disruption", accounting_epoch=4, reserved_quantity=2)],
            **_common(expected_reservations={"c_resv": NativeExpResv("disruption", 4, 3)}),
        )
        self.assertFalse(o5["premise_discharged"])
        self.assertFalse(n5.admitted)

        # V6: Reservation with correct quantity but incompatible accounting epoch -> REJECT
        o6 = verify_lemma1_concrete_trace(
            "coordinated_reservation", lambda z: z.reservations["op-1"][2] == 5,
            [z7, z7], ["Noop"], 0, expected_op_id="op-1", expected_budget_id="disruption",
            expected_accounting_epoch=5, required_quantity=2, expected_msid="msid-v1",
        )
        n6 = native_validate(
            ["c_resv"],
            [_nw(clause_id="c_resv", rule_id="H2", provider_id="coord", provider_version="0.8.0a4",
                 preservation_class="coordinated_reservation", active_reservation_bound_op_id="op-1",
                 budget_id="disruption", accounting_epoch=4, reserved_quantity=2)],
            **_common(expected_reservations={"c_resv": NativeExpResv("disruption", 5, 2)}),
        )
        self.assertFalse(o6["premise_discharged"])
        self.assertFalse(n6.admitted)

        # V7 & V8: Lease-preserving vs lease-expiring ClockAdvance -> ADMIT vs REJECT
        z_l0 = self._state(clock_sec=10.0)
        z_l_ok = self._state(clock_sec=15.0)
        z_l_exp = self._state(clock_sec=19.0)
        lpred = lambda z: z.clock_sec <= 18.0
        o7 = verify_lemma1_concrete_trace(
            "non_revocable_lease", lpred, [z_l0, z_l_ok], ["ClockAdvance"], 0,
            lease_id="L1", lease_exp_sec=20.0, clock_skew_sec=2.0, lease_non_revocable_contract=True,
        )
        n7 = native_validate(
            ["c_lease"],
            [_nw(clause_id="c_lease", preservation_class="non_revocable_lease",
                 t_valid_until=T0 + timedelta(seconds=10), clock_skew_bound_sec=2.0,
                 lease_non_revocable_contract=True)],
            **_common(t_eff=T0 + timedelta(seconds=5)),
        )
        self.assertTrue(o7["premise_discharged"] and o7["concrete_preserved"])
        self.assertTrue(n7.admitted, n7.reasons)

        o8 = verify_lemma1_concrete_trace(
            "non_revocable_lease", lpred, [z_l0, z_l_exp], ["ClockAdvance"], 0,
            lease_id="L1", lease_exp_sec=20.0, clock_skew_sec=2.0, lease_non_revocable_contract=True,
        )
        n8 = native_validate(
            ["c_lease"],
            [_nw(clause_id="c_lease", preservation_class="non_revocable_lease",
                 t_valid_until=T0 + timedelta(seconds=10), clock_skew_bound_sec=2.0,
                 lease_non_revocable_contract=True)],
            **_common(t_eff=T0 + timedelta(seconds=9)),
        )
        self.assertFalse(o8["premise_discharged"])
        self.assertFalse(n8.admitted)

        # V9: Continuous invariant temporarily violated then revalidated -> REJECT
        n9 = native_validate(
            ["c_cont"],
            [_nw(clause_id="c_cont", predicate_kind="continuous_invariant",
                 temporarily_false_before_last_valid=True, last_valid_index=1, commit_index=1,
                 revalidated_at_commit=True, revalidation_state="SUCCEEDED")],
            **_common(),
        )
        self.assertFalse(n9.admitted)
        self.assertIn("CONTINUOUS_INVARIANT_TEMPORARILY_VIOLATED:c_cont", n9.reasons)

        # V10: Individually valid witnesses referring to incompatible commitment boundaries -> REJECT
        n10 = native_validate(
            ["c_auth", "c_tgt"],
            [
                _nw(clause_id="c_auth", consistency_boundary="boundary-A"),
                _nw(clause_id="c_tgt", provider_id="target", provider_version="0.8.0a4",
                    preservation_class="atomic_target_predicate", consistency_boundary="boundary-B",
                    last_valid_index=1, commit_index=1, target_version_checked_atomically=True),
            ],
            **_common(commit_boundary="boundary-A"),
        )
        self.assertFalse(n10.admitted)
        self.assertIn("TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:c_tgt", n10.reasons)


class TestOverlappingSupportAndScopedReuse(unittest.TestCase):
    """Overlapping support sets, expiration precedence, and 9-condition reuse."""

    def test_shared_mandate_distinct_evidence_support_sets(self) -> None:
        m1 = SupportAtom("mandate", "M1", "m1-pin-1")
        e1 = SupportAtom("evidence", "sensor-a", "ea-1", expires_at=T0 + timedelta(seconds=60))
        e2 = SupportAtom("evidence", "sensor-b", "eb-1", expires_at=T0 + timedelta(seconds=600))
        node = OracleJudgmentNode(
            id="J-obs", claim="observation", owner="agent-a", disclosure="SHARED",
            valid_until=T0 + timedelta(seconds=500), support_sets=((m1, e1), (m1, e2)),
        )
        pins = {
            ("mandate", "M1"): ("m1-pin-1", "CURRENT"),
            ("evidence", "sensor-a"): ("ea-1", "CURRENT"),
            ("evidence", "sensor-b"): ("eb-1", "CURRENT"),
        }
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=100), pins), "SUPPORTED")
        self.assertTrue(oracle_can_reuse(node, "agent-b", "observation", T0 + timedelta(seconds=100), pins))

        pins_revoked = {**pins, ("mandate", "M1"): ("m1-pin-2", "REVOKED")}
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=100), pins_revoked), "INVALID")
        self.assertFalse(oracle_can_reuse(node, "agent-b", "observation", T0 + timedelta(seconds=100), pins_revoked))
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=501), pins), "EXPIRED")

    def test_historical_receipt_reusable_as_history_not_permission(self) -> None:
        rcpt = OracleJudgmentNode(
            id="J-rcpt", claim="effect", owner="agent-a", disclosure="SHARED", valid_until=None, support_sets=(),
        )
        self.assertEqual(oracle_node_validity(rcpt, T0 + timedelta(hours=5), {}), "HISTORICAL_PRESERVED")
        self.assertTrue(oracle_can_reuse(rcpt, "agent-b", "historical_evidence", T0 + timedelta(hours=5), {}))
        self.assertFalse(oracle_can_reuse(rcpt, "agent-b", "authorization", T0 + timedelta(hours=5), {}))
        self.assertFalse(oracle_can_reuse(rcpt, "agent-b", "reservation", T0 + timedelta(hours=5), {}))

    def test_agent_rationale_not_reusable_as_verified_fact(self) -> None:
        rat = OracleJudgmentNode(
            id="J-rat", claim="observation", owner="agent-a", disclosure="SHARED",
            valid_until=T0 + timedelta(minutes=10), support_sets=(), assurance="AGENT_REPORTED",
        )
        self.assertFalse(oracle_can_reuse(rat, "agent-b", "observation", T0 + timedelta(minutes=1), {}))


class TestBoundedCedarRefinement(unittest.TestCase):
    """Revision 5 Section 8: Bounded Cedar refinement across full 6,144 states natively."""

    def test_refinement_and_all_five_mutations(self) -> None:
        res = run_refinement_verification()
        self.assertEqual(res["domain_size"], 6144)
        self.assertEqual(res["native_differential_checks"], 6144)
        self.assertEqual(res["native_differential_mismatches"], 0)
        self.assertTrue(res["cases"]["genuine_kedgespec_lowering"]["equivalent_on_bounded_domain"])
        self.assertIsNotNone(res["prohibition_precedence_witness"])
        for mut in (
            "mut_1_dropped_prohibition",
            "mut_2_wrong_threshold_boundary",
            "mut_3_missing_exception",
            "mut_4_authority_expansion",
            "mut_5_hardened_preference",
        ):
            self.assertFalse(res["cases"][mut]["equivalent_on_bounded_domain"], mut)
            cex = res["cases"][mut]["minimal_counterexample"]
            self.assertIsNotNone(cex, mut)
            self.assertTrue(cex["native_confirmed"], mut)


class TestNativeUpstreamCrossChecks(unittest.TestCase):
    """Cross-check upstreamed native KedgeSpec 0.8.0a3 modules against independent oracles."""

    def test_native_static_coverage_matches_oracle(self) -> None:
        from kedgespec.compiler.coverage import (
            ProviderCapabilityContract as NativeProvider,
            StaticClauseSpec as NativeClause,
            check_static_coverage as native_check,
        )

        cl_o = StaticClauseSpec(
            clause_id="h2", rule_id="H2", semantic_fragment="agg",
            required_assurance_profile="P5", state_dependencies=("occ",),
            allowed_preservation_classes=("coordinated_reservation",),
            required_boundary="commit", requires_coordination=True,
        )
        cl_n = NativeClause(**cl_o.__dict__)
        for status, coord in (("QUALIFIED", True), ("SELF_DECLARED_ONLY", True), ("UNKNOWN", True), ("QUALIFIED", False)):
            p_o = ProviderCapabilityContract(
                provider_id="p1", provider_version="0.8",
                supported_fragments=frozenset({"agg"}),
                qualification_status=status, qualified_profiles=frozenset({"P5"}),
                supported_preservation_classes=frozenset({"coordinated_reservation"}),
                supported_boundaries=frozenset({"commit"}),
                has_coordination=coord,
            )
            p_n = NativeProvider(**p_o.__dict__)
            self.assertEqual(check_static_coverage([cl_o], [p_o]).outcome, native_check([cl_n], [p_n]).outcome)

    def test_native_runtime_witnesses_and_obligations_match_oracle(self) -> None:
        from kedgespec.execution.witnesses import (
            CoverageWitness as NativeWitness,
            SingleUseEvidenceStore as NativeStore,
            validate_runtime_witnesses as native_validate,
        )
        from kedgespec.obligations import ObligationAutomaton

        w_kwargs = dict(
            clause_id="c1", rule_id="M1", mandatory_semantic_id="msid-1",
            action_descriptor_id="act-restart", operation_content_digest="sha256:op",
            unique_operation_id="op-1", idempotency_scope="idem-1",
            resource_id="i1", resource_incarnation="inc-1", principal="sre-agent",
            provider_id="cedar", provider_version="4.12.2", authority_epoch=1,
            evidence_id="ev-1", trusted_issuer="iss", preservation_class="revocable_authority",
            consistency_boundary="b1", t_eval=T0,
            authenticated_favorable_verdict=True, evidence_integrity_verified=True,
            fenced_epoch_at_commit=1,
            evidence_reusability="SINGLE_USE", single_use_protected_fencing=True,
        )
        common = dict(
            commit_op_id="op-1", commit_content_digest="sha256:op",
            commit_resource_id="i1", commit_resource_incarnation="inc-1",
            commit_mandatory_semantic_id="msid-1", commit_authority_epoch=1,
            commit_boundary="b1", t_eff=T0 + timedelta(seconds=1),
            required_clause_rules={"c1": "M1"},
            qualified_providers={("cedar", "4.12.2"): frozenset({"c1"})},
            trusted_issuers=frozenset({"iss"}),
        )
        ro = validate_runtime_witnesses(["c1"], [CoverageWitness(**w_kwargs)], single_use_store=SingleUseEvidenceStore(), **common)
        rn = native_validate(["c1"], [NativeWitness(**w_kwargs)], single_use_store=NativeStore(), **common)
        self.assertTrue(ro.admitted and rn.admitted)
        self.assertEqual(ro.admitted, rn.admitted)
        self.assertEqual(ro.reasons, rn.reasons)

        # Cross-check adversarial fail-closed rejection (old epoch 1 with newer fence 2 == commit 2)
        w_bad = {**w_kwargs, "authority_epoch": 1, "fenced_epoch_at_commit": 2, "evidence_reusability": "REUSABLE"}
        c_bad = {**common, "commit_authority_epoch": 2}
        ro_bad = validate_runtime_witnesses(["c1"], [CoverageWitness(**w_bad)], **c_bad)
        rn_bad = native_validate(["c1"], [NativeWitness(**w_bad)], **c_bad)
        self.assertFalse(ro_bad.admitted)
        self.assertFalse(rn_bad.admitted)
        self.assertEqual(ro_bad.reasons, rn_bad.reasons)

        ora = ObligationTracker()
        nat = ObligationAutomaton()
        for tracker in (ora, nat):
            tracker.effect_committed(
                trigger_effect_id="r1", rule_id="O1", responsible="sre-agent",
                required_outcome="verify_health", t_commit=T0, deadline_sec=300,
                t_assess=T0, evidence_delivery_deadline_sec=360,
            )
            tracker.clock_tick(T0 + timedelta(seconds=310))
        self.assertEqual(ora.trace_compliance(), nat.trace_compliance())
        self.assertEqual(ora.trace_compliance(trace_completed=True), nat.trace_compliance(trace_completed=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
