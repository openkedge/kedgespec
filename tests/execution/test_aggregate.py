import random
import runpy
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution import aggregate
from kedgespec.execution.admission import AdmissionError, LocalRestart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.nir import MAX_QUANTITY
from kedgespec.serialization import ValidationError

FIXTURE = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "examples/multi-agent-governance/demo.py")
)
Fleet = FIXTURE["Fleet"]
AGENTS = FIXTURE["AGENTS"]


class AggregateConformance(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fleet = Fleet(Path(temp.name))
        self.run_local = self.fleet.runtime

    def available(self, op):
        return self.run_local.budget_status(op[0], op[2])["budgets"][0]

    def test_concurrent_clients_share_exact_parent_and_child_ceilings(self):
        bids = [self.fleet.operation(actor, i) for i, actor in enumerate(AGENTS, 1)]
        barrier = Barrier(len(bids))

        def reserve(bid):
            barrier.wait(5)
            return self.run_local.reserve(*bid)

        results = list(ThreadPoolExecutor(max_workers=3).map(reserve, bids))
        self.assertEqual(
            sorted(r["status"] for r in results), ["REFUSED", "REFUSED", "RESERVED"]
        )
        index = next(i for i, row in enumerate(results) if row["status"] == "RESERVED")
        winner = bids[index]
        self.assertTrue(self.run_local.reserve(*winner)["reused"])
        child_excess = self.fleet.operation(AGENTS[index], 8)
        self.assertEqual(
            self.run_local.reserve(*child_excess)["code"], "CAPACITY_EXHAUSTED"
        )
        with self.assertRaises(AdmissionError):
            self.run_local.reserve(*winner[:2], bids[(index + 1) % 3][2])
        self.assertEqual(self.available(winner)["reserved"], 3)
        self.assertEqual(self.fleet.execute(winner)["status"], "COMMITTED")
        self.assertEqual(self.fleet.execute(winner)["status"], "REPLAYED")
        self.assertEqual(self.available(winner)["committed"], 3)

    def test_expire_only_unused_and_resolve_ambiguous_rollback_by_query(self):
        op = self.fleet.operation(AGENTS[0], 1)
        spare = self.fleet.operation(AGENTS[1], 5)
        self.run_local.reserve(*op)
        self.run_local.reserve(*spare)
        transaction = self.run_local.target.transaction
        first = True

        @contextmanager
        def fail_commit_once():
            nonlocal first
            with transaction() as db:
                yield db
                if first:
                    first = False
                    raise OSError(
                        "injected outcome uncertainty before SQLite commit completes"
                    )

        with patch.object(self.run_local.target, "transaction", fail_commit_once):
            self.assertEqual(self.fleet.execute(op)["status"], "OUTCOME_UNKNOWN")
        self.fleet.clock.value += timedelta(seconds=46)
        self.assertEqual(self.run_local.monitor.tick()["expired_unused"], 1)
        self.assertEqual(self.available(op)["reserved"], 3)
        self.assertEqual(self.fleet.execute(op)["status"], "OUTCOME_UNKNOWN")
        self.assertIsNone(self.run_local.reconcile(*op)["receipt"])
        self.assertEqual(self.available(op)["reserved"], 0)

    def test_precommit_failure_creates_neither_effect_consumption_nor_duty(self):
        op = self.fleet.operation(AGENTS[0], 1)
        self.assertEqual(self.fleet.execute(op)["code"], "RESERVATION_REQUIRED")
        self.run_local.reserve(*op)
        with patch.object(
            self.run_local,
            "_before_commit",
            side_effect=OSError("injected transaction rollback"),
        ):
            self.assertEqual(self.fleet.execute(op)["status"], "REJECTED")
        self.assertEqual(
            self.run_local.target.resource("instance-1")["restart_count"], 0
        )
        self.assertEqual(self.available(op)["reserved"], 3)
        self.assertNotIn(
            "DUTY_CREATED", [r["kind"] for r in self.run_local.aggregate_records()]
        )

    def test_budget_update_and_old_reservation_fail_closed(self):
        op = self.fleet.operation(AGENTS[0], 1)
        self.run_local.reserve(*op)
        planned = deepcopy(self.fleet.source)
        planned["revision"] = "contracted"
        planned["budgets"][0]["limit"] = 2
        planned["budgets"][0]["ceilings"] = dict.fromkeys(AGENTS, 2)
        plan = self.fleet.plan(planned)
        self.assertEqual(plan["activation"]["status"], "BLOCKED")
        self.assertIn(
            "OVERCOMMITTED_BUDGET_UPDATE", {r["code"] for r in plan["unsupported"]}
        )
        planned["budgets"][0]["limit"] = 7
        planned["budgets"][0]["ceilings"] = dict.fromkeys(AGENTS, 4)
        self.fleet.install(planned)
        self.assertEqual(self.fleet.execute(op)["code"], "STALE_EXECUTION_CONTRACT")
        self.assertEqual(self.available(op)["reserved"], 3)
        self.run_local.reconcile(*op)
        self.assertEqual(self.available(op)["reserved"], 0)

    def test_approved_plan_rechecks_live_budget_exposure(self):
        planned = deepcopy(self.fleet.source)
        planned["revision"] = "expanded"
        planned["budgets"][0]["limit"] = 6
        plan = self.fleet.plan(planned)
        LocalApproval().approve(self.fleet.workspace, plan, plan["id"])
        op = self.fleet.operation(AGENTS[0], 1)
        self.run_local.reserve(*op)
        self.assertNotEqual(apply(self.fleet.workspace, plan)["status"], "DEPLOYED")

    def test_duty_survives_restart_and_retains_late_violation(self):
        op = self.fleet.operation(AGENTS[0], 1)
        self.run_local.reserve(*op)
        receipt = self.fleet.execute(op)["receipt"]
        runtime = LocalRestart(
            self.fleet.workspace, self.fleet.evidence, clock=self.fleet.clock
        )
        duty = next(
            r["duty"]
            for r in runtime.aggregate_records()
            if r["kind"] == "DUTY_CREATED"
        )
        with self.assertRaises(ValidationError):
            runtime.monitor.recover(op[0], receipt["id"], "independent-health", op[2])
        self.assertTrue(
            runtime.monitor.dispute(
                duty,
                "independent-health",
                self.fleet.recovery,
                "health result requires verification",
            )
        )
        self.fleet.clock.value += timedelta(seconds=16)
        self.assertEqual(runtime.monitor.tick(lambda _: False)["delivery_failed"], 1)
        self.assertEqual(runtime.monitor.tick(lambda _: True)["delivered"], 1)
        self.assertTrue(
            runtime.monitor.acknowledge(duty, "independent-health", self.fleet.recovery)
        )
        result = runtime.monitor.recover(
            op[0], receipt["id"], "independent-health", self.fleet.recovery
        )
        self.assertEqual(result["duties"][0]["kind"], "DUTY_FULFILLED_LATE")
        self.assertEqual(
            result,
            runtime.monitor.recover(
                op[0], receipt["id"], "independent-health", self.fleet.recovery
            ),
        )
        self.assertEqual(
            sum(r["kind"] == "DUTY_CREATED" for r in runtime.aggregate_records()), 1
        )
        self.assertEqual(self.available(op)["committed"], 0)

    def test_quantity_scope_provider_and_accounting_coverage(self):
        config = self.fleet.workspace.execution()
        providers = self.fleet.workspace.providers()
        for value in (0, -1, 1.0, True, MAX_QUANTITY + 1):
            with self.subTest(value=value):
                invalid = deepcopy(self.fleet.source)
                invalid["mandates"][0]["requirements"][1]["payload"]["quantity"][
                    "value"
                ] = value
                try:
                    result = compile_governance(
                        invalid, providers, execution=config, unit="local"
                    )
                except ValidationError:
                    continue
                self.assertFalse(result.ready)
        for key, value in (
            ("unit", "byte"),
            ("budget", "other"),
            ("scope", "action_principal"),
        ):
            invalid = deepcopy(self.fleet.source)
            invalid["mandates"][0]["requirements"][1]["payload"][key] = value
            self.assertFalse(
                compile_governance(
                    invalid, providers, execution=config, unit="local"
                ).ready
            )
        invalid = deepcopy(self.fleet.source)
        invalid["budgets"][0]["accounting"] = "windowed_consumption"
        self.assertFalse(
            compile_governance(invalid, providers, execution=config, unit="local").ready
        )
        self.assertFalse(compile_governance(self.fleet.source, providers).ready)
        self.assertFalse(
            compile_governance(
                self.fleet.source,
                providers,
                execution={**config, "provider": "kedgeflow"},
                unit="local",
            ).ready
        )

    def test_seeded_state_machine_conserves_occupancy(self):
        seed = 60487
        rng = random.Random(seed)
        bids = [self.fleet.operation(AGENTS[i % 3], i) for i in range(1, 11)]
        for step in range(80):
            op, binding, credential = candidate = rng.choice(bids)
            action = rng.choice(("reserve", "execute", "reconcile", "recover", "tick"))
            if action == "reserve":
                self.run_local.reserve(*candidate)
            elif action == "execute":
                self.fleet.execute(candidate)
            elif action == "reconcile":
                self.run_local.reconcile(*candidate)
            elif action == "tick":
                self.fleet.clock.value += timedelta(seconds=2)
                self.run_local.monitor.tick()
            elif (
                receipt := self.run_local.reconcile(op, binding, credential)["receipt"]
            ) is not None:
                self.run_local.monitor.recover(
                    op, receipt["id"], "independent-health", self.fleet.recovery
                )
            with self.run_local.target.transaction() as db:
                rows = list(
                    db.execute(
                        "SELECT principal,quantity FROM capacity_hold WHERE state IN (?,?,?,?)",
                        aggregate.LIVE,
                    )
                )
                trace = f"seed={seed} step={step} operation={op.id} action={action}"
                self.assertLessEqual(sum(row["quantity"] for row in rows), 5, trace)
                for actor in AGENTS:
                    self.assertLessEqual(
                        sum(
                            row["quantity"] for row in rows if row["principal"] == actor
                        ),
                        3,
                        trace,
                    )
