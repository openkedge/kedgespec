import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kedgespec.language import LOCK, resolve
from kedgespec.language.packages import REQUIRED, locked, qualify, wheel_identity
from kedgespec.lifecycle.workspace import write_json
from kedgespec.serialization import ValidationError

DEMO = Path(__file__).resolve().parents[1] / "examples/developer-adoption"


class Packages(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        env = patch.dict(os.environ, KEDGESPEC_MIRROR=str(self.directory))
        env.start()
        self.addCleanup(env.stop)
        self.source = self.directory / "governance.yaml"
        self.source.write_bytes((DEMO / "governance.yaml").read_bytes())

    def exercise(self, passed, sha):
        wheel = "fixture-1-py3-none-any.whl"
        package = {
            "name": "fixture",
            "wheel": wheel,
            "module": "fixture.conformance",
            "sha256": sha,
        }
        report = {
            "provider": "example",
            "profile": "fixture",
            "pin": "operator-pin",
            "passed": sorted(passed),
        }
        with (
            patch("kedgespec.language.packages.wheel_identity", return_value=package),
            patch("subprocess.run") as process,
        ):
            process.return_value.stdout = json.dumps(report)
            return qualify(wheel, sha, "fixture.conformance")

    def test_missing_scenarios_not_lockable(self):
        result = self.exercise(REQUIRED - {"denial"}, "a" * 64)
        self.assertEqual(result["status"], "UNQUALIFIED")
        self.assertEqual(result["missing"], ["denial"])
        with self.assertRaises(FileNotFoundError):
            locked([result["id"]])

    def test_explicit_upgrade_tamper_and_revalidation(self):
        first = self.exercise(REQUIRED, "a" * 64)
        second = self.exercise(REQUIRED, "b" * 64)
        with patch(
            "kedgespec.language.packages.wheel_identity", return_value=first["package"]
        ):
            initial = resolve(self.source, update_lock=True, package_pins=[first["id"]])
            write_json(self.directory / LOCK, initial.lock)
            self.assertEqual(resolve(self.source).lock, initial.lock)
            self.assertEqual(resolve(self.source, update_lock=True).lock, initial.lock)
            with self.assertRaisesRegex(ValidationError, "upgrade"):
                resolve(self.source, update_lock=True, package_pins=[second["id"]])
        with patch(
            "kedgespec.language.packages.wheel_identity", return_value=second["package"]
        ):
            upgraded = resolve(
                self.source,
                update_lock=True,
                package_pins=[second["id"]],
                upgrade_packages=True,
            )
            self.assertNotEqual(upgraded.lock["id"], initial.lock["id"])
        with self.assertRaises(ValidationError):
            resolve(self.source)
        path = self.directory / (first["id"][7:] + ".json")
        path.write_text("{}")
        with self.assertRaisesRegex(ValidationError, "evidence"):
            resolve(self.source)

    def test_mirror_rejects_wrong_bytes_and_unscoped_paths(self):
        (self.directory / "fixture.whl").write_bytes(b"changed")
        for wheel in ("fixture.whl", "../fixture.whl", "/tmp/fixture.whl"):
            with self.assertRaises(ValidationError):
                wheel_identity(wheel, "a" * 64, "fixture.conformance")
