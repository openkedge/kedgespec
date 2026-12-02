import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from kedgespec import decisions, interchange
from kedgespec.serialization import ValidationError, read_document


class DecisionExchange(unittest.TestCase):
    def setUp(self):
        self.document = read_document(
            Path("examples/multi-agent-governance/governance.json")
        )
        self.descriptor = {"name": "restart_instance", "version": "1"}
        self.service = decisions.SnapshotService(
            self.document, unit="fleet", descriptors=[self.descriptor]
        )
        self.snapshot = {
            "id": "test",
            "at": "2026-01-01T00:00:00Z",
            "observations": [
                {"id": "observation", "fact": "instance_unhealthy", "value": True},
            ],
        }
        self.operation = decisions.bound_operation(
            id="op",
            descriptor=self.descriptor,
            principal="incident",
            workload="fixture",
            resource="instance-4",
            incarnation="test",
            scope="fleet",
            parameters={},
        )
        self.context = {
            **self.service.context,
            "evidence_context": decisions.evidence_context(self.snapshot),
        }

    def request(self, method, **fields):
        return {"protocol": decisions.PROTOCOL, "id": "1", "method": method, **fields}

    def judgment(self, method):
        request = self.request(
            method,
            context=self.context,
            operation=self.operation,
            snapshot=self.snapshot,
        )
        response = self.service.handle(request)
        decisions.validate_response(request, response)
        self.assertEqual(response["status"], "OK")
        return request, response

    def test_negotiation_compatibility_and_modality(self):
        self.assertEqual(
            self.service.handle(self.request("discover", offers=["other"]))["status"],
            "UNSUPPORTED",
        )
        good = self.request("discover", offers=[decisions.PROTOCOL])
        response = self.service.handle(good)
        decisions.validate_response(good, response)
        self.assertIn("authorize", response["capabilities"]["known_unsupported"])
        changed = {**self.document, "revision": "revision-2", "tenets": []}
        identity = decisions.governance_identity("fleet", changed)
        request = self.request("compatibility", context=self.context, other=identity)
        self.assertEqual(
            self.service.handle(request)["compatibility"], "SAME_MANDATORY_IDENTITY"
        )
        identity["mandatory"]["domain"] = "unrelated-provider"
        self.assertEqual(self.service.handle(request)["compatibility"], "UNKNOWN")
        _, response = self.judgment("feasibility")
        self.assertEqual(response["judgment"]["verdict"], "FEASIBLE_AT_SNAPSHOT")
        _, response = self.judgment("requirements")
        self.assertEqual(response["judgment"]["verdict"], "REQUIREMENTS_OUTSTANDING")
        request = self.request(
            "authorize",
            context=self.context,
            operation=self.operation,
            snapshot=self.snapshot,
        )
        self.assertEqual(self.service.handle(request)["status"], "UNSUPPORTED")
        alternative = decisions.bound_operation(
            **{
                **{k: v for k, v in self.operation.items() if k != "binding"},
                "id": "alternative",
                "resource": "instance-8",
            }
        )
        context = {
            **self.context,
            "evidence_context": decisions.evidence_context(
                self.snapshot, self.snapshot
            ),
        }
        preference = self.request(
            "preference",
            context=context,
            operation=self.operation,
            snapshot=self.snapshot,
            alternative=alternative,
            alternative_snapshot=self.snapshot,
        )
        result = self.service.handle(preference)
        decisions.validate_response(preference, result)
        self.assertEqual(result["judgment"]["type"], "preference")

    def test_content_and_correlation(self):
        request, response = self.judgment("feasibility")
        with self.assertRaises(ValidationError):
            decisions.validate_response(request, {**response, "id": "another-client"})
        with self.assertRaises(ValidationError):
            decisions.validate_response(
                request,
                {
                    **response,
                    "judgment": {
                        **response["judgment"],
                        "verdict": "AUTHORIZED_AT_DECISION_TIME",
                    },
                },
            )
        self.assertEqual(
            self.service.handle(
                {**request, "operation": {**self.operation, "scope": "other"}}
            )["status"],
            "INVALID_REQUEST",
        )
        self.assertEqual(
            self.service.handle(
                {**request, "snapshot": {**self.snapshot, "id": "different"}}
            )["status"],
            "INVALID_REQUEST",
        )

    def test_explain_and_revalidate_affect_only_bound_operation(self):
        _, response = self.judgment("feasibility")
        identifier = response["judgment"]["id"]
        explain = self.request(
            "explain",
            context=self.context,
            operation=self.operation,
            judgment_id=identifier,
        )
        self.assertEqual(self.service.handle(explain)["judgment"], response["judgment"])
        changed = {
            **self.context,
            "evidence_context": decisions.evidence_context(
                {**self.snapshot, "id": "updated"}
            ),
        }
        revalidate = self.request(
            "revalidate",
            context=changed,
            operation=self.operation,
            judgment_id=identifier,
            snapshot={**self.snapshot, "id": "updated"},
        )
        result = self.service.handle(revalidate)
        decisions.validate_response(revalidate, result)
        self.assertEqual(result["judgment"]["verdict"], "REVALIDATION_REQUIRED")

    def test_syntax_is_unverified_and_policy_is_scoped(self):
        _, response = self.judgment("feasibility")
        judgment = deepcopy(response["judgment"])
        binding = judgment["binding"]
        binding["context"]["authority_epoch"] = "fixture-epoch"
        judgment.update(
            type="effect_admission",
            verdict="ADMITTED",
            assurance="PROVIDER_RECORD",
            issuer="fixture",
        )
        judgment["id"] = decisions.judgment_digest(judgment)
        record = {
            "protocol": interchange.PROTOCOL,
            "kind": "normative_judgment",
            "schema_version": "0.1",
            "producer": "fixture",
            "record": judgment,
        }
        self.assertEqual(interchange.inspect(record)["authority"], "UNVERIFIED")
        used = set()

        def consume(row):
            if row["id"] in used:
                return False
            used.add(row["id"])
            return True

        permit = lambda row: True
        policy = decisions.TrustPolicy(permit, permit, permit, permit, permit, consume)
        for field in (
            "authenticate",
            "authorize_scope_and_type",
            "verify_evidence",
            "fresh",
            "disclosure_allowed",
        ):
            self.assertFalse(
                replace(policy, **{field: lambda row: False}).verify(
                    judgment, expected_binding=binding, expected_type="effect_admission"
                )
            )
        self.assertFalse(
            policy.verify(
                judgment,
                expected_binding=binding,
                expected_type="independent_authorization",
            )
        )
        self.assertFalse(
            policy.verify(
                judgment,
                expected_binding={
                    **binding,
                    "descriptor": {"name": "other", "version": "1"},
                },
                expected_type="effect_admission",
            )
        )
        self.assertTrue(
            policy.verify(
                judgment, expected_binding=binding, expected_type="effect_admission"
            )
        )
        self.assertFalse(
            policy.verify(
                judgment, expected_binding=binding, expected_type="effect_admission"
            )
        )
