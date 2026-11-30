import unittest
from copy import deepcopy
from itertools import product
from pathlib import Path

from kedgespec.case import load_case
from kedgespec.evaluation import evaluate
from kedgespec.judgments import Assurance, Verdict
from kedgespec.judgments import JudgmentType as Kind
from kedgespec.nir import load_governance
from kedgespec.providers import (
    Capability,
    MockProvider,
    UnsupportedCapability,
    check_coverage,
    load_manifest,
    mandatory_capabilities,
)
from kedgespec.serialization import (
    canonical_json,
    digest,
    read_document,
    validate_structure,
)

ROOT = Path(__file__).resolve().parents[2] / "examples" / "autonomous-sre"


class ReferenceConformance(unittest.TestCase):
    def setUp(self):
        self.raw = read_document(ROOT / "governance.yaml")
        self.spec = load_governance(self.raw)
        self.restart = read_document(ROOT / "restart.yaml")

    def run_case(self, document=None, spec=None):
        return evaluate(
            spec or self.spec, load_case(self.restart if document is None else document)
        )

    def pair(self):
        return {
            **deepcopy(self.restart),
            "alternative": {
                "action": {
                    "principal": "sre-agent",
                    "type": "failover_zone",
                    "resource": "zone-a",
                    "scope": "production",
                }
            },
        }

    def trace(self, *, at="16:02:00", completed=False, fulfillments=()):
        return {
            "trace": {
                "id": "history",
                "completed": completed,
                "at": f"2026-11-29T{at}Z",
                "events": [
                    {
                        "id": "restart",
                        "at": "2026-11-29T16:00:00Z",
                        "action": self.restart["action"],
                    }
                ],
                "fulfillments": list(fulfillments),
            }
        }

    def test_admissibility_non_interference(self):
        pair = self.pair()
        variants = [
            self.raw["tenets"],
            [],
            [
                {
                    "id": "prefer-anything",
                    "modality": "SHOULD",
                    "advisory": "Advisory content.",
                }
            ],
            [{**item, "modality": "SHOULD_NOT"} for item in self.raw["tenets"]],
        ]
        for unhealthy, count, incident in product(
            (True, False, None), (5, 6, None), (True, False)
        ):
            changes = {
                "instance_unhealthy": unhealthy,
                "projected_concurrent_disruptions": count,
                "incident_active": incident,
            }
            pair["snapshot"]["observations"] = [
                {**item, "value": changes.get(item["fact"], item["value"])}
                for item in self.restart["snapshot"]["observations"]
                if changes.get(item["fact"], True) is not None
            ]
            signature = lambda decisions: [
                (
                    j.type,
                    j.subject,
                    j.verdict,
                    j.rule_references,
                    j.evidence_references,
                    j.outstanding_requirements,
                )
                for j in decisions
                if j.type
                in (Kind.AUTHORIZATION, Kind.FEASIBILITY, Kind.EXECUTION_REQUIREMENTS)
            ]
            baseline = signature(self.run_case(pair))
            for tenets in variants:
                with self.subTest(
                    unhealthy=unhealthy, count=count, incident=incident, tenets=tenets
                ):
                    revision = load_governance({**self.raw, "tenets": tenets})
                    self.assertEqual(baseline, signature(self.run_case(pair, revision)))

    def test_discretion_preserved_for_less_preferred_action(self):
        judgments = self.run_case(self.pair())
        self.assertEqual(
            [Verdict.LEFT_PREFERRED],
            [j.verdict for j in judgments if j.type is Kind.PREFERENCE],
        )
        self.assertEqual(
            [Verdict.AUTHORIZED, Verdict.AUTHORIZED],
            [j.verdict for j in judgments if j.type is Kind.AUTHORIZATION],
        )

    def test_tenet_does_not_grant_undelegated_action(self):
        spec = load_governance({**self.raw, "mandates": self.raw["mandates"][1:]})
        judgments = self.run_case(self.pair(), spec)
        self.assertEqual(
            [Verdict.LEFT_PREFERRED],
            [j.verdict for j in judgments if j.type is Kind.PREFERENCE],
        )
        self.assertEqual(
            [Verdict.NOT_AUTHORIZED, Verdict.AUTHORIZED],
            [j.verdict for j in judgments if j.type is Kind.AUTHORIZATION],
        )

    def test_epistemic_soundness_against_small_completion_space(self):
        for health, budget in product((None, False, True), (None, 5, 6)):
            with self.subTest(health=health, budget=budget):
                values = {
                    "instance_unhealthy": health,
                    "projected_concurrent_disruptions": budget,
                }
                partial = deepcopy(self.restart)
                partial["snapshot"]["observations"] = [
                    {**item, "value": values.get(item["fact"], item["value"])}
                    for item in partial["snapshot"]["observations"]
                    if values.get(item["fact"], True) is not None
                ]
                outcomes = {
                    known_health and known_budget <= 5
                    for known_health, known_budget in product(
                        (True, False) if health is None else (health,),
                        (5, 6) if budget is None else (budget,),
                    )
                }
                expected = Verdict.UNDETERMINED
                if outcomes == {True}:
                    expected = Verdict.FEASIBLE
                elif outcomes == {False}:
                    expected = Verdict.INFEASIBLE
                self.assertEqual(expected, self.run_case(partial)[-1].verdict)

    def test_prohibition_overrides_grant(self):
        case = deepcopy(self.restart)
        case["action"]["type"] = "delete_customer_data"
        permission = deepcopy(self.raw["mandates"][0])
        permission["selector"]["actions"] = ["delete_customer_data"]
        self.assertEqual(
            Verdict.FEASIBLE,
            self.run_case(
                case,
                load_governance(
                    {**self.raw, "mandates": [permission], "hard_policies": []}
                ),
            )[-1].verdict,
        )
        decision = self.run_case(
            case, load_governance({**self.raw, "mandates": [permission]})
        )[-1]
        self.assertEqual(Verdict.INFEASIBLE, decision.verdict)
        self.assertEqual(
            ("protect-customer-data", "restart-unhealthy"), decision.rule_references
        )

    def test_obligation_preservation_and_trace_attribution(self):
        without_tenets = load_governance({**self.raw, "tenets": []})
        timely = {
            "id": "verification",
            "trigger": "restart",
            "at": "2026-11-29T16:05:00Z",
            "outcome": "instance_health_verified",
            "subject": "sre-agent",
        }
        scenarios = [
            (self.trace(), Verdict.PENDING),
            (self.trace(at="16:05:00"), Verdict.PENDING),
            (self.trace(at="16:05:01"), Verdict.VIOLATED),
            (self.trace(completed=True), Verdict.VIOLATED),
            (
                self.trace(at="16:05:00", completed=True, fulfillments=[timely]),
                Verdict.SATISFIED,
            ),
            (
                self.trace(
                    at="16:05:01",
                    fulfillments=[{**timely, "at": "2026-11-29T16:05:01Z"}],
                ),
                Verdict.VIOLATED,
            ),
            (
                self.trace(
                    at="16:05:00",
                    completed=True,
                    fulfillments=[{**timely, "subject": "another-agent"}],
                ),
                Verdict.VIOLATED,
            ),
        ]
        self.assertFalse(any(j.type is Kind.OBLIGATION for j in self.run_case()))
        for case, expected in scenarios:
            with self.subTest(verdict=expected, trace=case):
                before = self.run_case(case)[-1]
                after = self.run_case(case, without_tenets)[-1]
                self.assertEqual(expected, before.verdict)
                self.assertEqual(before.verdict, after.verdict)
                self.assertEqual(before.rule_references, after.rule_references)
                self.assertEqual(before.evidence_references, after.evidence_references)
                self.assertEqual(before.temporal_scope, after.temporal_scope)
                self.assertEqual(before.diagnostics, after.diagnostics)
                self.assertIn(
                    "restart", {item.id for item in before.evidence_references}
                )
                if expected is Verdict.VIOLATED:
                    self.assertEqual(
                        "VIOLATION_DISPOSITION", before.diagnostics[0].code
                    )

    def test_pending_duty_does_not_change_proposal_authority(self):
        mixed = self.restart | self.trace()
        results = self.run_case(mixed)
        self.assertIn(Verdict.PENDING, [item.verdict for item in results])
        self.assertIn(Verdict.AUTHORIZED, [item.verdict for item in results])

    def test_judgment_traceability_and_schema(self):
        results = self.run_case(self.pair() | self.trace())
        indexed = {item.id: item for item in results}
        self.assertEqual(set(Kind), {item.type for item in results})
        for judgment in results:
            document = judgment.to_dict()
            validate_structure("judgment", document)
            self.assertEqual(self.spec.digest, judgment.governance.digest)
            self.assertIs(judgment.assurance, Assurance.FORMAL_REFERENCE)
            self.assertTrue(set(judgment.dependencies).issubset(indexed))
            self.assertEqual(
                judgment.id,
                digest({key: value for key, value in document.items() if key != "id"}),
            )
            self.assertTrue(judgment.rule_references or judgment.evidence_references)
        feasibility = next(item for item in results if item.type is Kind.FEASIBILITY)
        self.assertEqual(
            {"budget-42", "health-42"},
            {item.id for item in feasibility.evidence_references},
        )
        self.assertEqual(
            {"disruption-budget", "restart-unhealthy"}, set(feasibility.rule_references)
        )
        self.assertEqual(self.run_case(self.pair() | self.trace()), results)

    def test_deterministic_normalization(self):
        def reverse_keys(value):
            if isinstance(value, dict):
                return {key: reverse_keys(value[key]) for key in reversed(value)}
            if isinstance(value, list):
                return [reverse_keys(item) for item in value]
            return value

        alternate = reverse_keys(self.raw)
        self.assertEqual(canonical_json(self.raw), canonical_json(alternate))
        self.assertEqual(self.spec.digest, load_governance(alternate).digest)
        reordered = {**self.raw, "tenets": self.raw["tenets"][::-1]}
        self.assertNotEqual(self.spec.digest, load_governance(reordered).digest)

    def test_uncovered_provider_capabilities_are_explicit(self):
        manifest = load_manifest(read_document(ROOT / "mock-provider.yaml"))
        mock = MockProvider(manifest, {Capability.STATELESS_AUTHORIZATION: evaluate})
        required = mandatory_capabilities(self.spec)
        coverage = check_coverage(required, [mock.manifest])
        self.assertEqual(
            {
                Capability.DURABLE_OBLIGATION_TRACKING,
                Capability.TEMPORAL_CONSTRAINTS,
                Capability.COORDINATED_ADDITIVE_BUDGETS,
                Capability.TARGET_SIDE_EFFECT_ADMISSION,
            },
            set(coverage.missing),
        )
        judgments = mock.probe(
            Capability.STATELESS_AUTHORIZATION, self.spec, load_case(self.restart)
        )
        self.assertIn(Verdict.AUTHORIZED, [item.verdict for item in judgments])
        with self.assertRaises(UnsupportedCapability):
            mock.probe(
                Capability.COORDINATED_ADDITIVE_BUDGETS,
                self.spec,
                load_case(self.restart),
            )
        with self.assertRaises(UnsupportedCapability):
            mock.probe(
                Capability.EXPLICIT_PROHIBITION, self.spec, load_case(self.restart)
            )
