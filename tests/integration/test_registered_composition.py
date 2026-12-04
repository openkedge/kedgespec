"""Exercise a separately structured provider through the registered SDK."""

import json
import sqlite3
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

from kedgespec.execution.extension import registration_pin
from kedgespec.sdk import Harness
from kedgespec.serialization import ValidationError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "examples/independent-provider-trial"))
from allocation_trial import provider, registration

EXPECTED = json.loads(
    (ROOT / "conformance/registered/composition-vectors.json").read_bytes()
)["cases"]


class RegisteredComposition(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.declaration = registration.read("composition-governance")
        self.records = registration.review(True)
        self.qualification = self.records["qualification"]["composition"]["id"]
        self.registry = registration.register(
            self.records, self.records["pin"], self.qualification
        )
        self.compiled = self.compile(self.registry, self.declaration)
        self.operator = b"fixture approver"
        self.actors = {
            "scheduler-a": ("trial://a", b"fixture a"),
            "scheduler-b": ("trial://b", b"fixture b"),
        }
        self.target = provider.Target(self.root / "target.sqlite")
        self.target.initialize(self.actors)
        self.target.activate(self.compiled)
        self.observation = provider.Witness(
            "pool-observer", "live-pool-observation", b"fixture observation"
        )
        self.recovery = provider.Witness(
            "job-completion-verifier", "verified-job-completion", b"fixture recovery"
        )
        self.observer = provider.FixtureObserver(
            self.target, self.observation, self.recovery
        )
        self.application = self.application_for(self.compiled, "harness")

    def compile(self, registry, declaration):
        return registry.compile(
            registration.PROVIDER,
            "trial",
            declaration,
            registration.read("projections"),
        )

    def application_for(self, compiled, output):
        directory = self.root / output
        compiled.compilation.write(directory)
        return provider.AllocationProvider(
            self.target,
            compiled,
            Harness.from_file(directory / "harness.bundle.json"),
            self.operator,
            self.observation,
            self.recovery,
        )

    def candidate(
        self, identifier, units=4, pool="priority", principal="scheduler-a", **overrides
    ):
        state = self.observer.state(pool)
        workload, credential = self.actors[principal]
        fields = {
            "id": identifier,
            "principal": principal,
            "workload": workload,
            "resource": pool,
            "incarnation": state["incarnation"],
            "state_version": state["version"],
            "scope": "trial",
            "parameters": {
                "units": units,
                "authority_epoch": self.observer.authority_epoch(principal),
            },
        }
        operation = self.compiled.operation(**{**fields, **overrides})
        return operation, credential, self.observer.observe(operation)

    def approve(self, candidate):
        self.application.request(*candidate)
        return self.application.grant(candidate[0], self.operator)

    def test_descriptor_requires_review_and_content_integrity(self):
        self.assertEqual(
            self.compiled.compatibility()["composition"]["status"],
            EXPECTED["reviewed_common_writer"],
        )
        with self.assertRaisesRegex(
            ValidationError, "separately approved qualification"
        ):
            registration.register(self.records, self.records["pin"])
        altered = deepcopy(self.records)
        altered["qualification"]["composition"]["boundary"] = "different-owner"
        pin = registration_pin(altered["manifest"], altered["qualification"])
        with self.assertRaisesRegex(ValidationError, "stale qualification digest"):
            registration.register(altered, pin, self.qualification)
        changed = deepcopy(self.declaration)
        changed["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] += 1
        with self.assertRaisesRegex(
            ValidationError, "ordinary-allocation/current-pool"
        ):
            self.compile(self.registry, changed)

    def test_authority_binding_and_freshness_fail_closed(self):
        original = self.candidate("original")
        before = self.observer.inspect()
        obs = self.observation
        wrong_issuer = provider.Witness("other-issuer", obs.purpose, b"other key")
        substitutions = [
            (
                self.candidate("actor", principal="scheduler-a", workload="other"),
                "ACTOR_NOT_ENROLLED",
            ),
            (
                self.candidate("principal", principal="scheduler-a")[0:1]
                + (self.actors["scheduler-b"][1], original[2]),
                "ACTOR_NOT_ENROLLED",
            ),
            (self.candidate("incarnation", incarnation="other"), "TARGET_CHANGED"),
            (self.candidate("version", state_version=99), "TARGET_CHANGED"),
            (
                (
                    *original[:2],
                    self.observer.observe(original[0], at=provider.now() - obs.max_age),
                ),
                "OBSERVATION_INVALID_OR_STALE",
            ),
            (
                (*original[:2], wrong_issuer.issue(original[2]["terms"])),
                "OBSERVATION_INVALID_OR_STALE",
            ),
        ]
        for candidate, code in substitutions:
            with self.subTest(candidate=candidate[0].id):
                self.assertEqual(self.application.allocate(*candidate)["code"], code)
        with self.target.connect(write=True) as db:
            db.execute("UPDATE actor SET epoch=epoch+1 WHERE principal='scheduler-a'")
        self.assertEqual(
            self.application.allocate(*original)["code"], "STALE_AUTHORITY"
        )
        self.assertEqual(self.observer.inspect(), before)

    def test_approval_revocation_expiry_and_scope(self):
        missing = self.candidate("missing")
        self.assertEqual(
            self.application.allocate(*missing)["code"], "APPROVAL_OUTSTANDING"
        )
        self.application.request(*missing)
        with self.assertRaisesRegex(provider.Refused, "OPERATOR_NOT_ENROLLED"):
            self.application.grant(missing[0], b"wrong approver")
        grant = self.application.grant(missing[0], self.operator)
        wrong = self.candidate("missing", units=3)
        self.assertEqual(
            self.application.allocate(*wrong, grant=grant)["code"],
            "APPROVAL_BINDING_MISMATCH",
        )
        self.application.revoke(missing[0], self.operator)
        self.assertEqual(
            self.application.allocate(*missing, grant=grant)["code"],
            "APPROVAL_NOT_CURRENT",
        )
        expired = self.candidate("expired")
        grant = self.approve(expired)
        with self.target.connect(write=True) as db:
            db.execute("UPDATE approval SET expires_at=0 WHERE grant_id=?", (grant,))
        self.assertEqual(
            self.application.allocate(*expired, grant=grant)["code"],
            "APPROVAL_NOT_CURRENT",
        )
        self.assertEqual(self.observer.inspect()["allocations"], [])

    def test_atomic_rollback_at_each_storage_boundary(self):
        candidate = self.candidate("abort")
        grant = self.approve(candidate)
        before = self.observer.inspect()
        for phase in (
            "AFTER UPDATE OF state ON approval",
            "AFTER UPDATE ON pool",
            "AFTER INSERT ON allocation",
            "AFTER INSERT ON duty",
        ):
            with self.subTest(phase=phase):
                with self.target.connect(write=True) as db:
                    db.execute(
                        f"CREATE TRIGGER interrupted {phase} BEGIN SELECT RAISE(ABORT,'fixture abort'); END"
                    )
                try:
                    with self.assertRaisesRegex(
                        sqlite3.IntegrityError, "fixture abort"
                    ):
                        self.application.allocate(*candidate, grant=grant)
                finally:
                    with self.target.connect(write=True) as db:
                        db.execute("DROP TRIGGER interrupted")
                self.assertEqual(self.observer.inspect(), before)
                self.assertEqual(
                    self.application.reconcile(*candidate[:2])["status"],
                    EXPECTED["failure_before_duty"],
                )

    def test_concurrent_retry_uses_exact_original_and_consumes_once(self):
        request = self.candidate("contending")
        grant = self.approve(request)
        start = Barrier(2)

        def submit(_):
            start.wait(timeout=5)
            return self.application.allocate(*request, grant=grant)

        with ThreadPoolExecutor(max_workers=2) as threads:
            outcomes = list(threads.map(submit, range(2)))
        self.assertCountEqual(
            [item["status"] for item in outcomes],
            EXPECTED["same_approval_concurrent_commit"],
        )
        self.assertEqual(outcomes[0]["receipt"], outcomes[1]["receipt"])
        state = self.observer.inspect()
        self.assertEqual(len(state["duties"]), 1)
        self.assertEqual(state["approval"], {"contending": "CONSUMED"})
        restored = self.compiled.restore_original(request[0].document)
        self.assertEqual(
            self.application.reconcile(restored, request[1])["status"],
            EXPECTED["recover_exact_original"],
        )
        bad = self.candidate("contending", units=3)
        self.assertEqual(
            self.application.reconcile(*bad[:2])["code"],
            EXPECTED["substituted_original"],
        )
        corrupt = deepcopy(request[0].document)
        corrupt["parameters"]["units"] = 3
        with self.assertRaisesRegex(ValidationError, "operation shape or binding"):
            self.compiled.restore_original(corrupt)

    def test_contraction_and_stale_active_governance_preserve_liability(self):
        original = self.candidate("committed")
        self.assertEqual(
            self.application.allocate(*original, grant=self.approve(original))[
                "status"
            ],
            "COMMITTED",
        )
        delegated = self.candidate("ceiling", units=3, pool="standard")
        self.assertEqual(
            self.application.allocate(*delegated, grant=self.approve(delegated))[
                "code"
            ],
            "DELEGATED_CEILING_EXCEEDED",
        )
        changed = deepcopy(self.declaration)
        changed["budgets"][0]["limit"] = 3
        changed["budgets"][0]["ceilings"] = {"scheduler-a": 3, "scheduler-b": 3}
        records = registration.review(True, declaration=changed)
        reviewed = records["qualification"]["composition"]["id"]
        contract = self.compile(
            registration.register(records, records["pin"], reviewed), changed
        )
        self.target.activate(contract, previous=self.compiled.enforcement)
        self.assertEqual(
            self.application.allocate(*delegated)["code"], "STALE_GOVERNANCE"
        )
        provider_after = self.application_for(contract, "contraction")
        self.compiled = contract
        candidate = self.candidate("during-drain", units=1, pool="standard")
        self.assertEqual(
            provider_after.allocate(*candidate)["code"], "APP_CAPACITY_EXHAUSTED"
        )
        self.assertEqual(
            provider_after.reconcile(*original[:2])["status"], "HISTORICAL_RESULT"
        )
        self.assertEqual(self.observer.state("priority")["used"], 4)

    def test_reasoning_failure_cannot_remove_committed_outcome_or_duty(self):
        request = self.candidate("publication", units=2)

        def report(_):
            raise OSError("optional publisher unavailable")

        result = self.application.allocate(*request, publish_reasoning=report)
        self.assertEqual(result["reasoning_publication"], "FAILED")
        self.assertEqual(self.observer.state("priority")["used"], 2)
        self.assertEqual(len(self.observer.inspect()["duties"]), 1)
        self.assertEqual(
            self.application.reconcile(*request[:2])["receipt"], result["receipt"]
        )
        missing = self.candidate("absent", units=2)
        self.assertEqual(
            self.application.reconcile(*missing[:2])["status"],
            EXPECTED["absent_original"],
        )

    def test_unavailable_original_query_preserves_unknown(self):
        request = self.candidate("unreachable")
        application = provider.AllocationProvider(
            provider.Target(self.root / "unreachable.sqlite"),
            self.compiled,
            self.application.harness,
            self.operator,
            self.observation,
            self.recovery,
        )
        self.assertEqual(
            application.reconcile(*request[:2]),
            {
                "status": EXPECTED["absent_original"],
                "code": "ORIGINAL_QUERY_UNAVAILABLE",
            },
        )
