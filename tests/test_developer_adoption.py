import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kedgespec.compiler.planning import transition
from kedgespec.diagnostics import authoring_schema, inspect_installation
from kedgespec.importers.cedar import read as cedar_import
from kedgespec.importers.harness import read as harness_import
from kedgespec.importers.review import assess, render
from kedgespec.language import SourceError, resolve
from kedgespec.lifecycle.plan import create, verify_plan
from kedgespec.lifecycle.workspace import initialize
from kedgespec.serialization import read_document

ROOT = Path(__file__).resolve().parents[1] / "examples"
DECLARATION = ROOT / "developer-adoption" / "governance.yaml"


class AdoptionReview(unittest.TestCase):
    def setUp(self):
        self.before = resolve(DECLARATION).document
        self.providers = read_document(ROOT / "cross-plane-sre" / "providers.yaml")
        self.execution = read_document(ROOT / "governed-execution" / "provider.yaml")

    def plan(self, after):
        return transition(
            self.before,
            after,
            self.providers,
            execution=self.execution,
            unit="restart-adoption",
            finite=True,
            include_review=True,
        )

    def test_review_replays_contraction_and_separates_types(self):
        after = deepcopy(self.before)
        after["hard_policies"][0]["selector"]["resources"].append("instance-b")
        plan = self.plan(after)
        review = plan["review"]
        self.assertEqual(review["authority"]["contraction"], "WITNESSED")
        self.assertEqual(review["authority"]["expansion"], "UNKNOWN")
        self.assertEqual(review["rules"][0]["modality_after"], "MUST_NOT")
        self.assertIn("cedar.policies.cedar", review["rules"][0]["affected_artifacts"])
        self.assertEqual(plan["coverage"]["unresolved"], [])
        self.assertTrue(all("case" in row for row in plan["authority"]["witnesses"]))
        self.assertTrue(
            any(
                row["case"]["action"]["resource"] == "instance-b"
                for row in plan["authority"]["witnesses"]
            )
        )

    def test_tenet_and_requirement_only_change_are_distinct(self):
        after = deepcopy(self.before)
        after["revision"] = "restart-new"
        after["tenets"][0]["advisory"] = (
            "Prefer local remediation when feasible and observable."
        )
        review = self.plan(after)["review"]
        self.assertTrue(review["preference_only"])
        self.assertEqual(
            review["may_require_revalidation"], ["planning_rationale", "preference"]
        )
        self.assertEqual(
            review["authority"]["expansion"], "RULED_OUT_BY_STRUCTURAL_IDENTITY"
        )
        after["mandates"][0]["requirements"][0]["payload"]["max_age_seconds"] = 20
        review = self.plan(after)["review"]
        self.assertFalse(review["preference_only"])
        self.assertEqual(review["execution_requirements"][0]["change"], "modified")
        self.assertIn("effect_admission", review["may_require_revalidation"])
        self.assertEqual(
            review["authority"]["expansion"], "RULED_OUT_BY_STRUCTURAL_IDENTITY"
        )

    def test_review_is_bound_in_workspace_plan(self):
        with TemporaryDirectory() as temp:
            work = initialize(Path(temp), unit="restart-adoption", execution=True)
            work.path("source").write_bytes(DECLARATION.read_bytes())
            plan = create(work, finite=True, include_review=True)
            verify_plan(plan)
            self.assertEqual(plan["activation"]["status"], "READY")
            self.assertEqual(
                plan["changes"]["review"]["authority"]["expansion"], "WITNESSED"
            )

    def test_assessment_gates_proven_inconsistency_on_expectation(self):
        old = ROOT / "governance-lifecycle"
        sample = ROOT / "brownfield-adoption"
        sources = cedar_import(
            old / "existing.cedar", read_document(old / "bindings.yaml")
        )
        tools = harness_import(sample / "existing-tools.yaml")
        inventory = read_document(sample / "inventory.json")
        report = assess(sources, tools, inventory=inventory)
        counts = report["assessment"]["summary"]["counts"]
        self.assertEqual(counts["proven_inconsistencies"], 0)
        self.assertGreater(counts["potential_authority_drift"], 0)
        self.assertEqual(counts["revision_discrepancies"], 1)
        self.assertEqual(counts["missing_provenance"], 1)
        self.assertIn("Visibility expectation unspecified", render(report))
        mirror = assess(sources, {**tools, "expectation": "mirror_gateway"})
        for index in mirror["assessment"]["finding_indexes"]["proven_inconsistencies"]:
            self.assertEqual(
                mirror["findings"][index]["assurance"], "PROVEN_INCONSISTENCY"
            )
        self.assertGreater(
            mirror["assessment"]["summary"]["counts"]["proven_inconsistencies"], 0
        )

    def test_doctor_and_source_hints(self):
        self.assertIn("completion", authoring_schema()["title"])
        self.assertEqual(inspect_installation([], opa_binary=None)["status"], "READY")
        with patch(
            "kedgespec.diagnostics.NativeOPA", side_effect=FileNotFoundError
        ) as native:
            # An unselected optional native engine is never probed.
            inspect_installation([], opa_binary=None)
            native.assert_not_called()
        report = inspect_installation(["opa"], opa_binary=Path("/uninstalled-opa"))
        self.assertEqual(report["status"], "BLOCKED")
        self.assertIn("1.23.0", report["checks"][-1]["remediation"])
        with TemporaryDirectory() as temp:
            source = Path(temp) / "typo.yaml"
            source.write_text(
                DECLARATION.read_text().replace(
                    "fact.instance_unhealthy", "fact.instance_unhealty"
                )
            )
            with self.assertRaisesRegex(
                SourceError, r"typo.yaml:\d+:\d+: E_RULE.*Use fact.instance_unhealthy"
            ):
                resolve(source)
