import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.adapters.kedgeflow import (
    CONTROL,
    admit_frame,
    canonical,
    issue_frame,
    proposal_digest,
    stage_restart,
    validate_payload,
    wire_digest,
)
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.contracts import EC_ARTIFACT
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.workspace import initialize
from kedgespec.serialization import ValidationError, read_document

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "kedgeflow"


class KedgeFlowCompatibility(unittest.TestCase):
    def read(self, name):
        return json.loads((FIXTURES / f"{name}.json").read_text())

    def test_pinned_public_wire_schemas_and_record_digest_vectors(self):
        expected = self.read("fixture-digests")
        for kind in (
            "proposal",
            "ctd",
            "evidence",
            "manifest",
            "certificate",
            "grant",
            "receipt",
        ):
            with self.subTest(kind=kind):
                envelope = self.read(kind)
                validate_payload(kind, envelope["payload"])
                actual = (
                    proposal_digest(envelope["payload"])
                    if kind == "proposal"
                    else wire_digest(kind, envelope)
                )
                self.assertEqual(expected[kind], actual)

    def test_external_rules_reproduce_utf16_order_and_reject_inexact_numbers(self):
        raw = {
            "\ue000": "private",
            "𐀀": "astral",
            "é": ["é", -9007199254740991, True, None],
            "A": 9007199254740991,
        }
        expected = '{"A":9007199254740991,"é":["é",-9007199254740991,true,null],"𐀀":"astral","\ue000":"private"}'
        self.assertEqual(expected.encode(), canonical(raw))
        self.assertEqual(
            "08e23f58f77a479e16651899d2f67cd377ee155c474766b266043bc8ff06e32c",
            wire_digest("compat", raw),
        )
        for value in (1.0, 2**53, -(2**53), "\ud800"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                canonical({"value": value})

    def test_unsigned_restart_maps_registration_and_baseline_and_remains_unqualified(
        self,
    ):
        with TemporaryDirectory() as tmp:
            ws = initialize(Path(tmp), execution=True)
            source = read_document(
                ROOT / "examples" / "governed-execution" / "governance.yaml"
            )
            config = ws.execution()
            local = compile_governance(
                source, ws.providers(), execution=config, unit="sre"
            )
            external = compile_governance(
                source,
                ws.providers(),
                execution={**config, "provider": "kedgeflow"},
                unit="sre",
            )
            self.assertTrue(local.effect_ready)
            self.assertFalse(external.ready)
            self.assertEqual(
                "UNQUALIFIED", external.manifest["execution"]["qualification"]
            )
            contract = json.loads(external.artifacts[EC_ARTIFACT])
        fixture = self.read("proposal")["payload"]
        evidence = self.read("evidence")["payload"]
        raw = restart(
            contract,
            id="restart-witness-1",
            principal="sre",
            workload=fixture["workload_id"],
            resource=fixture["resources"][0]["id"],
            incarnation=fixture["resources"][0]["incarnation"],
            state_version=241,
            scope="production",
        )
        registration = {
            "tenant": fixture["tenant"],
            "principal": "sre",
            "subject": fixture["subject"],
            "workload": fixture["workload_id"],
            "resource": fixture["resources"][0],
            "local_audience": contract["audience"],
            "gateway_audience": "https://gateway.example.org",
            "scope": "production",
            "action": {**fixture["action"], "id": "restart_instance", "version": "1.0"},
            "policy": self.read("certificate")["payload"]["policy"],
            "ownership_epoch": 5,
            "evidence": {
                "profile": "trusted_monitoring",
                "provider_id": evidence["provider_id"],
                "provider_version": evidence["provider_version"],
                "question": evidence["question_ref"],
                "result_schema": evidence["result_schema"],
                "obligation_id": "current-health",
            },
        }
        staged = stage_restart(
            raw,
            contract,
            registration,
            delegation=fixture["delegation"],
            baseline=fixture["baseline_state"][0],
            created_at_ms=fixture["created_at"],
        )
        self.assertEqual("UNQUALIFIED", staged["status"])
        self.assertEqual(30000, staged["registration"]["evidence"]["max_age_ms"])
        self.assertEqual("restart_instance", staged["proposal"]["action"]["id"])
        self.assertEqual(raw.document["parameters"], staged["proposal"]["parameters"])
        self.assertNotEqual(raw.digest, staged["proposal_digest"])
        self.assertNotEqual(
            raw.document["parameters_digest"], staged["parameters_digest"]
        )
        with self.assertRaises(ValidationError):
            stage_restart(
                raw,
                contract,
                registration,
                delegation=fixture["delegation"],
                baseline={**fixture["baseline_state"][0], "version": "242"},
                created_at_ms=fixture["created_at"],
            )

    def test_real_wire_framing_preserves_signed_inputs_and_rejects_extra_manifest_requirement(
        self,
    ):
        inputs = {
            name: (FIXTURES / f"{name}.json").read_text()
            for name in ("proposal", "certificate", "ctd", "manifest", "evidence")
        }
        proposal = self.read("proposal")["payload"]
        certificate = self.read("certificate")["payload"]
        evidence = self.read("evidence")["payload"]
        ctd = self.read("ctd")["payload"]
        staged = {
            "proposal": proposal,
            "proposal_digest": proposal_digest(proposal),
            "registration": {
                "policy": certificate["policy"],
                "ownership_epoch": certificate["ownership_epoch"],
                "gateway_audience": ctd["gateway_audience"],
                "evidence": {
                    "provider_id": evidence["provider_id"],
                    "provider_version": evidence["provider_version"],
                    "question": evidence["question_ref"],
                    "result_schema": evidence["result_schema"],
                    "obligation_id": "capacity",
                },
            },
        }
        issue = issue_frame(
            staged,
            request_id="request",
            proposal=inputs["proposal"],
            certificate=inputs["certificate"],
        )
        self.assertEqual(
            {
                "profile": CONTROL,
                "operation": "issue",
                "request_id": "request",
                "proposal": inputs["proposal"],
                "certificate": inputs["certificate"],
            },
            issue,
        )
        admit_args = {
            "request_id": "request",
            "proposal": inputs["proposal"],
            "descriptor": inputs["ctd"],
            "witnesses": (inputs["evidence"],),
        }
        with self.assertRaises(ValidationError):
            admit_frame(staged, **admit_args, manifest=inputs["manifest"])
        # This shape-only vector deliberately retains an invalid signature after modification.
        # Upstream authentication would reject it. The framing layer never issues authority.
        vector = self.read("manifest")
        vector["payload"]["witnesses"] = vector["payload"]["witnesses"][:1]
        frame = admit_frame(staged, **admit_args, manifest=json.dumps(vector))
        self.assertEqual("admit", frame["operation"])
        self.assertEqual([inputs["evidence"]], frame["witnesses"])
