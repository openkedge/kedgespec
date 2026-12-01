"""Executable ACaC Revision 4 Conformance Test Suite.

Verifies:
  - Section 6: 14-field coverage witness & rely-guarantee compatibility across CE1-CE6
  - Section 8: SCC preference choice (scc_reference over KedgeSpec compare vs oracle)
    across all 8 required topologies (direct conflict, 3-way cycle, dominated cycle,
    disconnected components, isolated incomparable, unknown higher-precedence tenet,
    unauthorized alternatives, empty & nonempty domains)
  - Section 9: 7-state, 6-timestamp obligation automaton across all 8 required scenarios
    + compatibility with KedgeSpec's obligations.evaluate_trace
  - Section 10: Reservation operation-bound correspondence, terminal non-commit release,
    post-dispatch TTL non-release, and capacity contraction (reject vs drain)
  - Sections 11-12: Overlapping alternative support sets (shared mandate + distinct
    evidence), expiration precedence, and 9-condition scoped reasoning reuse
  - Section 14: Bounded Cedar refinement verifier (0 counterexamples on genuine,
    exact detection of all 5 corrupted lowerings)
"""

from __future__ import annotations

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import (
    Candidate,
    CoverageWitness,
    ObligationTracker,
    OracleJudgmentNode,
    OracleTenet,
    SupportAtom,
    check_coverage_compatibility,
    oracle_can_reuse,
    oracle_node_validity,
    oracle_preference_choice,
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


class TestCoverageCompatibility(unittest.TestCase):
    """Section 6: Rely-guarantee preservation contracts + 6 counterexamples CE1-CE6."""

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
                active_reservation_bound_op_id="op-uuid-1",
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
                target_version_checked_atomically=True,
            ),
        ]

    def _check(self, witnesses: list[CoverageWitness], **kwargs: Any):
        defaults: dict[str, Any] = dict(
            commit_op_id="op-uuid-1",
            commit_content_digest="sha256:op-i1",
            commit_resource_id="i1",
            commit_resource_incarnation="inc-7",
            commit_mandatory_semantic_id="msid-v1",
            commit_authority_epoch=3,
            commit_boundary="sqlite-tx-1",
            t_eff=T0 + timedelta(seconds=2),
        )
        defaults.update(kwargs)
        return check_coverage_compatibility(["M1_auth", "H2_res", "T_target"], witnesses, **defaults)

    def test_valid_compositional_witnesses_pass(self) -> None:
        res = self._check(self._base_witnesses())
        self.assertTrue(res.compatible, res.reasons)

    def test_ce1_authority_revoked_after_authorization(self) -> None:
        w = self._base_witnesses()
        res = self._check(w, revoked_epochs={3})
        self.assertFalse(res.compatible)
        self.assertIn("AUTHORITY_REVOKED:M1_auth", res.reasons)

    def test_ce2_uncoordinated_capacity_check(self) -> None:
        w = self._base_witnesses()
        w[1] = CoverageWitness(**{**w[1].__dict__, "consistency_boundary": "stateless-snap-only"})
        res = self._check(w)
        self.assertFalse(res.compatible)
        self.assertIn("INCOMPATIBLE_RESERVATION_BOUNDARY:H2_res", res.reasons)

    def test_ce3_operation_parameter_substitution(self) -> None:
        w = self._base_witnesses()
        res = self._check(w, commit_content_digest="sha256:op-i2", commit_resource_id="i2")
        self.assertFalse(res.compatible)
        self.assertIn("CONTENT_DIGEST_MISMATCH:M1_auth", res.reasons)
        self.assertIn("RESOURCE_BINDING_MISMATCH:M1_auth", res.reasons)

    def test_ce4_incompatible_mandatory_revision(self) -> None:
        w = self._base_witnesses()
        res = self._check(w, commit_mandatory_semantic_id="msid-v2")
        self.assertFalse(res.compatible)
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
        res = self._check(w)
        self.assertFalse(res.compatible)
        self.assertIn("HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:M1_auth", res.reasons)

    def test_ce6_locally_valid_clauses_cannot_establish_jointly(self) -> None:
        w = self._base_witnesses()
        w[2] = CoverageWitness(**{**w[2].__dict__, "consistency_boundary": "remote-store-2"})
        res = self._check(w)
        self.assertFalse(res.compatible)
        self.assertIn("TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:T_target", res.reasons)

    def test_unique_op_id_prevents_reservation_replay_same_content(self) -> None:
        w = self._base_witnesses()
        # Same content digest sha256:op-i1, different execution attempt op-uuid-2!
        res = self._check(w, commit_op_id="op-uuid-2")
        self.assertFalse(res.compatible)
        self.assertIn("UNIQUE_OP_ID_MISMATCH:H2_res", res.reasons)
        self.assertIn("RESERVATION_NOT_BOUND_TO_UNIQUE_OP:H2_res", res.reasons)


class TestSCCPreferenceChoice(unittest.TestCase):
    """Section 8: All 8 required SCC topologies verifying scc_reference vs oracle."""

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
        # d -> a, and a -> b -> c -> a: source SCC is {d}, cycle {a,b,c} is dominated!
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
        # t_low (prec=1): a -> b (incident=True)
        # t_high (prec=10): b -> a (urgent=UNKNOWN!)
        # Unknown higher-precedence tenet MUST suppress edge a -> b!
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
        spec, props_empty, cands_empty = self._make_spec_and_proposals(tdefs, facts, [])
        r_empty = evaluate_scc_over_kedgespec(spec, props_empty)
        self.assertEqual(r_empty.choice_set, [])
        spec2, props_one, cands_one = self._make_spec_and_proposals(tdefs, facts, ["a"])
        r_one = evaluate_scc_over_kedgespec(spec2, props_one)
        self.assertEqual(r_one.choice_set, ["a"])


class TestObligationTiming(unittest.TestCase):
    """Section 9: All 8 required obligation timing cases + KedgeSpec compatibility."""

    def test_1_no_actions_after_trigger_violates_on_clock_tick(self) -> None:
        tr = ObligationTracker(evidence_delivery_grace_sec=60)
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        self.assertEqual(d.state, "PENDING")
        tr.clock_tick(T0 + timedelta(seconds=310))
        self.assertEqual(d.state, "OVERDUE_UNVERIFIED")
        self.assertTrue(d.overdue_alert_recorded)
        tr.clock_tick(T0 + timedelta(seconds=370))
        self.assertEqual(d.state, "CONFIRMED_VIOLATION")
        self.assertFalse(tr.trace_historically_compliant())

    def test_2_fulfillment_exactly_at_deadline_timely(self) -> None:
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
        self.assertEqual(d.state, "TIMELY_FULFILLED")
        self.assertTrue(tr.trace_historically_compliant())

    def test_3_late_evidence_of_timely_fulfillment_corrects_assessment(self) -> None:
        tr = ObligationTracker(evidence_delivery_grace_sec=60)
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        tr.clock_tick(T0 + timedelta(seconds=320))
        self.assertEqual(d.state, "OVERDUE_UNVERIFIED")
        self.assertTrue(d.overdue_alert_recorded)
        # Evidence arrives at +340s proving occurrence at +280s (<= 300s deadline!)
        ok, tag = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-late-arr",
            subject="sre", outcome="verify_health",
            t_occ=T0 + timedelta(seconds=280),
            t_issue=T0 + timedelta(seconds=285),
            t_ingest=T0 + timedelta(seconds=340),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "CORRECTED_TIMELY_AFTER_OVERDUE")
        self.assertEqual(d.state, "TIMELY_FULFILLED")
        self.assertTrue(d.overdue_alert_recorded)  # Historical overdue alert preserved!
        self.assertTrue(tr.trace_historically_compliant())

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
        self.assertEqual(d.state, "LATE_FULFILLED")
        self.assertTrue(d.historical_violation_confirmed)
        self.assertFalse(tr.trace_historically_compliant())

    def test_5_duplicate_commit_receipts_idempotent(self) -> None:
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
        self.assertEqual(len(tr.duties), 1)

    def test_6_delayed_commitment_reconciliation_anchors_to_t_commit(self) -> None:
        tr = ObligationTracker(evidence_delivery_grace_sec=60)
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300,
            t_assess=T0 + timedelta(seconds=400),  # reconciled 400s late
        )
        self.assertEqual(d.t_deadline, T0 + timedelta(seconds=300))
        self.assertEqual(d.state, "CONFIRMED_VIOLATION")

    def test_7_invalid_and_pre_trigger_fulfillment_rejected(self) -> None:
        tr = ObligationTracker()
        tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        ok_pre, r_pre = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-pre",
            subject="sre", outcome="verify_health",
            t_occ=T0 - timedelta(seconds=10),
            t_issue=T0 - timedelta(seconds=5),
            t_ingest=T0 + timedelta(seconds=1),
        )
        self.assertFalse(ok_pre)
        self.assertEqual(r_pre, "IMPERMISSIBLE_PRE_TRIGGER_EVIDENCE")

        ok_wrong, r_wrong = tr.fulfillment_received(
            trigger_effect_id="rcpt-1", rule_id="O1", evidence_id="ev-wrong",
            subject="other-agent", outcome="verify_health",
            t_occ=T0 + timedelta(seconds=10),
            t_issue=T0 + timedelta(seconds=10),
            t_ingest=T0 + timedelta(seconds=11),
        )
        self.assertFalse(ok_wrong)
        self.assertEqual(r_wrong, "UNRELATED_OR_MISBOUND_EVIDENCE")

    def test_8_authorized_discharge_after_violation_does_not_erase_trace_noncompliance(self) -> None:
        tr = ObligationTracker(evidence_delivery_grace_sec=60)
        d = tr.effect_committed(
            trigger_effect_id="rcpt-1", rule_id="O1", responsible="sre",
            required_outcome="verify_health", t_commit=T0, deadline_sec=300, t_assess=T0,
        )
        tr.clock_tick(T0 + timedelta(seconds=400))
        self.assertEqual(d.state, "CONFIRMED_VIOLATION")
        self.assertTrue(tr.authorized_discharge("rcpt-1", "O1", "op-admin", T0 + timedelta(seconds=420)))
        self.assertEqual(d.state, "DISCHARGED")
        # Historical trace remains non-compliant even after operator discharge!
        self.assertFalse(tr.trace_historically_compliant())

    def test_kedgespec_evaluate_trace_boundary_compatibility(self) -> None:
        doc = {
            "version": "0.2",
            "revision": "ob-compat",
            "facts": {},
            "mandates": [],
            "hard_policies": [],
            "tenets": [],
            "obligations": [
                {
                    "id": "O1-verify",
                    "trigger": {"principals": ["sre"], "actions": ["restart_instance"], "resources": ["*"], "scopes": ["prod"]},
                    "outcome": "verify_health",
                    "deadline_seconds": 300,
                    "responsible": {"event_principal": True},
                    "violation_disposition": "escalate",
                }
            ],
        }
        spec = load_governance(doc)
        prof = JudgmentProfile(
            version="0.2",
            plane="reference",
            issuer=Issuer(id="test", kind="reference_evaluator"),
            assurance="REFERENCE_EVALUATION",
        )
        # Exact deadline fulfillment matches inclusive occurrence-time convention in KedgeSpec M1
        ev = Event(id="e1", action={"principal": "sre", "type": "restart_instance", "resource": "i1", "scope": "prod"}, at=T0)
        ful = Fulfillment(id="f1", trigger="e1", subject="sre", outcome="verify_health", at=T0 + timedelta(seconds=300))
        trace = Trace(id="t1", at=T0 + timedelta(seconds=305), events=(ev,), fulfillments=(ful,), completed=True)
        judgments = ks_evaluate_trace(spec, trace, prof)
        self.assertEqual(judgments[-1].verdict, Verdict.SATISFIED)


class TestOverlappingSupportAndScopedReuse(unittest.TestCase):
    """Sections 11 & 12: Overlapping support sets, precedence, and 9-condition reuse."""

    def test_shared_mandate_distinct_evidence_support_sets(self) -> None:
        m1 = SupportAtom("mandate", "M1", "m1-pin-1")
        e1 = SupportAtom("evidence", "sensor-a", "ea-1", expires_at=T0 + timedelta(seconds=60))
        e2 = SupportAtom("evidence", "sensor-b", "eb-1", expires_at=T0 + timedelta(seconds=600))
        node = OracleJudgmentNode(
            id="J-obs",
            claim="observation",
            owner="agent-a",
            disclosure="SHARED",
            valid_until=T0 + timedelta(seconds=500),
            support_sets=((m1, e1), (m1, e2)),  # Overlapping shared mandate M1!
        )
        pins = {
            ("mandate", "M1"): ("m1-pin-1", "CURRENT"),
            ("evidence", "sensor-a"): ("ea-1", "CURRENT"),
            ("evidence", "sensor-b"): ("eb-1", "CURRENT"),
        }
        # At T0+100s: e1 expired, e2 still fresh, M1 valid -> SUPPORTED via backup S2
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=100), pins), "SUPPORTED")
        self.assertTrue(oracle_can_reuse(node, "agent-b", "observation", T0 + timedelta(seconds=100), pins))

        # Revoke shared mandate M1 -> BOTH support sets invalidated!
        pins_revoked = {**pins, ("mandate", "M1"): ("m1-pin-2", "REVOKED")}
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=100), pins_revoked), "INVALID")
        self.assertFalse(oracle_can_reuse(node, "agent-b", "observation", T0 + timedelta(seconds=100), pins_revoked))

        # Judgment expiration takes precedence even if both support sets remain valid
        self.assertEqual(oracle_node_validity(node, T0 + timedelta(seconds=501), pins), "EXPIRED")

    def test_historical_receipt_reusable_as_history_not_permission(self) -> None:
        rcpt = OracleJudgmentNode(
            id="J-rcpt",
            claim="effect",
            owner="agent-a",
            disclosure="SHARED",
            valid_until=None,
            support_sets=(),
        )
        self.assertEqual(oracle_node_validity(rcpt, T0 + timedelta(hours=5), {}), "HISTORICAL_PRESERVED")
        self.assertTrue(oracle_can_reuse(rcpt, "agent-b", "historical_evidence", T0 + timedelta(hours=5), {}))
        self.assertFalse(oracle_can_reuse(rcpt, "agent-b", "authorization", T0 + timedelta(hours=5), {}))
        self.assertFalse(oracle_can_reuse(rcpt, "agent-b", "reservation", T0 + timedelta(hours=5), {}))

    def test_agent_rationale_not_reusable_as_verified_fact(self) -> None:
        rat = OracleJudgmentNode(
            id="J-rat",
            claim="observation",
            owner="agent-a",
            disclosure="SHARED",
            valid_until=T0 + timedelta(minutes=10),
            support_sets=(),
            assurance="AGENT_REPORTED",
        )
        self.assertFalse(oracle_can_reuse(rat, "agent-b", "observation", T0 + timedelta(minutes=1), {}))


class TestBoundedCedarRefinement(unittest.TestCase):
    """Section 14: Verify bounded Cedar refinement artifact detects all 5 mutations."""

    def test_refinement_and_all_five_mutations(self) -> None:
        res = run_refinement_verification()
        self.assertEqual(res["domain_size"], 6144)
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


class TestReservationCorrespondence(unittest.TestCase):
    """Section 10: Operation-bound quantity correspondence, terminal non-commit
    release, post-dispatch TTL non-release, and capacity contraction modes."""

    def test_operation_bound_fenced_reservation_and_contraction(self) -> None:
        class BoundedReservationModel:
            def __init__(self, cap: int) -> None:
                self.cap = cap
                self.draining = False
                self.holds: dict[str, dict[str, Any]] = {}
                self.fenced_ops: set[str] = set()
                self.committed_effects: dict[str, int] = {}

            @property
            def active_liability(self) -> int:
                return sum(
                    h["q"]
                    for h in self.holds.values()
                    if h["state"] in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN", "COMMITTED")
                )

            def reserve(self, op_id: str, q: int, ttl_sec: int, now: datetime) -> bool:
                if self.draining or op_id in self.holds:
                    return False
                if self.active_liability + q > self.cap:
                    return False
                self.holds[op_id] = {
                    "q": q,
                    "state": "RESERVED",
                    "expires": now + timedelta(seconds=ttl_sec),
                    "effects_committed": 0,
                }
                return True

            def begin_effect(self, op_id: str, now: datetime) -> bool:
                h = self.holds.get(op_id)
                if not h or h["state"] != "RESERVED" or now >= h["expires"]:
                    return False
                h["state"] = "EFFECT_PENDING"
                return True

            def expire_unused(self, now: datetime) -> int:
                # Never expires EFFECT_PENDING or OUTCOME_UNKNOWN!
                cnt = 0
                for h in self.holds.values():
                    if h["state"] == "RESERVED" and now >= h["expires"]:
                        h["state"] = "RELEASED"
                        cnt += 1
                return cnt

            def mark_unknown(self, op_id: str) -> None:
                h = self.holds[op_id]
                assert h["state"] == "EFFECT_PENDING"
                h["state"] = "OUTCOME_UNKNOWN"

            def commit(self, op_id: str) -> bool:
                # Fenced/cancelled ops can never commit afterward; at-most-once per op_id
                if op_id in self.fenced_ops:
                    return False
                h = self.holds.get(op_id)
                if not h or h["state"] not in ("EFFECT_PENDING", "OUTCOME_UNKNOWN"):
                    return False
                if h["effects_committed"] >= 1:
                    return False
                h["state"] = "COMMITTED"
                h["effects_committed"] = 1
                self.committed_effects[op_id] = h["q"]
                return True

            def release_unknown(self, op_id: str, *, terminal_non_commit_fenced: bool) -> bool:
                h = self.holds.get(op_id)
                if not h or h["state"] != "OUTCOME_UNKNOWN":
                    return False
                if not terminal_non_commit_fenced:
                    return False  # Unsafe snapshot-only non-commit rejected!
                self.fenced_ops.add(op_id)
                h["state"] = "RELEASED"
                return True

            def contract_capacity(self, new_cap: int, *, mode: str) -> str:
                if self.active_liability <= new_cap:
                    self.cap = new_cap
                    self.draining = False
                    return "APPLIED"
                if mode == "reject":
                    return "REJECTED_EXCEEDS_ACTIVE_LIABILITY"
                if mode == "drain":
                    self.cap = new_cap
                    self.draining = True
                    return "DRAINING"
                raise ValueError(mode)

            def recover(self, op_id: str) -> bool:
                h = self.holds.get(op_id)
                if not h or h["state"] != "COMMITTED":
                    return False
                h["state"] = "RECONCILED"
                self.committed_effects.pop(op_id, None)
                if self.draining and self.active_liability <= self.cap:
                    self.draining = False
                return True

        m = BoundedReservationModel(cap=3)
        self.assertTrue(m.reserve("op-1", 2, 30, T0))
        self.assertTrue(m.begin_effect("op-1", T0 + timedelta(seconds=1)))
        # Post-dispatch TTL expiration MUST NOT release EFFECT_PENDING!
        self.assertEqual(m.expire_unused(T0 + timedelta(seconds=60)), 0)
        self.assertEqual(m.active_liability, 2)
        m.mark_unknown("op-1")
        # Post-dispatch TTL expiration MUST NOT release OUTCOME_UNKNOWN!
        self.assertEqual(m.expire_unused(T0 + timedelta(seconds=120)), 0)
        # Non-fenced snapshot release is rejected!
        self.assertFalse(m.release_unknown("op-1", terminal_non_commit_fenced=False))
        self.assertEqual(m.active_liability, 2)
        # Terminal fenced non-commit release succeeds AND prevents subsequent late commit!
        self.assertTrue(m.release_unknown("op-1", terminal_non_commit_fenced=True))
        self.assertEqual(m.active_liability, 0)
        self.assertFalse(m.commit("op-1"))  # Fenced! Cannot commit after release!

        # Operation-bound correspondence: one reservation cannot commit twice
        self.assertTrue(m.reserve("op-2", 2, 30, T0))
        self.assertTrue(m.begin_effect("op-2", T0 + timedelta(seconds=1)))
        self.assertTrue(m.commit("op-2"))
        self.assertFalse(m.commit("op-2"))  # Second effect under same reservation blocked!
        self.assertEqual(sum(m.committed_effects.values()), 2)

        # Capacity contraction: reject vs explicit draining mode
        self.assertEqual(m.contract_capacity(1, mode="reject"), "REJECTED_EXCEEDS_ACTIVE_LIABILITY")
        self.assertEqual(m.cap, 3)
        self.assertEqual(m.contract_capacity(1, mode="drain"), "DRAINING")
        self.assertFalse(m.reserve("op-3", 1, 30, T0))  # Blocked while draining
        self.assertTrue(m.recover("op-2"))
        self.assertFalse(m.draining)  # Exits draining once active_liability <= new_cap
        self.assertTrue(m.reserve("op-3", 1, 30, T0))  # Resumes normally under new limit 1


if __name__ == "__main__":
    unittest.main(verbosity=2)
