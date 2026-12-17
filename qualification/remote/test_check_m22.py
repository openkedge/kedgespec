"""Synthetic handoff inputs test validation only. No hosts are contacted."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import check_m22

HERE = Path(__file__).parent
EXAMPLE = HERE / "m22-environment.example.json"


def fixture():
    data = json.loads(EXAMPLE.read_bytes())
    for host in ("control", "consumer", "target"):
        data["authorized_hosts"].append(
            {"host": host, "domain": host, "authorization": "private-reference"}
        )
        data["measured_clock_bounds"].append(
            {"host": host, "max_error_ms": 12, "evidence": "sample"}
        )
    for role in ("control", "consumer", "postgres", "peer"):
        host = "target" if role in ("postgres", "peer") else role
        data["provider_instances"].append(
            {"role": role, "host": host, "identity": role, "binary_sha256": "1" * 64}
        )
        data["trust_roots"].append({"identity": role, "root_sha256": "2" * 64})
        data["identity_owners"].append({"identity": role, "owner": "operator"})
    data["database_owners"] = [{"database": "target", "owner": "db-owner"}]
    data["effect_writers"] = [
        {"database": "target", "identity": "writer", "owner": "writer-owner"}
    ]
    data["recovery_owners"] = [{"owner": "recovery"}]
    data["independent_target_observers"] = [
        {"owner": "observer", "read_only_evidence": "grant"}
    ]
    data["acceptance_authorities"] = [
        {"owner": "reviewer", "read_only_evidence": "grant"}
    ]
    for category, cases in check_m22.FAULTS.items():
        data["authorized_fault_boundaries"][category] = [
            {
                "case": case,
                "host": "target",
                "boundary": "test-only",
                "authorization": "private-reference",
            }
            for case in cases
        ]
    return data


class Handoff(unittest.TestCase):
    def run_cli(self, raw, code):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_bytes(raw)
            result = subprocess.run(
                [sys.executable, str(HERE / "check_m22.py"), str(path)],
                capture_output=True,
                check=False,
            )
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn(b"private-reference", result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["cross_host"], "BLOCKED_REMOTE_ENVIRONMENT")
        self.assertEqual(report["execution"], "NOT_RUN")
        return report

    def test_review_does_not_grant_authority(self):
        pending = self.run_cli(EXAMPLE.read_bytes(), 3)
        self.assertIn("authorized_hosts", pending["missing"])
        complete = self.run_cli(json.dumps(fixture()).encode(), 0)
        self.assertEqual(complete["status"], "REVIEW_REQUIRED")
        self.assertFalse(complete["missing"])

    def test_reject_substitution_without_reflecting_input(self):
        for field, value in (
            ("status", "APPROVED"),
            ("source_commits", {}),
            ("wheel_sha256", "0" * 64),
            ("password", "private-reference"),
        ):
            with self.subTest(field=field):
                self.run_cli(json.dumps({**fixture(), field: value}).encode(), 1)
        self.run_cli(b'{"status":1,"status":"private-reference"}', 1)

    def test_topology_and_ownership(self):
        for section, idx, field, value in (
            ("provider_instances", 0, "host", "unknown"),
            ("provider_instances", 1, "host", "control"),
            ("provider_instances", 2, "binary_sha256", "unknown"),
            ("provider_instances", 3, "host", "control"),
            ("authorized_hosts", 2, "domain", "consumer"),
            ("identity_owners", 2, "identity", "peer"),
            ("effect_writers", 0, "database", "unknown"),
            ("independent_target_observers", 0, "owner", "writer-owner"),
            ("acceptance_authorities", 0, "owner", "db-owner"),
            ("measured_clock_bounds", 0, "max_error_ms", False),
            ("measured_clock_bounds", 1, "max_error_ms", -1),
            ("trust_roots", 0, "identity", "other"),
        ):
            with self.subTest(section=section, field=field, value=value):
                data = fixture()
                data[section][idx][field] = value
                with self.assertRaises(ValueError):
                    check_m22.inspect(data)

    def test_missing_or_unscoped_faults(self):
        data = fixture()
        faults = data["authorized_fault_boundaries"]
        faults["network"] = []
        self.assertEqual(
            check_m22.inspect(data), ["network.delayed_delivery", "network.partition"]
        )
        faults["storage"][0]["host"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unauthorized host"):
            check_m22.inspect(data)


if __name__ == "__main__":
    unittest.main()
