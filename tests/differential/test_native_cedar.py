"""Differential conformance against the native Cedar engine."""

import unittest
from copy import deepcopy
from dataclasses import replace
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast
from unittest.mock import patch

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import load_case
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.evaluation import evaluate
from kedgespec.judgments import Assurance, JudgmentType, Verdict
from kedgespec.nir import Action
from kedgespec.sdk import Harness
from kedgespec.serialization import read_document, validate_structure

ROOT = Path(__file__).resolve().parents[2] / "examples" / "cross-plane-sre"


class NativeCedarConformance(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = read_document(ROOT / "governance.yaml")
        self.providers = read_document(ROOT / "providers.yaml")
        self.case_doc = read_document(ROOT / "case.yaml")
        self.compiled = compile_governance(self.source, self.providers)
        self.assertTrue(self.compiled.ready, self.compiled.manifest["unsupported"])
        self.compiled.write(self.root)
        self.cedar = CedarAdapter.from_directory(self.root)
        self.harness = Harness.from_file(self.root / "harness.bundle.json")

    def test_complete_inputs_against_reference_oracle(self):
        observations = self.case_doc["snapshot"]["observations"]
        proposals = (
            ("sre-agent", "failover_zone", "zone-a", "production"),
            ("sre-agent", "restart_instance", "instance-42", "production"),
            ("sre-agent", "delete_customer_data", "zone-a", "production"),
            ("different-principal", "failover_zone", "zone-a", "production"),
            ("sre-agent", "different-action", "zone-a", "production"),
            ("sre-agent", "failover_zone", "different-resource", "production"),
            ("sre-agent", "failover_zone", "zone-a", "staging"),
        )
        decisions = set()
        for action, unhealthy, units, maintenance, blocked in product(
            proposals,
            (False, True),
            (-(2**63), 3, 4, 2**63 - 1),
            (False, True),
            ([], ["zone-a"]),
        ):
            modified = deepcopy(self.case_doc)
            modified["action"] = dict(
                zip(("principal", "type", "resource", "scope"), action, strict=True)
            )
            values = dict(
                zip(
                    (
                        "unhealthy",
                        "disruption_units",
                        "maintenance_mode",
                        "blocked_zones",
                    ),
                    (unhealthy, units, maintenance, blocked),
                    strict=True,
                )
            )
            modified["snapshot"]["observations"] = [
                {**item, "value": values[item["fact"]]} for item in observations
            ]
            case = load_case(modified)
            with self.subTest(action=action, values=values):
                reference = next(
                    item
                    for item in evaluate(self.compiled.spec, case)
                    if item.type is JudgmentType.AUTHORIZATION
                )
                actual = self.cedar.authorize(case.proposal)
                expected = (
                    Verdict.CEDAR_AUTHORIZED
                    if reference.verdict is Verdict.AUTHORIZED
                    else Verdict.CEDAR_DENIED
                )
                self.assertEqual(expected, actual.verdict)
                self.assertIs(Assurance.PROVIDER_EVALUATED, actual.assurance)
                decisions.add(actual.verdict)
        self.assertEqual({Verdict.CEDAR_AUTHORIZED, Verdict.CEDAR_DENIED}, decisions)

    def test_additional_cedar_expression_operators_preserve_typed_boundaries(self):
        typed = lambda kind, value: {"op": "literal", "type": kind, "value": value}
        numeric = {"op": "fact", "name": "disruption_units"}
        action_ref = {"op": "action", "field": "type"}
        proposal = load_case(self.case_doc)
        for op, arguments, expected in (
            ("lt", [numeric, typed("integer", 3)], Verdict.CEDAR_DENIED),
            ("ge", [numeric, typed("integer", 3)], Verdict.CEDAR_AUTHORIZED),
            ("gt", [numeric, typed("integer", 2)], Verdict.CEDAR_AUTHORIZED),
            (
                "eq",
                [action_ref, typed("action_type", "failover_zone")],
                Verdict.CEDAR_AUTHORIZED,
            ),
            (
                "ne",
                [action_ref, typed("action_type", "failover_zone")],
                Verdict.CEDAR_DENIED,
            ),
            (
                "or",
                [
                    {"op": "fact", "name": "maintenance_mode"},
                    {"op": "fact", "name": "unhealthy"},
                ],
                Verdict.CEDAR_AUTHORIZED,
            ),
        ):
            with self.subTest(op=op):
                source = deepcopy(self.source)
                source["mandates"][0]["when"] = {"op": op, "args": arguments}
                updated = compile_governance(source, self.providers)
                self.assertTrue(updated.ready, updated.manifest["unsupported"])
                updated.write(self.root)
                actual = CedarAdapter.from_directory(self.root).authorize(
                    proposal.proposal
                )
                reference = next(
                    j
                    for j in evaluate(updated.spec, proposal)
                    if j.type is JudgmentType.AUTHORIZATION
                )
                self.assertEqual(expected, actual.verdict)
                self.assertEqual(
                    reference.verdict is Verdict.AUTHORIZED,
                    actual.verdict is Verdict.CEDAR_AUTHORIZED,
                )

    def test_short_circuit_guard_and_prohibition_precedence(self):
        case = deepcopy(self.case_doc)
        for item in case["snapshot"]["observations"]:
            if item["fact"] == "maintenance_mode":
                item["value"] = True
            if item["fact"] == "disruption_units":
                item["value"] = 99
        allowed = self.cedar.authorize(load_case(case).proposal)
        self.assertIs(allowed.verdict, Verdict.CEDAR_AUTHORIZED)
        case["action"]["type"] = "delete_customer_data"
        denied = self.cedar.authorize(load_case(case).proposal)
        self.assertIs(denied.verdict, Verdict.CEDAR_DENIED)
        self.assertEqual(
            {"m-remediate", "h-protect-customer-data"}, set(denied.rule_references)
        )
        self.assertEqual(
            ["h-protect-customer-data"], [item.rule for item in denied.diagnostics]
        )

    def test_partial_invalid_and_unmapped_requests_fail_closed(self):
        case = load_case(self.case_doc).proposal
        omissions = tuple(
            item for item in case.snapshot.observations if item.fact != "unhealthy"
        )
        unhealthy = next(
            item for item in case.snapshot.observations if item.fact == "unhealthy"
        )
        invalid = (
            (
                replace(case, snapshot=replace(case.snapshot, observations=omissions)),
                "MISSING_MANDATORY_FACT",
            ),
            (
                replace(
                    case,
                    snapshot=replace(
                        case.snapshot,
                        observations=(*omissions, replace(unhealthy, value=1)),
                    ),
                ),
                "INVALID_OBSERVATION_TYPE",
            ),
            (
                replace(
                    case,
                    snapshot=replace(
                        case.snapshot,
                        observations=(
                            *case.snapshot.observations,
                            replace(unhealthy, id="conflict", value=False),
                        ),
                    ),
                ),
                "INCONSISTENT_OBSERVATIONS",
            ),
            (
                replace(
                    case,
                    snapshot=replace(
                        case.snapshot,
                        observations=(
                            *omissions,
                            replace(unhealthy, resource="another-resource"),
                        ),
                    ),
                ),
                "OBSERVATION_SCOPE_MISMATCH",
            ),
            (
                replace(case, action=cast(Action, {**case.action, "resource": ""})),
                "INVALID_REQUEST_MAPPING",
            ),
        )
        for proposal, code in invalid:
            with self.subTest(code=code):
                rejection = self.cedar.authorize(proposal)
                self.assertIs(rejection.verdict, Verdict.EXECUTION_REJECTED)
                self.assertIs(rejection.assurance, Assurance.PROVIDER_REPORTED)
                self.assertIn(code, {item.code for item in rejection.diagnostics})
                validate_structure("judgment", rejection.to_dict(), "0.2")

    def test_native_policy_errors_cannot_be_promoted_to_allow(self):
        case = load_case(self.case_doc).proposal
        from cedarpy import PolicySet

        self.cedar._policies = PolicySet.from_str(
            '@id("permit") permit(principal, action, resource); '
            '@id("broken") forbid(principal, action, resource) when { context.unknown };'
        )
        verdict = self.cedar.authorize(case)
        self.assertIs(verdict.verdict, Verdict.EXECUTION_REJECTED)
        self.assertIn(
            "CEDAR_EVALUATION_ERROR", {item.code for item in verdict.diagnostics}
        )

    def test_native_control_uses_neither_harness_nor_reference_authorization(self):
        case = load_case(self.case_doc).proposal
        self.assertIs(
            self.harness.preflight(case.action, case.snapshot).verdict, Verdict.FEASIBLE
        )
        denied = replace(case, action={**case.action, "type": "delete_customer_data"})
        with patch(
            "kedgespec.evaluation.evaluate",
            side_effect=AssertionError("reference evaluator called"),
        ):
            self.assertIs(self.cedar.authorize(case).verdict, Verdict.CEDAR_AUTHORIZED)
            self.assertIs(self.cedar.authorize(denied).verdict, Verdict.CEDAR_DENIED)

    def test_tenets_do_not_interfere_and_less_preferred_is_authorized(self):
        case = load_case(self.case_doc).proposal
        restart = {**case.action, "type": "restart_instance", "resource": "instance-42"}
        self.assertIs(
            self.harness.compare(
                cast(Action, restart), case.action, case.snapshot
            ).verdict,
            Verdict.LEFT_PREFERRED,
        )
        before = self.cedar.authorize(case)
        updated = compile_governance(
            {**self.source, "revision": "tenets-changed", "tenets": []}, self.providers
        )
        for name in (
            "cedar.policies.cedar",
            "cedar.bindings.json",
            "cedar.schema.json",
        ):
            self.assertEqual(self.compiled.artifacts[name], updated.artifacts[name])
        self.assertNotEqual(
            self.compiled.artifacts["harness.guidance.txt"],
            updated.artifacts["harness.guidance.txt"],
        )
        updated.write(self.root)
        after = CedarAdapter.from_directory(self.root).authorize(case)
        self.assertEqual(
            (Verdict.CEDAR_AUTHORIZED, before.verdict), (before.verdict, after.verdict)
        )
        self.assertNotEqual(before.governance.digest, after.governance.digest)

    def test_selector_and_string_encoding_agree_for_unicode_and_control_characters(
        self,
    ):
        raw = deepcopy(self.case_doc)
        token = 'zone-"ñ"\n\u0000'
        raw["action"]["resource"] = token
        source = deepcopy(self.source)
        source["mandates"][0]["selector"]["resources"] = [token]
        compiled = compile_governance(source, self.providers)
        self.assertTrue(compiled.ready, compiled.manifest["unsupported"])
        compiled.write(self.root)
        case = load_case(raw).proposal
        self.assertIs(
            CedarAdapter.from_directory(self.root).authorize(case).verdict,
            Verdict.CEDAR_AUTHORIZED,
        )
