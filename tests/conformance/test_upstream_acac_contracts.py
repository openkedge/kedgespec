"""Native tests for upstreamed ACaC contracts: SCC preferences, Procedures 1a-1b,
separated StepObligations automaton, and content-validated policy caching."""

from __future__ import annotations

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.coverage import (
    ProviderCapabilityContract,
    StaticClauseSpec,
    check_static_coverage,
)
from kedgespec.evidence import inspect_snapshot
from kedgespec.execution.admission import AdmissionError, LocalRestart
from kedgespec.execution.evidence import (
    HmacEvidenceVerifier,
    TrustedIssuer,
    attest,
)
from kedgespec.execution.operations import restart
from kedgespec.execution.witnesses import (
    CoverageWitness,
    SingleUseEvidenceStore,
    validate_runtime_witnesses,
)
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create as create_plan
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.nir import load_governance
from kedgespec.obligations import ObligationAutomaton
from kedgespec.preferences import choose, condense_choice
from kedgespec.serialization import read_document

T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "governed-execution"


class NativeSCCPreferenceTests(unittest.TestCase):
    def _spec_with_tenets(self, tenets: list[dict]):
        return load_governance(
            {
                "version": "0.2",
                "revision": "scc-test-1",
                "facts": {"incident_active": "boolean", "urgent": "boolean"},
                "mandates": [
                    {
                        "id": "M-all",
                        "modality": "MAY",
                        "selector": {
                            "principals": ["sre-agent"],
                            "actions": ["a1", "a2", "a3", "a4"],
                            "resources": ["*"],
                            "scopes": ["production"],
                        },
                        "when": {"op": "literal", "type": "boolean", "value": True},
                    }
                ],
                "hard_policies": [],
                "tenets": tenets,
                "obligations": [],
            }
        )

    def _proposal_map(self, spec, names: list[str], facts: dict[str, bool]):
        out = {}
        for name in names:
            action = {
                "principal": "sre-agent",
                "type": name,
                "resource": "i1",
                "scope": "production",
            }
            obs = tuple(
                Observation(f"obs-{k}", k, v, T0, resource="i1", source="monitor")
                for k, v in facts.items()
            )
            snap = Snapshot(f"snap-{name}", T0, obs)
            prop = Proposal(action, snap)
            ev = inspect_snapshot(spec, snap, action)
            out[name] = (prop, ev)
        return out

    def _tenet(self, tid: str, pref: str, over: str, when_fact: str = "incident_active"):
        return {
            "id": tid,
            "modality": "SHOULD",
            "when": {"op": "fact", "name": when_fact},
            "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": pref}]},
            "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": over}]},
        }

    def test_eight_preference_topologies(self):
        # 1. Acyclic chain a1 -> a2 -> a3
        spec = self._spec_with_tenets([self._tenet("T1", "a1", "a2"), self._tenet("T2", "a2", "a3")])
        res = choose(spec, self._proposal_map(spec, ["a1", "a2", "a3"], {"incident_active": True}))
        self.assertEqual(res.choice_set, ("a1",))
        self.assertEqual(res.cycles, ())

        # 2. Direct conflict a1 <-> a2 at equal precedence
        spec = self._spec_with_tenets([self._tenet("T1", "a1", "a2"), self._tenet("T2", "a2", "a1")])
        res = choose(spec, self._proposal_map(spec, ["a1", "a2"], {"incident_active": True}))
        self.assertEqual(res.choice_set, ("a1", "a2"))
        self.assertEqual(res.direct_conflicts, (("a1", "a2"),))

        # 3. Three-way strict cycle a1 -> a2 -> a3 -> a1
        spec = self._spec_with_tenets(
            [self._tenet("T1", "a1", "a2"), self._tenet("T2", "a2", "a3"), self._tenet("T3", "a3", "a1")]
        )
        res = choose(spec, self._proposal_map(spec, ["a1", "a2", "a3"], {"incident_active": True}))
        self.assertEqual(res.choice_set, ("a1", "a2", "a3"))
        self.assertEqual(res.cycles, (("a1", "a2", "a3"),))

        # 4. Dominated cycle a4 -> a1 with cycle a1 -> a2 -> a3 -> a1
        spec = self._spec_with_tenets(
            [
                self._tenet("T1", "a1", "a2"),
                self._tenet("T2", "a2", "a3"),
                self._tenet("T3", "a3", "a1"),
                self._tenet("T4", "a4", "a1"),
            ]
        )
        res = choose(spec, self._proposal_map(spec, ["a1", "a2", "a3", "a4"], {"incident_active": True}))
        self.assertEqual(res.choice_set, ("a4",))

        # 5. Disconnected components a1 -> a2, a3 -> a4
        spec = self._spec_with_tenets([self._tenet("T1", "a1", "a2"), self._tenet("T2", "a3", "a4")])
        res = choose(spec, self._proposal_map(spec, ["a1", "a2", "a3", "a4"], {"incident_active": True}))
        self.assertEqual(res.choice_set, ("a1", "a3"))

        # 6. Precedence override
        spec = self._spec_with_tenets([self._tenet("T1", "a1", "a2"), self._tenet("T2", "a2", "a1")])
        res = choose(
            spec,
            self._proposal_map(spec, ["a1", "a2"], {"incident_active": True}),
            precedence_map={"T1": 1, "T2": 5},
        )
        self.assertEqual(res.choice_set, ("a2",))
        self.assertEqual(res.direct_conflicts, ())

        # 7. Unknown higher-precedence opposing tenet suppresses edge
        spec = self._spec_with_tenets(
            [self._tenet("T1", "a1", "a2", "incident_active"), self._tenet("T2", "a2", "a1", "urgent")]
        )
        res = choose(
            spec,
            self._proposal_map(spec, ["a1", "a2"], {"incident_active": True}),
            precedence_map={"T1": 1, "T2": 5},
        )
        self.assertEqual(res.edges, ())
        self.assertEqual(res.unknown_pairs, (("a1", "a2"),))
        self.assertEqual(res.choice_set, ("a1", "a2"))

        # 8. Empty admissible set returns empty choice (never creates authority)
        self.assertEqual(condense_choice([], [], [], []).choice_set, ())


class NativeStaticAndRuntimeCoverageTests(unittest.TestCase):
    def test_five_static_coverage_outcomes(self):
        clause = StaticClauseSpec(
            clause_id="c1",
            rule_id="H2",
            semantic_fragment="aggregate_occupancy",
            required_assurance_profile="P5",
            state_dependencies=("occupancy",),
            allowed_preservation_classes=("coordinated_reservation",),
            required_boundary="commit_boundary",
            requires_coordination=True,
        )
        qualified = ProviderCapabilityContract(
            provider_id="sqlite-coord",
            provider_version="0.8",
            supported_fragments=frozenset({"aggregate_occupancy"}),
            qualification_status="QUALIFIED",
            qualified_profiles=frozenset({"P5"}),
            supported_preservation_classes=frozenset({"coordinated_reservation"}),
            supported_boundaries=frozenset({"commit_boundary"}),
            has_coordination=True,
        )
        self.assertEqual(check_static_coverage([clause], [qualified]).outcome, "COMPATIBLE_AND_QUALIFIED")

        self_declared = ProviderCapabilityContract(
            **{**qualified.__dict__, "qualification_status": "SELF_DECLARED_ONLY"}
        )
        self.assertEqual(
            check_static_coverage([clause], [self_declared]).outcome,
            "STATICALLY_COMPATIBLE_UNQUALIFIED",
        )

        unknown = ProviderCapabilityContract(
            **{**qualified.__dict__, "qualification_status": "UNKNOWN"}
        )
        self.assertEqual(check_static_coverage([clause], [unknown]).outcome, "UNRESOLVED")

        stateless = ProviderCapabilityContract(
            **{**qualified.__dict__, "has_coordination": False}
        )
        self.assertEqual(check_static_coverage([clause], [stateless]).outcome, "INCOMPATIBLE")
        self.assertEqual(check_static_coverage([clause], []).outcome, "UNSUPPORTED")

    def _valid_witness(self, **overrides) -> CoverageWitness:
        base = dict(
            clause_id="c_auth",
            rule_id="M1",
            mandatory_semantic_id="msid-1",
            action_descriptor_id="act-restart",
            operation_content_digest="sha256:op",
            unique_operation_id="op-1",
            idempotency_scope="idem-1",
            resource_id="i1",
            resource_incarnation="inc-1",
            principal="sre-agent",
            provider_id="cedar-local",
            provider_version="4.12.2",
            authority_epoch=7,
            evidence_id="ev-1",
            trusted_issuer="issuer-a",
            preservation_class="revocable_authority",
            consistency_boundary="b1",
            t_eval=T0,
            authenticated_favorable_verdict=True,
            evidence_integrity_verified=True,
            fenced_epoch_at_commit=7,
            last_valid_index=2,
            commit_index=3,
        )
        base.update(overrides)
        return CoverageWitness(**base)

    def test_runtime_witnesses_suffix_c2_and_concurrent_single_use(self):
        kwargs = dict(
            commit_op_id="op-1",
            commit_content_digest="sha256:op",
            commit_resource_id="i1",
            commit_resource_incarnation="inc-1",
            commit_mandatory_semantic_id="msid-1",
            commit_authority_epoch=7,
            commit_boundary="b1",
            t_eff=T0 + timedelta(seconds=5),
            required_clause_rules={"c_auth": "M1"},
            qualified_providers={("cedar-local", "4.12.2"): frozenset({"c_auth"})},
            trusted_issuers=frozenset({"issuer-a"}),
        )
        # Fail-closed defaults: omitting authenticated_favorable_verdict/evidence_integrity_verified rejects
        w_default = CoverageWitness(
            clause_id="c_auth",
            rule_id="M1",
            mandatory_semantic_id="msid-1",
            action_descriptor_id="act-restart",
            operation_content_digest="sha256:op",
            unique_operation_id="op-1",
            idempotency_scope="idem-1",
            resource_id="i1",
            resource_incarnation="inc-1",
            principal="sre-agent",
            provider_id="cedar-local",
            provider_version="4.12.2",
            authority_epoch=7,
            evidence_id="ev-1",
            trusted_issuer="issuer-a",
            preservation_class="revocable_authority",
            consistency_boundary="b1",
            t_eval=T0,
            fenced_epoch_at_commit=7,
        )
        r_default = validate_runtime_witnesses(["c_auth"], [w_default], **kwargs)
        self.assertFalse(r_default.admitted)
        self.assertIn("EVIDENCE_INTEGRITY_FAILED:c_auth", r_default.reasons)
        self.assertIn("UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:c_auth", r_default.reasons)

        # Valid reestablished boundary predicate admitted
        w_ok = self._valid_witness(
            temporarily_false_before_last_valid=True,
            revalidation_state="SUCCEEDED",
        )
        self.assertTrue(validate_runtime_witnesses(["c_auth"], [w_ok], **kwargs).admitted)

        # Incomplete revalidation rejected
        w_inc = self._valid_witness(
            temporarily_false_before_last_valid=True,
            revalidation_state="REQUESTED_INCOMPLETE",
        )
        self.assertFalse(validate_runtime_witnesses(["c_auth"], [w_inc], **kwargs).admitted)

        # Continuous invariant temporarily violated rejected
        w_cont = self._valid_witness(
            predicate_kind="continuous_invariant",
            temporarily_false_before_last_valid=True,
            revalidation_state="SUCCEEDED",
        )
        self.assertFalse(validate_runtime_witnesses(["c_auth"], [w_cont], **kwargs).admitted)

        # C2 unfavorable evaluation rejected
        w_unfav = self._valid_witness(authenticated_favorable_verdict=False)
        self.assertFalse(validate_runtime_witnesses(["c_auth"], [w_unfav], **kwargs).admitted)

        # 8-thread concurrent single-use race admits at most one operation
        store = SingleUseEvidenceStore()
        barrier = threading.Barrier(8)

        def worker(idx: int) -> bool:
            op_id = f"op-race-{idx}"
            w = self._valid_witness(
                unique_operation_id=op_id,
                evidence_id="single-use-approval-99",
                evidence_reusability="SINGLE_USE",
                single_use_protected_fencing=True,
            )
            barrier.wait(timeout=5)
            r = validate_runtime_witnesses(
                ["c_auth"],
                [w],
                **{**kwargs, "commit_op_id": op_id, "single_use_store": store},
            )
            return r.admitted

        with ThreadPoolExecutor(max_workers=8) as pool:
            admitted = list(pool.map(worker, range(8)))
        self.assertEqual(sum(admitted), 1)


class NativeObligationAutomatonTests(unittest.TestCase):
    def test_separated_fulfillment_and_delivery_states(self):
        auto = ObligationAutomaton()
        rec = auto.effect_committed(
            trigger_effect_id="rcpt-1",
            rule_id="O1",
            responsible="sre-agent",
            required_outcome="verify_health",
            t_commit=T0,
            deadline_sec=300,
            t_assess=T0,
            evidence_delivery_deadline_sec=360,
        )
        self.assertEqual(rec.operational_status, "PENDING")
        self.assertEqual(auto.trace_compliance(), "ESTABLISHED_COMPLIANT_PREFIX")

        # Clock past fulfillment deadline yields OVERDUE_UNVERIFIED, never ConfirmedNonfulfillment
        auto.clock_tick(T0 + timedelta(seconds=310))
        self.assertEqual(rec.operational_status, "OVERDUE_UNVERIFIED")
        self.assertEqual(rec.fulfillment_status, "UNKNOWN")
        self.assertFalse(rec.historical_fulfillment_violation)
        self.assertEqual(auto.trace_compliance(), "OVERDUE_UNRESOLVED")
        self.assertEqual(auto.trace_compliance(trace_completed=True), "INCONCLUSIVE_TRACE")

        # Late-arriving evidence with timely t_occ corrects fulfillment while keeping overdue alert
        ok, tag = auto.fulfillment_received(
            trigger_effect_id="rcpt-1",
            rule_id="O1",
            evidence_id="ev-health-1",
            subject="sre-agent",
            outcome="verify_health",
            t_occ=T0 + timedelta(seconds=200),
            t_issue=T0 + timedelta(seconds=205),
            t_ingest=T0 + timedelta(seconds=320),
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "CORRECTED_TIMELY_AFTER_OVERDUE")
        self.assertEqual(rec.fulfillment_status, "TIMELY_FULFILLED")
        self.assertEqual(rec.evidence_delivery_status, "DELIVERED_ON_TIME")
        self.assertTrue(rec.overdue_alert_recorded)
        self.assertEqual(auto.trace_compliance(trace_completed=True), "COMPLETED_COMPLIANT_TRACE")

        # Separate duty: late fulfillment preserves historical violation even after discharge
        auto.effect_committed(
            trigger_effect_id="rcpt-2",
            rule_id="O1",
            responsible="sre-agent",
            required_outcome="verify_health",
            t_commit=T0,
            deadline_sec=300,
            t_assess=T0,
        )
        ok2, tag2 = auto.fulfillment_received(
            trigger_effect_id="rcpt-2",
            rule_id="O1",
            evidence_id="ev-health-2",
            subject="sre-agent",
            outcome="verify_health",
            t_occ=T0 + timedelta(seconds=400),
            t_issue=T0 + timedelta(seconds=401),
            t_ingest=T0 + timedelta(seconds=402),
        )
        self.assertTrue(ok2)
        self.assertEqual(tag2, "LATE_FULFILLED")
        self.assertTrue(auto.authorized_discharge("rcpt-2", "O1", "admin-1", T0 + timedelta(seconds=500)))
        self.assertEqual(auto.trace_compliance(), "ESTABLISHED_NONCOMPLIANT_PREFIX")


class _FixedClock:
    def __init__(self, t: datetime) -> None:
        self._t = t

    def now(self) -> datetime:
        return self._t


class ValidatedPolicyCacheTests(unittest.TestCase):
    def _deploy_doc(self, workspace, doc: dict) -> dict:
        write_json(workspace.path("source"), doc)
        plan = create_plan(workspace)
        LocalApproval().approve(workspace, plan, plan["id"])
        res = apply(workspace, plan)
        self.assertEqual("DEPLOYED", res["status"], res)
        return res

    def _setup_runtime(self, tmp: str):
        workspace = initialize(Path(tmp), execution=True)
        source = read_document(EXAMPLES / "governance.yaml")
        self._deploy_doc(workspace, source)
        issuer_key = b"k" * 32
        issuer = TrustedIssuer("trusted_monitoring", issuer_key)
        verifier = HmacEvidenceVerifier({"monitor": issuer})
        clock = _FixedClock(T0)
        warm = LocalRestart(workspace, verifier, clock=clock, cache_active_policy=True)
        cold = LocalRestart(workspace, verifier, clock=clock, cache_active_policy=False)
        cred = b"c" * 32
        warm.target.enroll("sre-agent", "spiffe://prod/sre", cred)
        warm.target.create("i-1", "inc-1", unhealthy=True)
        return workspace, source, issuer, clock, warm, cold, cred

    def _bound_op_and_evidence(self, warm: LocalRestart, cred: bytes, issuer: TrustedIssuer, op_id: str):
        contract = warm.current_contract()
        op = restart(
            contract,
            id=op_id,
            principal="sre-agent",
            workload="spiffe://prod/sre",
            resource="i-1",
            incarnation="inc-1",
            state_version=0,
            mode="graceful",
            scope="production",
        )
        prep = warm.prepare(op, cred)
        self.assertEqual("BOUND", prep["status"])
        ev = attest(
            op,
            "monitor",
            issuer,
            value=True,
            observed_at=T0,
            expires_at=T0 + timedelta(seconds=25),
        )
        return op, prep["binding"], ev

    def test_cache_accelerates_and_detects_tamper(self):
        with TemporaryDirectory() as tmp:
            workspace, _source, _key, _clock, warm, cold, _cred = self._setup_runtime(tmp)

            # Prime warm cache
            first = warm.current_contract()
            self.assertEqual(first["id"], cold.current_contract()["id"])

            t_warm = time.perf_counter()
            for _ in range(10):
                warm.current_contract()
            warm_ms = (time.perf_counter() - t_warm) * 100.0

            t_cold = time.perf_counter()
            for _ in range(5):
                cold.current_contract()
            cold_ms = (time.perf_counter() - t_cold) * 200.0

            self.assertLess(warm_ms, cold_ms / 5.0)

            # 1. Artifact tampering before validation immediately fails closed
            pointer = warm.state.read()["deployed"]["pointer"]
            release_dir = workspace.release_dir(pointer["release"])
            cedar_file = release_dir / "cedar.policies.cedar"
            cedar_file.write_text(cedar_file.read_text() + "\n// tampered\n")
            with self.assertRaises(AdmissionError) as ctx:
                warm.current_contract()
            self.assertEqual(ctx.exception.code, "GOVERNANCE_UNRESOLVED")

    def test_cache_detects_toctou_replacement_before_commit(self):
        """Section 19: Artifact replacement after initial validation but before SQLite commit."""
        from unittest.mock import patch

        with TemporaryDirectory() as tmp:
            workspace, _source, key, _clock, warm, _cold, cred = self._setup_runtime(tmp)
            op, binding, ev = self._bound_op_and_evidence(warm, cred, key, "op-toctou-1")
            pointer = warm.state.read()["deployed"]["pointer"]
            cedar_file = workspace.release_dir(pointer["release"]) / "cedar.policies.cedar"

            def tamper_mid_execute() -> None:
                cedar_file.write_text(cedar_file.read_text() + "\n// mid-tx-tamper\n")

            with patch.object(warm, "_before_commit", side_effect=tamper_mid_execute):
                res = warm.execute(op, binding, cred, (ev,))
            self.assertEqual(res["status"], "REJECTED")
            self.assertEqual(res["code"], "GOVERNANCE_UNRESOLVED")
            # Target mutation MUST have rolled back cleanly
            self.assertEqual(warm.target.resource("i-1")["version"], 0)
            self.assertEqual(warm.target.resource("i-1")["restart_count"], 0)

    def test_cache_detects_manifest_replacement_and_pointer_rollback(self):
        """Section 19: Manifest replacement and generation pointer/state rollback fail closed."""
        with TemporaryDirectory() as tmp:
            workspace, source, _key, _clock, warm, _cold, _cred = self._setup_runtime(tmp)
            gen1_raw_state = warm.state.read_raw()
            gen1_raw_pointer = workspace.pointer.read_bytes()

            # Advance to generation 2 (mandatory revision bump with tighter freshness)
            v2 = read_document(EXAMPLES / "governance.yaml")
            v2["revision"] = "governed-restart-2"
            v2["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] = 15
            self._deploy_doc(workspace, v2)
            c2 = warm.current_contract()
            self.assertEqual(c2["governance"]["revision"], "governed-restart-2")

            # Generation pointer rollback + state rollback to gen 1 MUST be rejected
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(workspace.path("state_dir") / "state.sqlite")) as db:
                db.execute("UPDATE workspace SET payload=? WHERE singleton=1", (gen1_raw_state,))
                db.commit()
            workspace.pointer.write_bytes(gen1_raw_pointer)
            with self.assertRaises(AdmissionError) as ctx_rb:
                warm.current_contract()
            self.assertEqual(ctx_rb.exception.code, "GOVERNANCE_GENERATION_ROLLBACK")

        with TemporaryDirectory() as tmp2:
            workspace2, _source2, _key2, _clock2, warm2, _cold2, _cred2 = self._setup_runtime(tmp2)
            warm2.current_contract()
            pointer2 = warm2.state.read()["deployed"]["pointer"]
            manifest_file = workspace2.release_dir(pointer2["release"]) / "manifest.json"
            manifest_file.write_text('{"corrupted": true}\n')
            with self.assertRaises(AdmissionError) as ctx_m:
                warm2.current_contract()
            self.assertEqual(ctx_m.exception.code, "GOVERNANCE_UNRESOLVED")

    def test_cache_rejects_incompatible_mandatory_change_and_allows_tenet_only_activation(self):
        """Section 19: Mandatory change invalidates in-flight op; tenet-only update stays compatible."""
        with TemporaryDirectory() as tmp:
            workspace, _source, key, _clock, warm, _cold, cred = self._setup_runtime(tmp)
            # 1. Prepare op under gen 1, then activate a TENET-ONLY update (gen 2, same policy_epoch & msid)
            op1, binding1, ev1 = self._bound_op_and_evidence(warm, cred, key, "op-tenet-compat")
            v_tenet = read_document(EXAMPLES / "governance.yaml")
            v_tenet["revision"] = "governed-restart-tenet-only"
            v_tenet["tenets"][0]["advisory"] = "Updated advisory wording only."
            self._deploy_doc(workspace, v_tenet)
            c_tenet = warm.current_contract()
            self.assertEqual(c_tenet["governance"]["revision"], "governed-restart-tenet-only")
            res_ok = warm.execute(op1, binding1, cred, (ev1,))
            self.assertEqual(res_ok["status"], "COMMITTED", res_ok)

            # 2. Reset resource health, prepare op2 under gen 2, then activate INCOMPATIBLE mandatory change
            warm.target.change("i-1", unhealthy=True)
            contract2 = warm.current_contract()
            op2 = restart(
                contract2,
                id="op-mand-incompat",
                principal="sre-agent",
                workload="spiffe://prod/sre",
                resource="i-1",
                incarnation="inc-1",
                state_version=2,
                mode="graceful",
                scope="production",
            )
            prep2 = warm.prepare(op2, cred)
            ev2 = attest(
                op2,
                "monitor",
                key,
                value=True,
                observed_at=T0,
                expires_at=T0 + timedelta(seconds=25),
            )
            v_mand = read_document(EXAMPLES / "governance.yaml")
            v_mand["revision"] = "governed-restart-mand-change"
            v_mand["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] = 10
            self._deploy_doc(workspace, v_mand)
            res_rej = warm.execute(op2, prep2["binding"], cred, (ev2,))
            self.assertEqual(res_rej["status"], "REJECTED")
            self.assertEqual(res_rej["code"], "STALE_EXECUTION_CONTRACT")


if __name__ == "__main__":
    unittest.main()
