import itertools
import runpy
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.execution.profiles import identity as portable_identity
from kedgespec.reasoning.ingest import index_verified_lineage, project
from kedgespec.reasoning.ledger import (
    Context,
    Ledger,
    Present,
    View,
    Writer,
    emit,
    make_record,
    modality_error,
    support,
    what_if,
)
from kedgespec.serialization import ValidationError, digest, read_document

AT = datetime(2026, 11, 30, 15, tzinfo=UTC)
GOV = {"unit": "fleet", "revision": "r1", "digest": digest("revision")}
SUBJECT = {
    "scope": "fleet",
    "operation": "operation-1",
    "operation_id": "proposal-1",
    "principal": "agent",
    "resource": "resource-1",
    "action": "restart_instance",
    "parameters": "params-1",
    "authority": "authority-1",
    "workload": "spiffe://fleet.test/agent",
}
READER = View("tenant", "lifecycle-operator", frozenset({"fleet"}), privileged=True)
WRITER = Writer("tenant", "reference", "reference")
PROVIDER = Writer("tenant", "local_sqlite", "provider")
AGENT = Writer("tenant", "agent", "agent")
STATIC = Path(__file__).resolve().parents[2] / "examples"


class ReasoningLedgerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.ledger = Ledger(self.directory / "reasoning.sqlite")

    def make(
        self,
        claim="authorization",
        verdict="AUTHORIZED_AT_SNAPSHOT",
        writer=WRITER,
        **changes,
    ):
        fields = {
            "claim": claim,
            "verdict": verdict,
            "owner": "agent",
            "tenant": writer.tenant,
            "subject": SUBJECT,
            "issuer": writer.issuer,
            "governance": GOV,
            "at": AT.isoformat(),
            "plane": "reference",
            "assurance": "FORMAL_REFERENCE",
            "summary": "reference judgment",
            "coverage": "COMPLETE",
            "support_sets": ((support("mandate", "m1", "on"),),),
        }
        return make_record(**{**fields, **changes})

    @staticmethod
    def context(pins=None, *, at=AT, subject=SUBJECT, gov=GOV["digest"]):
        return Context(
            at, subject, gov, frozenset({"reference", "local_sqlite"}), pins or {}
        )

    def test_integrity_idempotence_and_issuer_authority(self):
        value = self.make(reason="example")
        self.assertTrue(self.ledger.append(value, WRITER))
        self.assertFalse(Ledger(self.ledger.path).append(value, WRITER))
        with self.assertRaises(ValidationError):
            self.ledger.append({**value, "verdict": "PROHIBITED"}, WRITER)
        with self.assertRaises(ValidationError):
            self.ledger.append(value, Writer("tenant", "reference", "agent"))

    def test_asynchronous_support_arrival_and_cycle_rejection(self):
        observed = self.make(
            "observation",
            "OBSERVED",
            support_sets=((support("evidence", "w1", "v1"),),),
        )
        derived = self.make(
            support_sets=((support("judgment", observed["id"], observed["id"]),),)
        )
        self.ledger.append(derived, WRITER)
        context = self.context({("evidence", "w1"): Present("v1")})
        self.assertEqual(
            self.ledger.why(derived["id"], READER)["status"], "PARTIALLY_RESOLVED"
        )
        self.assertEqual(
            self.ledger.revalidate(derived["id"], context, READER)["status"],
            "UNDETERMINED",
        )
        self.ledger.append(observed, WRITER)
        self.assertEqual(
            self.ledger.revalidate(derived["id"], context, READER)["status"],
            "SUPPORTED",
        )
        self.assertEqual(
            [r["id"] for r in self.ledger.dependents(observed["id"], READER)],
            [derived["id"]],
        )
        with self.assertRaisesRegex(ValidationError, "circular"):
            self.ledger.link(observed["id"], derived["id"], "DERIVED_FROM", READER)

    def test_alternative_support_oracle_and_typed_invalidation(self):
        deciding = self.make(
            support_sets=(
                (support("mandate", "m1", "on"), support("evidence", "health", "v1")),
                (
                    support("mandate", "m2", "on"),
                    support("reservation", "hold", "held"),
                ),
            )
        )
        self.ledger.append(deciding, WRITER)
        for m1, health, m2, hold in itertools.product((False, True), repeat=4):
            pins = {
                ("mandate", "m1"): Present("on" if m1 else "off"),
                ("evidence", "health"): Present("v1" if health else "v2"),
                ("mandate", "m2"): Present("on" if m2 else "off"),
                ("reservation", "hold"): Present("held" if hold else "released"),
                ("tenet", "unrelated"): Present("changed"),
            }
            observed = self.ledger.revalidate(
                deciding["id"], self.context(pins), READER
            )
            self.assertEqual(
                observed["status"] == "SUPPORTED", (m1 and health) or (m2 and hold)
            )
        unsupported = self.ledger.revalidate(
            deciding["id"],
            self.context(
                {
                    ("mandate", "m1"): Present("on"),
                    ("evidence", "health"): Present("v1", "CONTRADICTED"),
                    ("mandate", "m2"): Present("on"),
                    ("reservation", "hold"): Present("released"),
                }
            ),
            READER,
        )
        self.assertEqual(unsupported["status"], "CONTRADICTED")
        self.assertEqual(
            unsupported["support_sets"][1]["issues"][0]["consequence"],
            "REACQUIRE_RESERVATION",
        )

    def test_preference_cycle_and_modality_mismatch(self):
        a = self.make("preference", "LEFT_PREFERRED", reason="LOWER_PREFERENCE")
        b = self.make("preference", "RIGHT_PREFERRED")
        for record in (a, b):
            self.ledger.append(record, WRITER)
        self.ledger.link(a["id"], b["id"], "PREFERRED_OVER", READER)
        self.ledger.link(b["id"], a["id"], "PREFERRED_OVER", READER)
        self.assertEqual(
            self.ledger.compare(a["id"], b["id"], READER)["status"],
            "PREFERENCE_CONFLICT",
        )
        self.assertEqual(
            self.ledger.why_not("proposal-1", READER)["grounds"][0]["reason"],
            "LESS_PREFERRED",
        )
        illegitimate = self.make(
            support_sets=((support("judgment", a["id"], a["id"]),),)
        )
        self.assertEqual(modality_error(a, illegitimate), "PREFERENCE_AS_AUTHORITY")
        with self.assertRaisesRegex(ValidationError, "PREFERENCE_AS_AUTHORITY"):
            self.ledger.append(illegitimate, WRITER)
        self.assertEqual(self.ledger.trace("operation-1", READER), [a, b])

    def test_authority_and_evidence_expiry_preserve_historical_effects(self):
        old = self.make(
            "effect_outcome",
            "COMMITTED",
            writer=PROVIDER,
            assurance="QUALIFIED_EFFECT_RECEIPT",
            source={"domain": "local", "id": "receipt"},
        )
        pending = self.make(
            support_sets=(
                (
                    support("authority_epoch", "agent", "1"),
                    support(
                        "evidence",
                        "health",
                        "v1",
                        (AT + timedelta(seconds=5)).isoformat(),
                    ),
                ),
            )
        )
        self.ledger.append(old, PROVIDER)
        self.ledger.append(pending, WRITER)
        context = self.context(
            {
                ("authority_epoch", "agent"): Present("2", "SUPERSEDED"),
                ("evidence", "health"): Present("v1"),
            },
            at=AT + timedelta(seconds=5),
        )
        self.assertEqual(
            self.ledger.revalidate(old["id"], context, READER)["status"], "HISTORICAL"
        )
        self.assertEqual(
            self.ledger.revalidate(pending["id"], context, READER)["status"],
            "SUPERSEDED",
        )
        assessed = self.ledger.record_revalidation(
            pending["id"], context, WRITER, READER
        )
        self.assertEqual(
            self.ledger.why(assessed["id"], READER)["relationships"][0]["kind"],
            "RECONCILES",
        )
        self.assertEqual(self.ledger.why(pending["id"], READER)["judgment"], pending)

    def test_scoped_reuse_and_redaction(self):
        denied = self.make(
            verdict="NOT_AUTHORIZED",
            reason="EXPLICIT_PROHIBITION",
            rules=("private-rule",),
            evidence=("private-observation",),
        )
        self.ledger.append(denied, WRITER)
        restricted = View("tenant", "other", frozenset({"fleet"}))
        self.assertEqual(
            self.ledger.why(denied["id"], restricted)["judgment"]["verdict"],
            "NOT_AUTHORIZED",
        )
        self.assertNotIn("private-rule", str(self.ledger.why(denied["id"], restricted)))
        wrong = View("another-tenant", "owner", frozenset({"fleet"}), privileged=True)
        self.assertEqual(self.ledger.why(denied["id"], wrong), {"status": "UNKNOWN"})
        self.assertFalse(self.ledger.trace("operation-1", wrong))
        self.assertEqual(
            self.ledger.reuse(
                denied["id"], "authorization", self.context(), restricted
            )["status"],
            "NOT_DISCLOSABLE",
        )
        self.assertEqual(
            self.ledger.reuse(
                denied["id"],
                "authorization",
                self.context(
                    {("mandate", "m1"): Present("on")},
                    subject={**SUBJECT, "principal": "another"},
                ),
                READER,
            )["status"],
            "INCOMPATIBLE_CONTEXT",
        )
        self.assertEqual(
            self.ledger.reuse(
                denied["id"],
                "authorization",
                self.context({("mandate", "m1"): Present("on")}),
                READER,
            )["status"],
            "REUSABLE",
        )
        self.assertEqual(
            self.ledger.why_not("other", READER)["status"], "NOT_CONSIDERED"
        )

    def test_native_provenance_and_unknown_outcome_trace(self):
        fleet = runpy.run_path(str(STATIC / "multi-agent-governance/demo.py"))["Fleet"](
            self.directory / "fleet"
        )
        op, binding, credential = candidate = fleet.operation("incident", 1)
        fleet.runtime.reserve(*candidate)
        fleet.runtime.lose_reply = True
        assert fleet.execute(candidate)["status"] == "OUTCOME_UNKNOWN"
        final = fleet.runtime.reconcile(op, binding, credential)
        spec = fleet.runtime.current_contract()["governance"]
        scope = {
            **SUBJECT,
            "operation": op.digest,
            "operation_id": op.id,
            "resource": "instance-1",
            "principal": "incident",
        }
        proof = {
            "unit": spec["unit"],
            "digest": spec["source_digest"],
            "revision": spec["revision"],
        }
        final_rows = {}
        for raw in fleet.runtime.records():
            writer = Writer(
                "tenant",
                raw["issuer"],
                "provider" if raw["assurance"] != "AGENT_REPORTED" else "agent",
            )
            normalized = project(
                raw, writer, subject=scope, governance=proof, owner="incident"
            )
            self.ledger.append(normalized, writer)
            self.assertEqual(normalized["source"]["id"], raw["id"])
            final_rows[raw["event"]] = normalized
        self.ledger.link(
            final_rows["EFFECT_RECONCILED"]["id"],
            final_rows["EFFECT_OUTCOME_UNKNOWN"]["id"],
            "RECONCILES",
            READER,
        )
        self.assertIsNotNone(final["receipt"])
        self.assertTrue(
            any(i["verdict"] == "UNKNOWN" for i in self.ledger.trace(op.id, READER))
        )
        native = next(
            r for r in fleet.runtime.records() if r["event"] == "EFFECT_COMMITTED"
        )
        with self.assertRaisesRegex(ValidationError, "source issuer"):
            project(
                native,
                Writer("tenant", "other", "provider"),
                subject=scope,
                governance=proof,
                owner="incident",
            )

    def test_external_history_keeps_provider_ids_and_bound_relationships(self):
        verifier = Writer("tenant", "kedgeflow-native-verifier", "verifier")
        body = {
            "operation": SUBJECT["operation"],
            "governance": {key: GOV[key] for key in ("revision", "digest")},
            "contract": "nec",
            "source_rules": ["m1"],
            "retained_bundle": "bundle-pin",
            "judgments": [
                {
                    "id": "one",
                    "kind": "external_grant",
                    "native_id": "1" * 64,
                    "issuer": "grant-role",
                    "dependencies": [],
                },
                {
                    "id": "two",
                    "kind": "external_outcome_receipt",
                    "native_id": "2" * 64,
                    "issuer": "outcome-role",
                    "dependencies": ["one"],
                },
            ],
        }
        graph = {**body, "id": portable_identity("external-judgment-graph", body)}
        refs = index_verified_lineage(
            self.ledger,
            graph,
            verifier,
            subject=SUBJECT,
            unit="fleet",
            at=AT.isoformat(),
            owner="agent",
        )
        found = self.ledger.why(refs[1], READER)
        self.assertEqual(found["judgment"]["source"]["id"], "2" * 64)
        self.assertEqual(
            found["relationships"][0]["judgment"]["source"]["id"], "1" * 64
        )
        self.assertEqual(found["judgment"]["assurance"], "VERIFIED_DERIVATION")

    def test_counterfactual_and_telemetry_are_isolated(self):
        document = read_document(STATIC / "multi-agent-governance/governance.json")
        case = {
            "version": "0.2",
            "action": {
                "principal": "incident",
                "type": "restart_instance",
                "resource": "instance-1",
                "scope": "fleet",
            },
            "snapshot": {
                "id": "scenario",
                "at": AT.isoformat().replace("+00:00", "Z"),
                "observations": [
                    {"id": "health", "fact": "instance_unhealthy", "value": True}
                ],
            },
        }
        assumption = {"disruption": {"occupied": 4, "actor_occupied": 0}}
        readout = what_if(document, case, usage=assumption)
        self.assertEqual(readout["assurance"], "HYPOTHETICAL")
        self.assertEqual(
            readout["budget_assessments"][0]["status"], "CAPACITY_UNAVAILABLE"
        )
        document["budgets"][0]["limit"] = 10
        self.assertEqual(
            what_if(document, case, usage=assumption)["budget_assessments"][0][
                "status"
            ],
            "CAPACITY_POSSIBLE",
        )
        self.assertEqual(self.ledger.trace("operation-1", READER), [])

        class Broken:
            def start_as_current_span(self, name):
                raise RuntimeError(name)

        record = self.make()
        self.ledger.append(record, WRITER)
        self.assertFalse(emit(Broken(), record))
        self.assertEqual(self.ledger.why(record["id"], READER)["judgment"], record)
