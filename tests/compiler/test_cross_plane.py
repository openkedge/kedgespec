import json
import subprocess
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import load_case
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.compiler.planning import transition
from kedgespec.evaluation import evaluate
from kedgespec.judgments import JudgmentType, Verdict
from kedgespec.nir import (
    Approval,
    FreshEvidence,
    Reservation,
    TargetPrecondition,
    load_governance,
)
from kedgespec.sdk import Harness
from kedgespec.serialization import ValidationError, read_document, validate_structure

ROOT = Path(__file__).resolve().parents[2] / "examples"
EXAMPLE = ROOT / "cross-plane-sre"


class CompilerConformance(unittest.TestCase):
    def setUp(self):
        self.source = read_document(EXAMPLE / "governance.yaml")
        self.providers = read_document(EXAMPLE / "providers.yaml")
        self.raw_case = read_document(EXAMPLE / "case.yaml")

    def compile(self, source=None, providers=None):
        return compile_governance(source or self.source, providers or self.providers)

    def with_requirements(self):
        source = deepcopy(self.source)
        source["mandates"][0]["requirements"] = [
            {
                "id": "health",
                "kind": "fresh_evidence",
                "payload": {
                    "fact": "unhealthy",
                    "subject": "action_resource",
                    "max_age_seconds": 5,
                    "source_profile": "monitoring-v1",
                },
            },
            {
                "id": "capacity",
                "kind": "reservation",
                "payload": {
                    "budget": "production-disruption",
                    "unit": "instances",
                    "scope": "action_resource",
                    "quantity": {"op": "fact", "name": "disruption_units"},
                },
            },
            {
                "id": "manager",
                "kind": "approval",
                "payload": {
                    "approval_type": "incident-exception",
                    "authority": "incident-commander",
                    "binding": "exact_action",
                },
            },
            {
                "id": "target",
                "kind": "target_precondition",
                "payload": {
                    "predicate": {"op": "fact", "name": "unhealthy"},
                    "scope": "action_resource",
                    "boundary": "before_effect",
                },
            },
        ]
        return source

    def test_content_bound_evidence_across_planes_and_replayed_ids(self):
        compiled = self.compile()
        with TemporaryDirectory() as directory:
            path = Path(directory)
            compiled.write(path)
            cedar = CedarAdapter.from_directory(path)
            harness = Harness.from_file(path / "harness.bundle.json")
            case = load_case(self.raw_case).proposal
            local = harness.preflight(case.action, case.snapshot)
            remote = cedar.authorize(case)
            self.assertEqual(local.context_references, remote.context_references)
            self.assertEqual(
                set(local.evidence_references), set(remote.evidence_references)
            )
            modified = deepcopy(self.raw_case)
            modified["snapshot"]["observations"][1]["value"] = 2
            second = cedar.authorize(load_case(modified).proposal)
            self.assertEqual(remote.verdict, second.verdict)
            old = {item.id: item.digest for item in remote.evidence_references}
            new = {item.id: item.digest for item in second.evidence_references}
            self.assertNotEqual(old["count-42"], new["count-42"])
            self.assertEqual(old["health-42"], new["health-42"])
            self.assertNotEqual(remote.context_references, second.context_references)
            reordered = deepcopy(self.raw_case)
            reordered["snapshot"]["observations"].reverse()
            self.assertEqual(
                remote.id, cedar.authorize(load_case(reordered).proposal).id
            )

    def test_evidence_binds_observation_metadata_and_missing_differs_from_false(self):
        spec = load_governance(self.source)
        original = evaluate(spec, load_case(self.raw_case))[-1]
        for key, value in (
            ("at", "2026-11-29T15:59:58Z"),
            ("subject", "sre-agent"),
            ("resource", "zone-a"),
            ("source", "alternate"),
        ):
            with self.subTest(field=key):
                modified = deepcopy(self.raw_case)
                modified["snapshot"]["observations"][0][key] = value
                result = evaluate(spec, load_case(modified))[-1]
                evidence = lambda judgment: next(
                    item.digest
                    for item in judgment.evidence_references
                    if item.id == "health-42"
                )
                self.assertEqual(original.verdict, result.verdict)
                self.assertNotEqual(evidence(original), evidence(result))
                self.assertNotEqual(
                    original.context_references, result.context_references
                )

        raw = deepcopy(self.raw_case)
        raw["snapshot"]["observations"][0]["value"] = False
        false = evaluate(spec, load_case(raw))[-1]
        del raw["snapshot"]["observations"][0]
        missing = evaluate(spec, load_case(raw))[-1]
        self.assertIs(Verdict.INFEASIBLE, false.verdict)
        self.assertIs(Verdict.UNDETERMINED, missing.verdict)
        self.assertNotEqual(false.context_references, missing.context_references)
        self.assertTrue(
            any(
                item.fact == "unhealthy" and item.status == "missing"
                for item in missing.observation_references
            )
        )

    def test_legacy_and_versioned_judgments_remain_verifiable(self):
        original = ROOT / "autonomous-sre"
        spec = load_governance(read_document(original / "governance.yaml"))
        case = load_case(read_document(original / "restart.yaml"))
        old = evaluate(spec, case)[-1]
        self.assertEqual(
            "sha256:e48dc9d9c3eddc9a05541018838ef5878b5f3354d98efc0df811258e3070b5ab",
            old.id,
        )
        validate_structure("judgment", old.to_dict())
        newer = evaluate(spec, replace(case, version="0.2"))[-1]
        validate_structure("judgment", newer.to_dict(), "0.2")
        self.assertNotEqual(old.id, newer.id)
        self.assertTrue(all(item.digest for item in newer.evidence_references))

    def test_typed_requirements_are_validated_reported_and_block_readiness(self):
        compiled = self.compile(self.with_requirements())
        self.assertFalse(compiled.ready)
        self.assertEqual(
            {"UNSUPPORTED_REQUIREMENT"},
            {gap["code"] for gap in compiled.manifest["unsupported"]},
        )
        expected = {FreshEvidence, Reservation, Approval, TargetPrecondition}
        self.assertEqual(
            expected,
            {type(item.payload) for item in compiled.spec.mandates[0].requirements},
        )
        results = evaluate(compiled.spec, load_case(self.raw_case))
        judgment = next(
            item for item in results if item.type is JudgmentType.EXECUTION_REQUIREMENTS
        )
        validate_structure("judgment", judgment.to_dict(), "0.2")
        self.assertEqual(
            expected, {type(item.payload) for item in judgment.outstanding_requirements}
        )
        scope = {
            item["capability"]
            for item in compiled.manifest["assignments"]
            if item.get("requirement")
        }
        self.assertIn("fresh_evidence_at_admission", scope)
        self.assertIn("coordinated_additive_budgets", scope)
        self.assertIn("approval_at_admission", scope)
        with TemporaryDirectory() as directory:
            path = Path(directory)
            compiled.write(path)
            rejection = CedarAdapter.from_directory(path).authorize(
                load_case(self.raw_case).proposal
            )
            self.assertIs(Verdict.EXECUTION_REJECTED, rejection.verdict)
            self.assertEqual(
                expected,
                {type(item.payload) for item in rejection.outstanding_requirements},
            )

    def test_malformed_typed_requirements_fail_validation(self):
        for position, field, value in (
            (0, "fact", "undeclared"),
            (0, "max_age_seconds", 5.0),
            (1, "quantity", {"op": "literal", "type": "integer", "value": 0}),
            (1, "quantity", {"op": "fact", "name": "unhealthy"}),
            (2, "binding", "some_action"),
            (3, "predicate", {"op": "fact", "name": "disruption_units"}),
        ):
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(ValidationError),
            ):
                raw = self.with_requirements()
                raw["mandates"][0]["requirements"][position]["payload"][field] = value
                load_governance(raw)

    def test_full_sre_reports_unsupported_and_adapter_refuses_analysis_only(self):
        raw = read_document(ROOT / "autonomous-sre" / "governance.yaml")
        result = self.compile(raw)
        self.assertFalse(result.ready)
        self.assertIn("cedar.policies.cedar", result.artifacts)
        self.assertEqual(
            "analysis_only",
            next(
                item["status"]
                for item in result.manifest["artifacts"]
                if item["name"] == "cedar.policies.cedar"
            ),
        )
        self.assertIn(
            "UNSUPPORTED_OBLIGATION",
            {item["code"] for item in result.manifest["unsupported"]},
        )
        self.assertIn(
            "UNSUPPORTED_MANDATORY_RULE",
            {item["code"] for item in result.manifest["unsupported"]},
        )
        uncovered = {
            item["capability"] for item in result.manifest["assignments"] if item["gap"]
        }
        self.assertIn("coordinated_additive_budgets", uncovered)
        self.assertIn("durable_obligation_tracking", uncovered)

    def test_rule_traceability_and_deterministic_compilation(self):
        first = self.compile()
        second = self.compile(
            dict(reversed(list(self.source.items()))),
            {
                **self.providers,
                "providers": list(reversed(self.providers["providers"])),
            },
        )
        self.assertEqual(first.manifest, second.manifest)
        self.assertEqual(first.artifacts, second.artifacts)
        self.assertEqual(
            {"m-remediate", "h-disruption", "h-protect-customer-data"},
            {
                item["rule"]
                for item in first.manifest["rule_mappings"]
                if item["artifact"] == "cedar.policies.cedar"
            },
        )
        self.assertEqual("UNDEPLOYED", first.manifest["assurance"]["deployment"])

    def test_disclosure_and_unresolvable_provider_binding(self):
        source = {**self.source, "disclosure": {"agent_plane": "restricted"}}
        result = self.compile(source)
        self.assertFalse(result.ready)
        bundle = json.loads(result.artifacts["harness.bundle.json"])
        self.assertIsNone(bundle["nir"])
        self.assertEqual([], bundle["rule_ids"])
        self.assertNotIn(b"m-remediate", result.artifacts["harness.guidance.txt"])
        with self.assertRaises(ValidationError):
            Harness(bundle)
        providers = deepcopy(self.providers)
        providers["providers"][0]["bindings"] = "unresolved-inputs"
        config = self.compile(providers=providers)
        self.assertFalse(config.ready)
        self.assertIn(
            "INCOMPATIBLE_PROVIDER",
            {item["code"] for item in config.manifest["unsupported"]},
        )

    def test_digests_and_manifest_readiness_are_checked_on_load(self):
        result = self.compile()
        with TemporaryDirectory() as directory:
            root = Path(directory)
            result.write(root)
            with self.assertRaisesRegex(ValidationError, "expected source digest"):
                CedarAdapter.from_directory(root, expected_source_digest="wrong")
            (root / "cedar.policies.cedar").write_text("")
            with self.assertRaisesRegex(ValidationError, "digest mismatch"):
                CedarAdapter.from_directory(root)
            result.write(root)
            manifest = json.loads((root / "manifest.json").read_text())
            manifest["rule_mappings"].clear()
            (root / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValidationError, "reconstructed"):
                CedarAdapter.from_directory(root)

    def test_plan_labels_structural_change_and_authority_witness(self):
        no_tenets = {**self.source, "revision": "revised", "tenets": []}
        p = transition(self.source, no_tenets, self.providers)
        self.assertEqual("SAME_IMMEDIATE_AUTHORIZATION", p["authority"]["relationship"])
        self.assertNotIn("cedar.policies.cedar", p["changes"]["artifacts"]["modified"])
        self.assertIn("harness.guidance.txt", p["changes"]["artifacts"]["modified"])
        hard = deepcopy(no_tenets)
        hard["hard_policies"][0]["condition"]["args"][0]["args"][1]["value"] = 2
        p = transition(self.source, hard, self.providers, witnesses=(self.raw_case,))
        self.assertEqual(
            "SEMANTIC_RELATIONSHIP_UNDETERMINED", p["authority"]["assurance"]
        )
        self.assertEqual("CONTRACTION", p["authority"]["witnesses"][0]["direction"])
        self.assertIn("cedar.policies.cedar", p["changes"]["artifacts"]["modified"])

    def test_cycles_remain_unresolved_without_affecting_admissibility(self):
        raw = deepcopy(self.source)
        raw["mandates"][0]["selector"]["actions"].append("cordon_zone")
        literal = lambda action: {
            "op": "literal",
            "type": "action_type",
            "value": action,
        }
        test = lambda action: {
            "op": "eq",
            "args": [{"op": "action", "field": "type"}, literal(action)],
        }
        edges = (
            ("restart_instance", "failover_zone"),
            ("failover_zone", "cordon_zone"),
            ("cordon_zone", "restart_instance"),
        )
        raw["tenets"] = [
            {
                "id": f"t-{left}",
                "modality": "SHOULD",
                "prefer": test(left),
                "over": test(right),
            }
            for left, right in edges
        ]
        compiled = self.compile(raw)
        harness = Harness(json.loads(compiled.artifacts["harness.bundle.json"]))
        proposal = load_case(self.raw_case).proposal
        candidates = {
            left: replace(proposal, action={**proposal.action, "type": left})
            for left, _ in edges
        }
        report = harness.compare_candidates(candidates)
        self.assertEqual(sorted(candidates), report["cycle_members"])
        self.assertEqual("RAW_PAIRWISE_SUPPORT", report["ordering_assurance"])
        self.assertEqual(
            {Verdict.FEASIBLE},
            {
                harness.preflight(item.action, item.snapshot).verdict
                for item in candidates.values()
            },
        )

    def test_cli_compile_distinguishes_ready_and_analysis_and_plan_works(self):
        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "kedgespec", *args],
                text=True,
                capture_output=True,
                check=False,
            )

        with TemporaryDirectory() as directory:
            ready = cli(
                "compile",
                EXAMPLE / "governance.yaml",
                "--providers",
                EXAMPLE / "providers.yaml",
                "--out",
                directory,
            )
            self.assertEqual(0, ready.returncode, ready.stderr)
            blocked = cli(
                "compile",
                ROOT / "autonomous-sre" / "governance.yaml",
                "--providers",
                EXAMPLE / "providers.yaml",
                "--out",
                directory,
            )
            self.assertEqual(3, blocked.returncode, blocked.stderr)
            self.assertEqual(
                "ANALYSIS_ONLY", json.loads(blocked.stdout)["deployment_status"]
            )
            plan = cli(
                "plan",
                EXAMPLE / "governance.yaml",
                EXAMPLE / "governance.yaml",
                "--providers",
                EXAMPLE / "providers.yaml",
            )
            self.assertEqual(0, plan.returncode, plan.stderr)
            self.assertEqual(
                [], json.loads(plan.stdout)["changes"]["artifacts"]["modified"]
            )
