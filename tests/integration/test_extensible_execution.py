import runpy
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kedgespec.adapters.governed import inspect_candidate, invoke_candidate
from kedgespec.execution.approvals import ApprovalError
from kedgespec.execution.evidence import attest
from kedgespec.execution.extension import Registry, registration_pin
from kedgespec.execution.operations import Operation
from kedgespec.execution.profiles import identity
from kedgespec.language import resolve
from kedgespec.serialization import ValidationError, bytes_digest, digest, read_document

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
FIXTURE = EXAMPLES / "extensible-governed-execution"


class Clock:
    now_at = datetime(2026, 12, 1, tzinfo=UTC)

    def now(self):
        return self.now_at


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.fixture = runpy.run_path(str(FIXTURE / "provider.py"))
        self.record = self.fixture["registration"](
            bytes_digest((FIXTURE / "qualification.json").read_bytes())
        )
        self.act, self.owner = b"a" * 32, b"b" * 32
        self.registry = self.fixture["install_registry"](
            self.record, {registration_pin(*self.record[1:])}
        )
        self.clock = Clock()
        projections = read_document(EXAMPLES / "cross-plane-sre" / "providers.yaml")
        self.provider = self.fixture["ConfigurationProvider"](
            self.directory / "effects.db", self.registry, projections, clock=self.clock
        )
        self.provider.target.enroll("developer", "workload", self.act)
        self.provider.target.enroll("developer", "other-workload", b"c" * 32)
        self.provider.enroll_approver("change-owner", "sandbox", self.owner)
        for target in ("test-config", "protected-config"):
            self.provider.seed(target)
        self.source = resolve(FIXTURE / "governance.yaml").document
        self.activate(self.source)

    def activate(self, source):
        self.provider.activate(source, self.provider.plan(source)["id"])

    def op(
        self,
        identifier="update",
        *,
        value="new",
        resource="test-config",
        workload="workload",
    ):
        return self.provider.construct(
            id=identifier,
            principal="developer",
            workload=workload,
            scope="sandbox",
            resource=resource,
            incarnation="test-incarnation",
            state_version=0,
            parameters={"value": value},
        )

    def grant(self, operation, *, lifetime=900):
        request = self.provider.request_approvals(operation, self.act)[0]
        return self.provider.decide(request, operation, self.owner, lifetime=lifetime)

    def test_registration_rejects_unknown_duplicate_unapproved_and_changed_implementation(
        self,
    ):
        action, manifest, qualification = self.record
        pin = registration_pin(manifest, qualification)
        artifact = self.directory / "installed.py"
        artifact.write_bytes((FIXTURE / "provider.py").read_bytes())
        registry = Registry({pin})
        with self.assertRaisesRegex(ValidationError, "unknown registered action"):
            registry.register_provider(artifact, manifest, qualification)
        registry.register_descriptor(action)
        with self.assertRaisesRegex(ValidationError, "duplicate"):
            registry.register_descriptor(action)
        with self.assertRaisesRegex(ValidationError, "duplicate provider"):
            registry.register_provider(artifact, manifest, qualification)
            registry.register_provider(artifact, manifest, qualification)
        unapproved = Registry(set())
        unapproved.register_descriptor(action)
        with self.assertRaisesRegex(ValidationError, "operator approval"):
            unapproved.register_provider(artifact, manifest, qualification)
        artifact.write_text("# modified")
        with self.assertRaisesRegex(ValidationError, "implementation digest"):
            registry.compile(
                manifest["provider"], "test", self.source, self.provider.projections
            )

    def test_registration_rejects_invalid_schema_and_wrong_qualification(self):
        action, manifest, q = (deepcopy(item) for item in self.record)
        action["parameter_schema"]["properties"]["value"]["$ref"] = "unresolved"
        action["id"] = identity(
            "action-descriptor", {k: v for k, v in action.items() if k != "id"}
        )
        with self.assertRaisesRegex(ValidationError, "scalar"):
            Registry(set()).register_descriptor(action)
        for key, changed, message in (
            ("provider", digest("unrelated"), "stale qualification"),
            ("evidence", [], "non-empty"),
        ):
            bad = {**q, key: changed}
            registry = Registry({registration_pin(manifest, bad)})
            registry.register_descriptor(self.record[0])
            with self.assertRaisesRegex(ValidationError, message):
                registry.register_provider(FIXTURE / "provider.py", manifest, bad)
        unsupported = deepcopy(self.source)
        unsupported["mandates"][0]["requirements"][0]["payload"]["authority"] = (
            "different"
        )
        with self.assertRaisesRegex(ValidationError, "unqualified requirement"):
            self.provider.plan(unsupported)

    def test_expiry_revocation_and_wrong_approver(self):
        expired = self.op("expired")
        request = self.provider.request_approvals(expired, self.act)[0]
        with self.assertRaisesRegex(ApprovalError, "APPROVER_UNAUTHORIZED"):
            self.provider.decide(request, expired, b"z" * 32)
        at_issue = self.provider.decide(request, expired, self.owner, lifetime=5)
        self.clock.now_at += timedelta(seconds=5)
        self.assertEqual(
            self.provider.invoke(expired, self.act, grants=[at_issue["id"]])["code"],
            "APPROVAL_EXPIRED",
        )
        revoked = self.op("revoked")
        grant = self.grant(revoked)
        self.provider.decide(grant["request"], revoked, self.owner, decision="REVOKED")
        self.assertEqual(
            self.provider.invoke(revoked, self.act, grants=[grant["id"]])["code"],
            "APPROVAL_REVOKED",
        )

    def test_operation_binding_prohibition_and_policy_generation(self):
        op = self.op()
        self.assertEqual(
            self.provider.invoke(op, self.act)["code"], "APPROVAL_OUTSTANDING"
        )
        grant = self.grant(op)
        for other, credentials in (
            (self.op("parameters", value="different"), self.act),
            (self.op("workload", workload="other-workload"), b"c" * 32),
        ):
            self.assertEqual(
                self.provider.invoke(other, credentials, grants=[grant["id"]])["code"],
                "APPROVAL_BINDING_MISMATCH",
            )
        other_resource = self.op("resource", resource="protected-config")
        self.assertEqual(
            self.provider.invoke(other_resource, self.act, grants=[grant["id"]])[
                "code"
            ],
            "CURRENT_MANDATORY_DENIED",
        )
        with self.assertRaisesRegex(ApprovalError, "APPROVAL_BINDING_MISMATCH"):
            self.provider.decide(
                grant["request"], other_resource, self.owner, decision="REVOKED"
            )
        tampered = Operation({**op.document, "parameters": {"value": "different"}})
        with self.assertRaisesRegex(ValidationError, "operation shape or binding"):
            self.provider.invoke(tampered, self.act, grants=[grant["id"]])
        changed = deepcopy(self.source)
        changed["revision"] = "mandatory-change"
        changed["hard_policies"][0]["selector"]["resources"].append("test-config")
        self.activate(changed)
        self.assertEqual(
            self.provider.invoke(op, self.act, grants=[grant["id"]])["code"],
            "STALE_AUTHORITY",
        )

    def test_single_use_rollback_concurrent_replay_and_tenet_preservation(self):
        op = self.op()
        grant = self.grant(op)
        source = deepcopy(self.source)
        source["revision"] = "tenet-change"
        source["tenets"][0]["modality"] = "SHOULD_NOT"
        self.activate(source)
        self.assertEqual(self.op().digest, op.digest)
        with patch.object(
            self.provider, "before_commit", side_effect=sqlite3.OperationalError
        ):
            self.assertEqual(
                self.provider.invoke(op, self.act, grants=[grant["id"]])["phase"],
                "OUTCOME_UNKNOWN",
            )
        with self.provider.target.transaction() as db:
            self.assertEqual(
                db.execute("SELECT state FROM operation_approval").fetchone()["state"],
                "GRANTED",
            )
            self.assertEqual(
                db.execute(
                    "SELECT version FROM config_resource WHERE id='test-config'"
                ).fetchone()["version"],
                0,
            )
        with ThreadPoolExecutor(2) as pool:
            results = list(
                pool.map(
                    lambda _: self.provider.invoke(op, self.act, grants=[grant["id"]]),
                    range(2),
                )
            )
        self.assertEqual(
            {row["phase"] for row in results}, {"EFFECT_COMMITTED", "HISTORICAL_RESULT"}
        )
        self.assertEqual(results[0]["receipt"], results[1]["receipt"])
        self.assertEqual(len(self.provider.reconcile(op, self.act)["obligations"]), 1)


class RestartInvocation(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        fleet_type = runpy.run_path(
            str(EXAMPLES / "multi-agent-governance" / "demo.py")
        )["Fleet"]
        self.fleet = fleet_type(Path(temp.name))
        self.op, self.binding, self.actor = self.fleet.operation("incident", 4)
        self.native = self.fleet.runtime
        self.inspection = inspect_candidate(
            self.native,
            {"small": (self.op, self.fleet.snapshot(self.op))},
            "small",
            self.actor,
        )

    def health(self, _):
        now = self.fleet.clock.now()
        return (
            attest(
                self.op,
                "health",
                self.fleet.issuer,
                value=True,
                observed_at=now,
                expires_at=now + timedelta(seconds=50),
            ),
        )

    def call(self, evidence=None, publish=None):
        return invoke_candidate(
            self.native,
            self.op,
            self.inspection,
            credential=self.actor,
            evidence_for=evidence or self.health,
            publish=publish,
        )

    def test_reporting_failure_keeps_commit_receipt_and_duties(self):
        def fail(_):
            raise RuntimeError("publisher unavailable")

        with patch.object(self.native, "aggregate_records", side_effect=RuntimeError):
            result = self.call(publish=fail)
        self.assertEqual(result["invocation"]["phase"], "EFFECT_COMMITTED")
        self.assertEqual(
            set(result["reporting"]["missing"]),
            {"obligations", "reasoning_publication"},
        )
        self.assertIsNone(result["invocation"]["obligations"])
        duplicate = self.call()
        self.assertEqual(duplicate["result"]["status"], "REPLAYED")
        self.assertEqual(len(duplicate["obligations"]), 1)
        self.assertEqual(self.native.target.resource("instance-4")["restart_count"], 1)

    def test_evidence_and_reservation_callback_failures_retain_liability(self):
        def fail(_):
            raise RuntimeError("evidence source unavailable")

        result = self.call(evidence=fail)
        self.assertEqual(result["invocation"]["phase"], "RESERVED_NOT_DISPATCHED")
        self.assertEqual(result["invocation"]["liability"][0]["state"], "RESERVED")
        self.assertEqual(self.native.target.resource("instance-4")["restart_count"], 0)
        self.assertEqual(self.call()["invocation"]["phase"], "EFFECT_COMMITTED")

    def test_dispatch_interruption_reopens_original_and_fences_before_release(self):
        with patch.object(self.native, "execute", side_effect=OSError):
            unknown = self.call()
        self.assertEqual(unknown["invocation"]["phase"], "RECONCILIATION_REQUIRED")
        self.assertEqual(unknown["invocation"]["liability"][0]["state"], "RESERVED")
        reopened = type(self.native)(
            self.fleet.workspace, self.fleet.evidence, clock=self.fleet.clock
        )
        self.assertEqual(
            reopened.inspect_invocation(self.op, self.actor)["phase"],
            "DISPATCH_PENDING",
        )
        self.assertIsNone(
            reopened.reconcile(self.op, self.binding, self.actor)["receipt"]
        )
        self.assertEqual(
            reopened.inspect_invocation(self.op, self.actor)["liability"], []
        )
        self.assertEqual(
            reopened.execute(self.op, self.binding, self.actor, self.health(self.op))[
                "code"
            ],
            "OPERATION_FENCED",
        )
        self.assertEqual(reopened.target.resource("instance-4")["restart_count"], 0)

    def test_lost_ack_recovers_original_receipt(self):
        self.native.lose_reply = True
        result = self.call()
        self.assertEqual(result["result"]["status"], "OUTCOME_UNKNOWN")
        self.assertEqual(result["invocation"]["liability"][0]["state"], "COMMITTED")
        receipt = self.native.reconcile(self.op, self.binding, self.actor)["receipt"]
        self.assertEqual(self.call()["result"]["receipt"], receipt)
        self.assertEqual(self.native.target.resource("instance-4")["restart_count"], 1)
