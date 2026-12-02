"""Check specification traceability and fail-closed external execution."""

import json
import re
import sys
import unittest

from run import HERE, execute, load_suite, run


class PortableConformance(unittest.TestCase):
    def test_every_normative_id_has_a_vector(self):
        spec, vectors, covered = load_suite()
        ids = re.findall(r"\*\*([A-Z]+-\d{3})\*\* —", (HERE.parent / "SPEC.md").read_text())
        self.assertCountEqual(ids, covered)
        self.assertEqual({v["profile"] for v in vectors}, set(spec["profiles"]))
        requirements = json.loads((HERE / "requirements.json").read_text())["requirements"]
        portable = {r["id"]: r for r in requirements if r["specification"] == spec["semantic_profile"]}
        self.assertCountEqual(portable, covered)
        for ident, row in portable.items():
            self.assertCountEqual(row["vectors"], [v["id"] for v in vectors if ident in v["requirements"]])

    def test_unsupported_dependency_fails_claim(self):
        spec, vectors, _ = load_suite()
        command = [sys.executable, "-c", 'print(\'{"status": "UNSUPPORTED"}\')']
        report = run(spec, vectors, command, "test", ["AGGREGATE"], 5)
        self.assertEqual(report["profile_results"]["AGGREGATE"], "FAILED")
        self.assertEqual(set(report["profile_results"]), {"AGGREGATE", "EFFECT", "CORE"})
        self.assertEqual(report["semantic_profile"], "acac-portable/0.1")
        self.assertFalse(report["claims_reference_specification_conformance"])

    def test_expected_results_are_not_sent_and_missing_fields_fail(self):
        spec, vectors, _ = load_suite()
        source = """import json, sys
message = json.load(sys.stdin)
assert "expected" not in message
print(json.dumps({"status": "OK", "observed": {}}))
"""
        verdict, details = execute([sys.executable, "-c", source], vectors[0], spec["protocol"], 5)
        self.assertEqual(verdict, "FAILED")
        self.assertIn("differences", details)
