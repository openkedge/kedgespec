import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from unittest.mock import patch

from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.contracts import identity
from kedgespec.execution.evidence import (
    HmacEvidenceVerifier,
    SystemClock,
    TrustedIssuer,
    attest,
)
from kedgespec.execution.operations import load_operation, restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.records import record
from kedgespec.lifecycle.recovery import recover
from kedgespec.lifecycle.runtime import active_harness, authorize
from kedgespec.lifecycle.state import StateStore
from kedgespec.lifecycle.workspace import Workspace, initialize, write_json
from kedgespec.reasoning.execution import (
    dependency,
    execution_record,
    revalidate,
    verify_record,
)
from kedgespec.serialization import (
    ValidationError,
    digest,
    read_document,
    validate_structure,
)

HERE = Path(__file__).resolve().parents[2] / "examples" / "governed-execution"
PRINCIPAL = "sre-agent"
WORKLOAD = "spiffe://test/sre"
TOKEN = b"local test credential material only" * 2


class Clock:
    value = datetime(2026, 11, 29, 16, tzinfo=UTC)

    def now(self):
        return self.value

    def shift(self, *, seconds=0, microseconds=0):
        self.value += timedelta(seconds=seconds, microseconds=microseconds)


class RestartConformance(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.workspace = initialize(Path(temp.name), execution=True)
        self.source = read_document(HERE / "governance.yaml")
        self.install(self.source)
        self.clock = Clock()
        self.issuer = TrustedIssuer(
            "trusted_monitoring", b"sample health issuer only not secret" * 2
        )
        self.verifier = HmacEvidenceVerifier(
            {
                "monitor": self.issuer,
                "second": self.issuer,
                "other": TrustedIssuer("other", b"other test issuer information" * 2),
            }
        )
        self.runtime = LocalRestart(self.workspace, self.verifier, clock=self.clock)
        self.runtime.target.enroll(PRINCIPAL, WORKLOAD, TOKEN)
        self.runtime.target.create("instance", "inc-1")

    def install(self, source):
        write_json(self.workspace.path("source"), source)
        plan = create(self.workspace)
        self.assertEqual(
            "READY_FOR_EFFECT_ADMISSION", plan["manifest"]["deployment_status"]
        )
        LocalApproval().approve(self.workspace, plan, plan["id"])
        self.assertEqual("DEPLOYED", apply(self.workspace, plan)["status"])
        return plan

    def operation(
        self,
        *,
        name="restart-1",
        mode="graceful",
        resource="instance",
        incarnation="inc-1",
        version=0,
    ):
        return restart(
            self.runtime.current_contract(),
            id=name,
            principal=PRINCIPAL,
            workload=WORKLOAD,
            resource=resource,
            incarnation=incarnation,
            state_version=version,
            scope="production",
            mode=mode,
        )

    def envelope(
        self, op, *, value=True, age=0, lifetime=90, issuer="monitor", trust=None
    ):
        now = self.clock.now()
        return attest(
            op,
            issuer,
            trust or self.issuer,
            value=value,
            observed_at=now - timedelta(seconds=age),
            expires_at=now + timedelta(seconds=lifetime),
        )

    def bound(self):
        op = self.operation()
        return op, self.runtime.prepare(op, TOKEN)["binding"]

    def unchanged(self):
        self.assertEqual(0, self.runtime.target.resource("instance")["restart_count"])

    def test_actually_commits_and_cross_plane_records_resolve(self):
        op = self.operation(mode="force")
        snapshot = Snapshot(
            "early", self.clock.now(), (Observation("obs", "instance_unhealthy", True),)
        )
        harness, _ = active_harness(self.workspace)
        first = harness.preflight(op.action, snapshot)
        gateway = authorize(self.workspace, Proposal(op.action, snapshot))["judgments"][
            0
        ]
        prepared = self.runtime.prepare(
            op, TOKEN, proposal_dependencies=(first.id, gateway["id"])
        )
        self.assertEqual(
            [first.id, gateway["id"]], prepared["records"][0]["dependencies"]
        )
        result = self.runtime.execute(
            op, prepared["binding"], TOKEN, (self.envelope(op),)
        )
        receipt = result["receipt"]
        self.assertEqual("COMMITTED", result["status"])
        validate_structure("effect-receipt", receipt, "0.4")
        row = self.runtime.target.resource("instance")
        self.assertEqual(
            (1, 1, 0, "force"),
            (row["version"], row["restart_count"], row["unhealthy"], row["last_mode"]),
        )
        self.assertEqual(op.digest, receipt["operation"]["digest"])
        entries = {item["id"]: item for item in self.runtime.records()}
        admitted = entries[receipt["admission"]]
        self.assertEqual("ADMISSION_PERMITTED", admitted["event"])
        self.assertIn("restart-unhealthy", admitted["rules"])
        self.assertTrue(admitted["evidence"])
        for entry in entries.values():
            verify_record(entry)

    def test_favorable_preflight_and_gateway_are_insufficient(self):
        op, binding = self.bound()
        snapshot = Snapshot(
            "early",
            self.clock.now(),
            (Observation("health", "instance_unhealthy", True),),
        )
        self.assertEqual(
            "FEASIBLE_AT_SNAPSHOT",
            active_harness(self.workspace)[0].preflight(op.action, snapshot).verdict,
        )
        self.assertEqual(
            "CEDAR_AUTHORIZED",
            authorize(self.workspace, Proposal(op.action, snapshot))["judgments"][0][
                "verdict"
            ],
        )
        denial = self.runtime.execute(op, binding, TOKEN, ())
        self.assertEqual("EVIDENCE_MISSING", denial["code"])
        self.assertNotIn("receipt", denial)
        self.unchanged()

    def test_evidence_integrity_matrix(self):
        op, binding = self.bound()
        valid = self.envelope(op)
        missing_time = {
            key: value for key, value in valid.items() if key != "observed_at"
        }
        other_op = self.operation(name="alternate", resource="other")
        tests = (
            ((self.envelope(op, issuer="unknown"),), "UNKNOWN_EVIDENCE_ISSUER"),
            (({**valid, "signature": "0" * 64},), "INVALID_EVIDENCE_AUTHENTICATION"),
            (({**valid, "schema": "other-schema"},), "INVALID_EVIDENCE_SCHEMA"),
            ((missing_time,), "INVALID_EVIDENCE_SCHEMA"),
            (
                (
                    self.envelope(
                        op, issuer="other", trust=self.verifier._issuers["other"]
                    ),
                ),
                "EVIDENCE_PROFILE_MISMATCH",
            ),
            ((self.envelope(other_op),), "EVIDENCE_BINDING_MISMATCH"),
            ((self.envelope(op, age=-1),), "FUTURE_EVIDENCE"),
            ((self.envelope(op, age=2, lifetime=0),), "EVIDENCE_EXPIRED"),
            (
                (valid, self.envelope(op, value=False, issuer="second")),
                "CONFLICTING_EVIDENCE",
            ),
        )
        for evidence, expected in tests:
            with self.subTest(code=expected):
                rejection = self.runtime.execute(op, binding, TOKEN, evidence)
                self.assertEqual(expected, rejection["code"])
                self.assertNotIn("receipt", rejection)
                self.unchanged()
        self.runtime.target.revoke_issuer("monitor")
        self.assertEqual(
            "EVIDENCE_ISSUER_REVOKED",
            self.runtime.execute(op, binding, TOKEN, (valid,))["code"],
        )

    def test_system_clock_rejects_future_and_expired_evidence_after_restart(self):
        self.clock = SystemClock()
        self.runtime = LocalRestart(self.workspace, self.verifier)
        op, binding = self.bound()
        issued = self.clock.now()
        expired = attest(
            op,
            "monitor",
            self.issuer,
            value=True,
            observed_at=issued,
            expires_at=issued + timedelta(milliseconds=30),
        )
        future = self.envelope(op, age=-120, lifetime=180)
        sleep(0.05)

        # Resume the outstanding operation with a new provider instance and its default clock.
        self.runtime = LocalRestart(self.workspace, self.verifier)
        for envelope, code in (
            (expired, "EVIDENCE_EXPIRED"),
            (future, "FUTURE_EVIDENCE"),
        ):
            with self.subTest(code=code):
                result = self.runtime.execute(op, binding, TOKEN, (envelope,))
                self.assertEqual(result["code"], code)
                self.assertNotIn("receipt", result)
                self.unchanged()
        result = self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))
        self.assertEqual(result["status"], "COMMITTED")
        self.assertEqual(self.runtime.target.resource("instance")["restart_count"], 1)

    def test_maximum_age_is_inclusive_and_expiry_is_exclusive(self):
        op, binding = self.bound()
        envelope = self.envelope(op)
        self.clock.shift(seconds=30, microseconds=1)
        self.assertEqual(
            "EVIDENCE_TOO_OLD",
            self.runtime.execute(op, binding, TOKEN, (envelope,))["code"],
        )
        self.unchanged()
        boundary = self.envelope(op, age=30)
        committed = self.runtime.execute(op, binding, TOKEN, (boundary,))
        self.assertEqual("COMMITTED", committed["status"])
        admitted = next(
            item
            for item in committed["records"]
            if item["event"] == "ADMISSION_PERMITTED"
        )
        at_boundary = revalidate(
            admitted, self.runtime.current_contract(), op, {}, self.clock.now()
        )
        self.assertEqual([], at_boundary["explanation"]["changes"])
        self.clock.shift(microseconds=1)
        after_boundary = revalidate(
            admitted, self.runtime.current_contract(), op, {}, self.clock.now()
        )
        self.assertEqual(
            "REFRESH_EVIDENCE",
            after_boundary["explanation"]["changes"][0]["consequence"],
        )

    def test_evidence_expiring_during_transaction_rolls_back_mutation(self):
        op, binding = self.bound()
        envelope = self.envelope(op, lifetime=1)
        with patch.object(
            self.runtime,
            "_before_commit",
            side_effect=lambda: self.clock.shift(seconds=1),
        ):
            result = self.runtime.execute(op, binding, TOKEN, (envelope,))
        self.assertEqual("REJECTED", result["status"])
        self.assertNotIn("receipt", result)
        self.unchanged()

    def test_credential_revocation_and_reenrollment_invalidate_old_binding(self):
        op, binding = self.bound()
        signed = (self.envelope(op),)
        self.assertEqual(
            "ACTOR_UNAUTHENTICATED",
            self.runtime.execute(op, binding, b"wrong", signed)["code"],
        )
        self.runtime.target.revoke_authority(PRINCIPAL, WORKLOAD)
        self.assertEqual(
            "AUTHORITY_REVOKED",
            self.runtime.execute(op, binding, TOKEN, signed)["code"],
        )
        self.runtime.target.enroll(PRINCIPAL, WORKLOAD, TOKEN)
        self.assertEqual(
            "AUTHORITY_REVOKED",
            self.runtime.execute(op, binding, TOKEN, signed)["code"],
        )
        self.unchanged()

    def test_operation_substitution_and_wrong_audience_fail(self):
        op, binding = self.bound()
        for changes in (
            {"mode": "force"},
            {"resource": "another"},
            {"incarnation": "inc-2"},
            {"version": 1},
        ):
            with self.subTest(changes=changes):
                replacement = self.operation(**changes)
                self.assertEqual(
                    "OPERATION_SUBSTITUTION",
                    self.runtime.execute(
                        replacement, binding, TOKEN, (self.envelope(op),)
                    )["code"],
                )
        with self.assertRaises(ValidationError):
            load_operation({**op.document, "parameters": {"mode": "force"}})
        for action in (
            {"type": "other", "version": "1"},
            {"type": "restart_instance", "version": "2"},
        ):
            with self.assertRaises(ValidationError):
                load_operation({**op.document, "action": action})
        other = self.operation(name="another-request")
        parts = {k: v for k, v in other.document.items() if k != "digest"} | {
            "audience": "wrong/target"
        }
        wrong = load_operation(
            {**parts, "digest": identity("governed-operation", parts)}
        )
        with self.assertRaisesRegex(
            ValidationError, "active contract and target audience"
        ):
            self.runtime.prepare(wrong, TOKEN)
        self.unchanged()

    def test_target_version_and_incarnation_are_independently_checked(self):
        op, binding = self.bound()
        self.runtime.target.change("instance", unhealthy=True, incarnation="new")
        result = self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))
        self.assertEqual("TARGET_VERSION_CHANGED", result["code"])
        self.unchanged()

    def test_replay_is_single_effect_across_readers_and_restarts(self):
        op, binding = self.bound()
        envelope = self.envelope(op)
        other = LocalRestart(
            Workspace.load(self.workspace.root), self.verifier, clock=self.clock
        )
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(engine.execute, op, binding, TOKEN, (envelope,))
                for engine in (self.runtime, other, self.runtime, other)
            ]
            replies = [future.result(timeout=15) for future in futures]
        self.assertCountEqual(
            ["COMMITTED", "REPLAYED", "REPLAYED", "REPLAYED"],
            [value["status"] for value in replies],
        )
        self.assertEqual(1, other.target.resource("instance")["restart_count"])
        self.assertEqual(1, len({reply["receipt"]["id"] for reply in replies}))

    def test_failure_before_commit_leaves_no_receipt_and_lost_ack_is_query_only(self):
        op, binding = self.bound()
        signed = (self.envelope(op),)
        with patch.object(
            self.runtime,
            "_before_commit",
            side_effect=sqlite3.OperationalError("injected rollback"),
        ):
            failed = self.runtime.execute(op, binding, TOKEN, signed)
        self.assertEqual("REJECTED", failed["status"])
        self.assertEqual("EFFECT_REJECTED", failed["records"][0]["event"])
        self.assertIsNone(self.runtime.reconcile(op, binding, TOKEN)["receipt"])
        self.unchanged()
        with patch.object(
            self.runtime, "_acknowledge", side_effect=OSError("lost reply")
        ):
            unknown = self.runtime.execute(op, binding, TOKEN, signed)
        self.assertEqual("OUTCOME_UNKNOWN", unknown["status"])
        self.assertNotIn("receipt", unknown)
        recovered = self.runtime.reconcile(op, binding, TOKEN)
        self.assertEqual("RECONCILED", recovered["status"])
        self.assertEqual(op.digest, recovered["receipt"]["operation"]["digest"])
        self.assertEqual(1, self.runtime.target.resource("instance")["restart_count"])

    def test_tenets_preserve_bound_authority_but_mandatory_roundtrip_invalidates(self):
        op, binding = self.bound()
        pending = self.operation(name="pending-other")
        second = self.runtime.prepare(pending, TOKEN)["binding"]
        old = self.runtime.current_contract()
        epoch = StateStore(self.workspace).read()["policy_epoch"]
        discretion = {**self.source, "revision": "discretion", "tenets": []}
        self.install(discretion)
        new = self.runtime.current_contract()
        self.assertNotEqual(old["id"], new["id"])
        self.assertEqual(
            old["governance"]["enforcement_digest"],
            new["governance"]["enforcement_digest"],
        )
        self.assertEqual(epoch, StateStore(self.workspace).read()["policy_epoch"])
        self.assertEqual(
            "COMMITTED",
            self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))["status"],
        )
        stricter = deepcopy(self.source)
        stricter["revision"] = "mandatory-different"
        stricter["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] = 5
        self.install(stricter)
        self.install(self.source)
        self.assertEqual(epoch + 2, StateStore(self.workspace).read()["policy_epoch"])
        self.assertEqual(
            "STALE_EXECUTION_CONTRACT",
            self.runtime.execute(pending, second, TOKEN, (self.envelope(pending),))[
                "code"
            ],
        )
        self.assertIsNotNone(self.runtime.reconcile(op, binding, TOKEN)["receipt"])

    def test_current_mandatory_denial_prevents_protected_effect(self):
        denied = deepcopy(self.source)
        denied["revision"] = "prohibit-restart"
        forbidden = deepcopy(denied["hard_policies"][0])
        forbidden["id"] = "explicit-restart-forbid"
        forbidden["selector"]["actions"] = ["restart_instance"]
        denied["hard_policies"].append(forbidden)
        self.install(denied)
        op, binding = self.bound()
        decision = self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))
        self.assertEqual("CURRENT_MANDATORY_DENIED", decision["code"])
        self.assertIn("explicit-restart-forbid", decision["records"][-1]["rules"])
        self.unchanged()

    def test_precondition_and_issuer_adoption_are_effect_profile_sensitive(self):
        raw = deepcopy(self.source)
        raw["mandates"][0]["requirements"][0]["payload"]["source_profile"] = (
            "not-configured"
        )
        config = self.workspace.execution()
        matching = compile_governance(
            self.source, self.workspace.providers(), execution=config, unit="sre"
        )
        legacy = compile_governance(self.source, self.workspace.providers())
        blocked = compile_governance(
            raw, self.workspace.providers(), execution=config, unit="sre"
        )
        self.assertTrue(matching.effect_ready)
        self.assertFalse(matching.stateless_ready)
        self.assertEqual("ANALYSIS_ONLY", legacy.manifest["deployment_status"])
        self.assertEqual("ANALYSIS_ONLY", blocked.manifest["deployment_status"])
        self.assertIn(
            "EXECUTION_REQUIREMENT_UNSUPPORTED",
            {item["code"] for item in blocked.manifest["unsupported"]},
        )

    def test_historical_effect_revalidation_preserves_receipt(self):
        op, binding = self.bound()
        result = self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))
        latest = result["records"][-1]
        self.runtime.target.revoke_authority(PRINCIPAL, WORKLOAD)
        self.clock.shift(seconds=91)
        revised = revalidate(
            latest,
            self.runtime.current_contract(),
            op,
            {("authority_epoch", "principal"): "2"},
            self.clock.now(),
        )
        self.assertTrue(revised["explanation"]["historical_effect_preserved"])
        self.assertEqual(
            {"REFRESH_EVIDENCE", "REVALIDATE_AUTHORITY"},
            {item["consequence"] for item in revised["explanation"]["changes"]},
        )
        self.assertEqual(latest["id"], revised["dependencies"][0])
        self.assertEqual(
            result["receipt"], self.runtime.reconcile(op, binding, TOKEN)["receipt"]
        )
        prior = execution_record(
            self.runtime.current_contract(),
            op,
            "DEPENDENCIES_REVALIDATED",
            self.clock.now(),
            typed=(dependency("tenet", "policy", digest("before")),),
            explanation={},
        )
        changed = revalidate(
            prior,
            self.runtime.current_contract(),
            op,
            {("tenet", "policy"): digest("after")},
            self.clock.now(),
        )
        self.assertEqual(
            "RECONSIDER_PREFERENCE", changed["explanation"]["changes"][0]["consequence"]
        )

    def test_provider_verification_failure_and_recovery_block_active_effect(self):
        op, binding = self.bound()
        src = {**self.source, "revision": "verify-next", "tenets": []}
        write_json(self.workspace.path("source"), src)
        plan = create(self.workspace)
        LocalApproval().approve(self.workspace, plan, plan["id"])
        with patch(
            "kedgespec.lifecycle.apply.verify_execution",
            side_effect=ValidationError("prepare failed"),
        ):
            self.assertEqual(
                "PREPARATION_FAILED", apply(self.workspace, plan)["status"]
            )
        from kedgespec.lifecycle.providers import verify_execution

        count = 0

        def verify(compiled):
            nonlocal count
            count += 1
            if count == 2:
                raise ValidationError("effect adoption outcome unresolved")
            return verify_execution(compiled)

        with patch("kedgespec.lifecycle.apply.verify_execution", side_effect=verify):
            self.assertEqual("RECOVERY_REQUIRED", apply(self.workspace, plan)["status"])
        self.assertEqual(
            "GOVERNANCE_UNRESOLVED",
            self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))["code"],
        )
        self.unchanged()
        self.assertEqual("DEPLOYED", recover(self.workspace)["status"])
        self.assertEqual(
            "COMMITTED",
            self.runtime.execute(op, binding, TOKEN, (self.envelope(op),))["status"],
        )


class ApprovalContinuity(unittest.TestCase):
    def test_original_external_verifier_is_required_and_exact_receipt_is_pinned(self):
        with TemporaryDirectory() as temp:
            workspace = initialize(Path(temp))
            write_json(
                workspace.path("source"),
                read_document(HERE.parent / "cross-plane-sre" / "governance.yaml"),
            )
            plan = create(workspace)

            class Verifier:
                mechanism = "isolated-test-authority"

                def __init__(self, receipt):
                    self.receipt = receipt

                def verify(self, work, saved):
                    if self.receipt is None:
                        raise ValidationError(
                            "external authority could not verify receipt"
                        )
                    return self.receipt

            def receipt(issuer):
                return record(
                    workspace,
                    "PLAN_APPROVED",
                    0,
                    plan=plan,
                    artifacts=(plan["compilation"],),
                    assurance="LOCAL_OPERATOR",
                    issuer=issuer,
                    detail={"mechanism": Verifier.mechanism},
                )

            valid = Verifier(receipt("external-test-authority"))
            with patch(
                "kedgespec.lifecycle.apply._finalize",
                side_effect=ValidationError("interrupted after switch"),
            ):
                self.assertEqual(
                    "RECOVERY_REQUIRED",
                    apply(workspace, plan, verifier=valid)["status"],
                )
            reloaded = Workspace.load(workspace.root)
            LocalApproval().approve(reloaded, plan, plan["id"])
            for wrong in (None, Verifier(None), Verifier(receipt("different"))):
                with self.subTest(verifier=wrong):
                    self.assertEqual(
                        "RECOVERY_REQUIRED", recover(reloaded, verifier=wrong)["status"]
                    )
                    self.assertIsNotNone(StateStore(reloaded).read()["pending"])
            self.assertEqual("DEPLOYED", recover(reloaded, verifier=valid)["status"])
