import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from kedgespec import release
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create, render
from kedgespec.lifecycle.review import compare_review, workspace_review
from kedgespec.lifecycle.workspace import Workspace
from kedgespec.policy_tests import run_suite
from kedgespec.serialization import ValidationError

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
BASE = EXAMPLES / "developer-adoption"


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name in ("workspace", "governance", "providers", "execution", "tests"):
            shutil.copy(BASE / f"{name}.yaml", self.root)
        self.work = Workspace.load(self.root)
        self.source = self.work.path("source")

    def test_provider_only_and_replan(self):
        prior, _ = workspace_review(BASE, self.root)
        provider = self.work.path("execution")
        provider.write_text(
            provider.read_text().replace("governed-execution/restart", "other/restart")
        )
        summary, _ = workspace_review(BASE, self.root)
        self.assertIn("execution", summary["changed"])
        self.assertNotIn("other/restart", json.dumps(summary))
        self.assertFalse(self.work.path("state_dir").exists())
        plan = create(self.work, include_review=True, finite=True)
        self.assertEqual([], compare_review(summary, plan)["changed"])
        self.assertIn("execution", compare_review(prior, plan)["changed"])
        summary["changed"] = []
        with self.assertRaises(ValidationError):
            compare_review(summary, plan)

    def test_expansion_and_prior_location(self):
        plan = create(self.work)
        LocalApproval().approve(self.work, plan, plan["id"])
        self.assertEqual("DEPLOYED", apply(self.work, plan)["status"])
        before, rest = self.source.read_text().split("hard_policies:")
        self.source.write_text(before + "tenets:" + rest.split("tenets:")[1])
        summary, report = workspace_review(BASE, self.root)
        self.assertEqual("WITNESSED", summary["authority"]["expansion"])
        self.assertNotIn("instance-console", json.dumps(summary))
        self.assertTrue(report["authority"]["witnesses"][0]["case"])
        text = render(create(self.work, include_review=True, finite=True))
        self.assertIn("governance.yaml:", text)
        self.assertIn("instance-console", text)
        self.assertIn("Adoption", text)

    def test_bounds(self):
        self.source.write_text(
            self.source.read_text().replace(
                "instance-b,", ",".join(f"node-{i}" for i in range(15)) + ","
            )
        )
        summary, _ = workspace_review(BASE, self.root)
        self.assertEqual("UNKNOWN", summary["authority"]["expansion"])
        self.assertEqual("UNDETERMINED", summary["comparison"]["status"])
        self.assertEqual(256, summary["comparison"]["limit"])

    def test_offline_assertions_and_gap(self):
        suite = self.root / "tests.yaml"
        self.assertEqual("PASSED", run_suite(self.source, suite)["status"])
        suite.write_text(
            suite.read_text().replace("UNDETERMINED", "AUTHORIZED_AT_SNAPSHOT")
        )
        result = run_suite(self.source, suite)
        self.assertEqual("FAILED", result["status"])
        self.assertEqual(
            "UNDETERMINED", result["tests"][1]["failures"]["authorization"]["actual"]
        )
        result = run_suite(
            self.source,
            BASE / "coverage-tests.yaml",
            providers=BASE / "providers.yaml",
            unit="restart-adoption",
        )
        self.assertEqual("PASSED", result["status"])

    def test_native_cases_need_explicit_opt_in(self):
        root = EXAMPLES / "multi-agent-governance"
        args = (root / "governance.json", root / "native-tests.yaml")
        options = {
            "unit": "fleet",
            "providers": EXAMPLES / "cross-plane-sre/providers.yaml",
            "execution": EXAMPLES / "governed-execution/provider.yaml",
        }
        with self.assertRaisesRegex(ValidationError, "disposable"):
            run_suite(*args, **options)
        self.assertEqual(
            "PASSED",
            run_suite(*args, profile="disposable-restart", **options)["status"],
        )

    def test_release_scope_and_integrity(self):
        wheel = self.root / "kedgespec-1-py3-none-any.whl"
        wheel.write_bytes(b"test")
        sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
        manifest = {
            "package": "kedgespec",
            "version": "1",
            "working_tree_changes": False,
            "source_commit": "a" * 40,
            "artifacts": {wheel.name: {"sha256": sha, "size_bytes": 4}},
            "provider_matrix": release.matrix("1", "a" * 40, sha),
        }
        page = release.markdown(release.catalog(manifest, wheel))
        for expected in [
            "published",
            "research",
            "candidate",
            "pending independent",
            sha,
        ]:
            self.assertIn(expected, page)
        manifest["provider_matrix"]["profiles"][-1]["scope"] = "accepted"
        with self.assertRaises(ValueError):
            release.catalog(manifest, wheel)
        manifest["provider_matrix"] = release.matrix("1", "a" * 40, sha)
        wheel.write_bytes(b"fake")
        with self.assertRaises(ValueError):
            release.catalog(manifest, wheel)
