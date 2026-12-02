import runpy
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution import approvals
from kedgespec.lifecycle.workspace import write_json
from kedgespec.serialization import read_document

FIXTURE = runpy.run_path(
    str(
        Path(__file__).resolve().parents[2]
        / "examples/compositional-governance/demo.py"
    )
)
ReferenceFleet = FIXTURE["ReferenceFleet"]


class CompositionalExecution(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fleet = ReferenceFleet(Path(temp.name))
        self.provider = self.fleet.provider
        self.candidate = self.fleet.prepare("incident", 1)

    def execute(self, grants=None, *, candidate=None, evidence=None):
        original = candidate or self.candidate
        envelope = self.fleet.evidence(original[0]) if evidence is None else evidence
        return self.provider.execute(*original, envelope, grants=grants)

    def approve_and_reserve(self, **options):
        grants = self.fleet.grant(self.candidate, **options)
        self.assertEqual(
            self.provider.reserve(*self.candidate, grants=grants)["status"], "RESERVED"
        )
        return grants

    def approval_state(self, grants):
        with self.provider.target.transaction() as db:
            return db.execute(
                "SELECT state FROM operation_approval WHERE id=?", (next(iter(grants)),)
            ).fetchone()["state"]

    def liability(self):
        operation, _, credential = self.candidate
        return self.provider.inspect_invocation(operation, credential)["liability"]

    def effect_count(self):
        return self.fleet.observe()["instance-1"]["restart_count"]

    def duties(self):
        return [
            row
            for row in self.provider.aggregate_records()
            if row["kind"] == "DUTY_CREATED"
        ]

    def test_missing_approval_blocks_hold_and_exact_operation_substitution(self):
        self.assertEqual(
            self.provider.reserve(*self.candidate)["code"], "APPROVAL_OUTSTANDING"
        )
        self.assertEqual(self.liability(), [])
        grants = self.fleet.grant(self.candidate)
        substitute = self.fleet.prepare("incident", 1, identifier="substitute")
        (request,) = self.provider.request_operation_approvals(*substitute)
        stolen = {request: next(iter(grants.values()))}
        self.assertEqual(
            self.provider.reserve(*substitute, grants=stolen)["code"],
            "APPROVAL_BINDING_MISMATCH",
        )
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.effect_count(), 0)

    def test_enrolled_approver_and_issuer_rotation(self):
        (request,) = self.provider.request_operation_approvals(*self.candidate)
        with self.assertRaisesRegex(approvals.ApprovalError, "APPROVER_UNAUTHORIZED"):
            self.provider.decide_operation_approval(
                self.candidate[0], request, self.candidate[2], decision="GRANTED"
            )
        grants = self.approve_and_reserve()
        self.provider.enroll_approver("fleet-operator", "fleet", token_bytes(32))
        self.assertEqual(self.execute(grants)["code"], "APPROVAL_REVOKED")
        self.assertEqual(self.effect_count(), 0)

    def test_shared_contention_leaves_losing_approvals_unused(self):
        contenders = [
            self.candidate,
            self.fleet.prepare("deployment", 2),
            self.fleet.prepare("maintenance", 3),
        ]
        grants = [self.fleet.grant(candidate) for candidate in contenders]
        start = Barrier(3)

        def reserve(pair):
            candidate, grant = pair
            start.wait(10)
            return self.provider.reserve(*candidate, grants=grant)

        with ThreadPoolExecutor(max_workers=3) as clients:
            results = list(clients.map(reserve, zip(contenders, grants)))
        self.assertEqual(
            sorted(result.get("code", result["status"]) for result in results),
            ["CAPACITY_EXHAUSTED", "CAPACITY_EXHAUSTED", "RESERVED"],
        )
        winner = results.index(
            next(result for result in results if result["status"] == "RESERVED")
        )
        self.assertEqual(
            self.execute(grants[winner], candidate=contenders[winner])["status"],
            "COMMITTED",
        )
        self.assertEqual(
            [self.approval_state(grant) for grant in grants].count("GRANTED"), 2
        )
        self.assertEqual(
            sum(row["restart_count"] for row in self.fleet.observe().values()), 1
        )

    def test_expired_evidence_does_not_consume_approval_or_release_hold(self):
        grants = self.approve_and_reserve()
        evidence = self.fleet.evidence(self.candidate[0], lifetime=2)

        def advance():
            self.fleet.clock.value += timedelta(seconds=2)

        with patch.object(self.provider, "_before_commit", side_effect=advance):
            self.assertEqual(
                self.execute(grants, evidence=evidence)["code"], "EVIDENCE_EXPIRED"
            )
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.liability()[0]["state"], "RESERVED")
        self.assertEqual(self.effect_count(), 0)
        self.assertEqual(self.duties(), [])
        self.assertEqual(self.execute(grants)["status"], "COMMITTED")

    def test_approval_expiration_at_final_boundary(self):
        grants = self.approve_and_reserve(lifetime=2)

        def advance():
            self.fleet.clock.value += timedelta(seconds=2)

        with patch.object(self.provider, "_before_commit", side_effect=advance):
            self.assertEqual(self.execute(grants)["code"], "APPROVAL_EXPIRED")
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.effect_count(), 0)
        self.assertEqual(self.liability()[0]["state"], "RESERVED")

    def test_revocation_after_reservation(self):
        grants = self.approve_and_reserve()
        self.provider.decide_operation_approval(
            self.candidate[0],
            next(iter(grants)),
            self.fleet.operator,
            decision="REVOKED",
        )
        self.assertEqual(self.execute(grants)["code"], "APPROVAL_REVOKED")
        self.assertEqual(self.effect_count(), 0)
        self.assertEqual(self.duties(), [])
        self.assertIsNone(self.provider.reconcile(*self.candidate)["receipt"])
        self.assertEqual(self.liability(), [])
        self.assertEqual(self.execute(grants)["code"], "OPERATION_FENCED")

    def test_governance_changes_during_approval_collection(self):
        (request,) = self.provider.request_operation_approvals(*self.candidate)
        changed = deepcopy(self.fleet.source)
        changed["revision"] = "new-mandatory-content"
        changed["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] = 23
        self.fleet.install(changed)
        with self.assertRaisesRegex(
            approvals.ApprovalError, "STALE_EXECUTION_CONTRACT"
        ):
            self.provider.decide_operation_approval(
                self.candidate[0], request, self.fleet.operator, decision="GRANTED"
            )
        self.assertEqual(self.approval_state({request: None}), "REQUESTED")
        self.assertEqual(self.liability(), [])
        self.assertEqual(self.effect_count(), 0)

    def test_authority_revocation_after_preparation_blocks_approved_effect(self):
        grants = self.approve_and_reserve()
        self.provider.target.revoke_authority(
            "incident", self.fleet.workload("incident")
        )
        self.assertEqual(self.execute(grants)["code"], "AUTHORITY_REVOKED")
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.effect_count(), 0)

    def test_capacity_contraction_before_admission_retains_old_liability(self):
        grants = self.approve_and_reserve()
        changed = deepcopy(self.fleet.source)
        changed["revision"] = "contraction"
        changed["budgets"][0]["limit"] = 2
        changed["budgets"][0]["ceilings"] = dict.fromkeys(FIXTURE["AGENTS"], 2)
        plan = self.fleet.plan(changed)
        self.assertEqual(plan["activation"]["status"], "BLOCKED")
        self.assertIn(
            "OVERCOMMITTED_BUDGET_UPDATE", {gap["code"] for gap in plan["unsupported"]}
        )
        config = {**self.fleet.configuration, "capacity_contraction": "drain"}
        write_json(self.fleet.workspace.path("execution"), config)
        self.fleet.install(changed)
        self.assertEqual(self.execute(grants)["code"], "STALE_EXECUTION_CONTRACT")
        self.assertEqual(self.liability()[0]["quantity"], 3)
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.effect_count(), 0)

    def test_target_change_after_reservation(self):
        grants = self.approve_and_reserve()
        self.provider.target.change("instance-1", unhealthy=True)
        self.assertEqual(self.execute(grants)["code"], "TARGET_VERSION_CHANGED")
        self.assertEqual(
            self.fleet.observe()["instance-1"], {"version": 1, "restart_count": 0}
        )
        self.assertEqual(self.approval_state(grants), "GRANTED")

    def test_concurrent_single_use_consumption_and_receipt(self):
        grants = self.approve_and_reserve()
        start = Barrier(2)

        def dispatch(_):
            start.wait(10)
            provider = self.fleet.reopen()
            return provider.execute(
                *self.candidate, self.fleet.evidence(self.candidate[0]), grants=grants
            )

        with ThreadPoolExecutor(max_workers=2) as clients:
            results = list(clients.map(dispatch, range(2)))
        self.assertEqual(
            {result["status"] for result in results}, {"COMMITTED", "REPLAYED"}
        )
        self.assertEqual(results[0]["receipt"], results[1]["receipt"])
        self.assertIn(next(iter(grants.values())), results[0]["receipt"]["evidence"])
        self.assertEqual(len(self.duties()), 1)
        self.assertEqual(self.effect_count(), 1)
        with self.provider.target.transaction() as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM operation_approval_event WHERE event='CONSUMED'"
                ).fetchone()[0],
                1,
            )

    def test_failure_after_consumption_rolls_back_the_entire_commit(self):
        grants = self.approve_and_reserve()
        with patch.object(
            self.provider,
            "_after_approval_consumption",
            side_effect=OSError("injected rollback"),
        ):
            self.assertEqual(self.execute(grants)["code"], "TARGET_TRANSACTION_FAILED")
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertEqual(self.liability()[0]["state"], "RESERVED")
        self.assertEqual(self.effect_count(), 0)
        self.assertEqual(self.duties(), [])
        self.assertEqual(self.execute(grants)["status"], "COMMITTED")

    def test_lost_ack_retains_consumption_and_historical_result(self):
        grants = self.approve_and_reserve()
        self.assertEqual(
            self.provider.mark_dispatch(*self.candidate), "DISPATCH_CLAIMED"
        )
        with patch.object(
            self.provider, "_acknowledge", side_effect=OSError("lost reply")
        ):
            self.assertEqual(self.execute(grants)["status"], "OUTCOME_UNKNOWN")
        self.assertEqual(self.approval_state(grants), "CONSUMED")
        self.assertEqual(self.liability()[0]["state"], "COMMITTED")
        reopened = self.fleet.reopen()
        receipt = reopened.reconcile(*self.candidate)["receipt"]
        self.assertEqual(reopened.execute(*self.candidate, ())["receipt"], receipt)
        self.assertEqual(self.effect_count(), 1)
        self.assertEqual(len(self.duties()), 1)

    def test_reasoning_publication_failure_after_commit(self):
        op = self.candidate[0]
        grants = self.fleet.grant(self.candidate)

        def publish(_):
            self.assertEqual(self.effect_count(), 1)
            raise OSError("reasoning store unavailable")

        result = self.fleet.invoke(
            self.candidate,
            {"restart": (op, self.fleet.snapshot(op))},
            "restart",
            approvals_for=lambda operation, requests: {
                request: grants[request] for request in requests
            },
            publish=publish,
        )
        self.assertEqual(result["result"]["status"], "COMMITTED")
        self.assertEqual(result["reporting"]["missing"], ["reasoning_publication"])
        self.assertEqual(len(result["obligations"]), 1)
        self.assertEqual(
            self.provider.reconcile(*self.candidate)["receipt"],
            result["result"]["receipt"],
        )

    def test_duplicate_duty_delivery_uses_one_stable_id(self):
        grants = self.approve_and_reserve()
        receipt = self.execute(grants)["receipt"]
        self.fleet.clock.value += timedelta(seconds=20)
        delivered = set()

        def interrupted_delivery(event):
            delivered.add(event["id"])
            return False

        def acknowledge_duplicate(event):
            self.assertIn(event["id"], delivered)
            return True

        self.assertEqual(
            self.provider.monitor.tick(interrupted_delivery)["delivery_failed"], 1
        )
        self.assertEqual(
            self.fleet.reopen().monitor.tick(acknowledge_duplicate)["delivered"], 1
        )
        self.assertEqual(len(self.duties()), 1)
        self.assertEqual(self.duties()[0]["definition"]["receipt"], receipt["id"])
        self.assertEqual(len(delivered), 1)

    def test_interrupted_recovery_retains_liability_until_terminal_fence(self):
        grants = self.approve_and_reserve()
        self.assertEqual(
            self.provider.mark_dispatch(*self.candidate), "DISPATCH_CLAIMED"
        )
        self.fleet.clock.value += timedelta(seconds=46)
        self.assertEqual(self.provider.monitor.tick()["expired_unused"], 0)
        reopened = self.fleet.reopen()
        transaction = reopened.target.transaction

        @contextmanager
        def interrupt_before_durable_fence():
            with transaction() as db:
                yield db
                raise OSError("recovery interrupted")

        with (
            patch.object(
                reopened.target, "transaction", interrupt_before_durable_fence
            ),
            self.assertRaisesRegex(OSError, "recovery interrupted"),
        ):
            reopened.reconcile(*self.candidate)
        self.assertEqual(self.liability()[0]["state"], "RESERVED")
        self.assertEqual(self.approval_state(grants), "GRANTED")
        self.assertIsNone(self.fleet.reopen().reconcile(*self.candidate)["receipt"])
        self.assertEqual(self.liability(), [])
        self.assertEqual(self.execute(grants)["code"], "OPERATION_FENCED")
        self.assertEqual(self.effect_count(), 0)

    def test_tenets_preserve_approval_and_compiler_requires_duty_coverage(self):
        grants = self.approve_and_reserve()
        changed = deepcopy(self.fleet.source)
        changed["revision"] = "tenet-only"
        changed["tenets"][0]["modality"] = "SHOULD_NOT"
        plan = self.fleet.install(changed)
        report = plan["manifest"]["execution"]["composition"]
        self.assertEqual(report["status"], "QUALIFIED_ATOMIC_COMPOSITION")
        self.assertTrue(report["jointly_compatible"])
        self.assertEqual(self.execute(grants)["status"], "COMMITTED")

        changed["revision"] = "missing-duty"
        changed["obligations"][0]["trigger"]["resources"] = ["instance-1"]
        plan = self.fleet.plan(changed)
        report = plan["manifest"]["execution"]["composition"]
        self.assertEqual(report["status"], "UNSUPPORTED_OR_UNRESOLVED")
        self.assertEqual(plan["activation"]["status"], "BLOCKED")
        self.assertIn(
            "INDIVIDUAL_COMPATIBILITY",
            {row["status"] for row in report["requirements"]},
        )

        config = {
            key: val
            for key, val in self.fleet.configuration.items()
            if key != "requirement_composition"
        }
        write_json(self.fleet.workspace.path("execution"), config)
        plan = self.fleet.plan(self.fleet.source)
        self.assertEqual(plan["activation"]["status"], "BLOCKED")
        self.assertEqual(
            plan["manifest"]["execution"]["composition"]["status"],
            "UNSUPPORTED_OR_UNRESOLVED",
        )

    def test_structural_joint_compatibility_needs_native_projection_for_readiness(self):
        providers = read_document(self.fleet.workspace.path("providers"))
        providers["providers"] = [
            entry for entry in providers["providers"] if entry["adapter"] == "harness"
        ]
        compiled = compile_governance(
            self.fleet.source, providers, execution=self.fleet.configuration, unit="sre"
        )
        self.assertFalse(compiled.effect_ready)
        self.assertEqual(
            compiled.manifest["execution"]["composition"]["status"],
            "JOINT_COMPATIBILITY",
        )
