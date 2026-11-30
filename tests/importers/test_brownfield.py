import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.importers import cedar, harness
from kedgespec.importers.consistency import analyze
from kedgespec.serialization import ValidationError, bytes_digest, read_document

ROOT = Path(__file__).resolve().parents[2] / "examples" / "governance-lifecycle"


class BrownfieldTests(unittest.TestCase):
    def setUp(self):
        self.bindings = read_document(ROOT / "bindings.yaml")
        self.cedar = cedar.read(ROOT / "existing.cedar", self.bindings)
        self.harness = harness.read(ROOT / "structured-tools.yaml")

    def test_provenance_import_and_native_witnesses_are_reproducible(self):
        self.assertEqual("UNAPPROVED_CANDIDATE", self.cedar["status"])
        self.assertEqual("UNAPPROVED_VISIBILITY", self.harness["status"])
        provenance = self.cedar["provenance"]
        self.assertEqual(
            bytes_digest((ROOT / "existing.cedar").read_bytes()),
            provenance[0]["digest"],
        )
        self.assertEqual("gateway-restart", provenance[0]["original_annotation"])
        comparison = analyze(self.cedar, self.harness)
        self.assertEqual(6, comparison["cases"])
        self.assertEqual(comparison, analyze(self.cedar, self.harness))
        authority = next(
            item
            for item in comparison["findings"]
            if item["action"]["type"] == "delete_customer_data"
        )
        self.assertEqual("AUTHORITY_DRIFT", authority["kind"])
        self.assertEqual("POTENTIAL_AUTHORITY_DRIFT", authority["assurance"])
        self.assertEqual("DENY", authority["gateway"]["decision"])
        self.assertTrue(authority["harness"]["visible"])
        self.assertIn("gateway-protect-data", authority["gateway"]["rules"])
        discretion = next(
            item for item in comparison["findings"] if item["kind"] == "DISCRETION_LOSS"
        )
        self.assertEqual("POTENTIAL_AUTONOMY_LOSS", discretion["assurance"])
        self.assertEqual({"unhealthy": True}, discretion["facts"])
        self.assertEqual("ALLOW", discretion["gateway"]["decision"])

    def test_explicit_expectation_controls_discretion_classification(self):
        for expectation, expected in (
            ("narrower_scope", "INTENTIONAL_NARROWING"),
            ("mirror_gateway", "PROVEN_INCONSISTENCY"),
        ):
            with self.subTest(expectation=expectation):
                updated = {**self.harness, "expectation": expectation}
                result = analyze(self.cedar, updated)
                discretion = next(
                    item
                    for item in result["findings"]
                    if item["kind"] == "DISCRETION_LOSS"
                )
                self.assertEqual(expected, discretion["assurance"])

    def test_unsupported_syntax_and_missing_mapping_cannot_yield_partial_candidate(
        self,
    ):
        variants = [
            'permit(principal, action == Action::"restart", resource == Instance::"primary");',
            'permit(principal == User::"sre", action == Action::"missing", resource == Instance::"primary");',
            'permit(principal == User::"sre", action == Action::"restart", resource == Instance::"primary") when { context.count > 0 };',
        ]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mixed.cedar"
            for invalid in variants:
                with self.subTest(invalid=invalid):
                    path.write_text(
                        (ROOT / "existing.cedar").read_text() + "\n" + invalid,
                        encoding="utf-8",
                    )
                    report = cedar.read(path, self.bindings)
                    self.assertIsNone(report["candidate"])
                    self.assertTrue(report["unresolved"])
                    self.assertEqual(
                        "UNDETERMINED", analyze(report, self.harness)["status"]
                    )

    def test_mapping_scope_and_workspace_candidate_are_not_interchangeable(self):
        self.bindings["principals"][0]["bind"] = "*"
        with self.assertRaises(ValidationError):
            cedar.read(ROOT / "existing.cedar", self.bindings)
        unsupported_tool = {
            **self.harness["tools"][0],
            "id": "unmapped",
            "scopes": ["development"],
        }
        updated = {**self.harness, "tools": [unsupported_tool]}
        result = analyze(self.cedar, updated)
        self.assertTrue(
            any(item["kind"] == "MISSING_POLICY_MAPPING" for item in result["findings"])
        )
