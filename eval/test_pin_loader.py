"""Negative controls for the research source isolation boundary."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pin_loader


class PinIsolation(unittest.TestCase):
    def test_modified_source_and_schema_are_rejected(self):
        root = pin_loader.ensure_pinned_kedgespec()
        for name in ("src/kedgespec/serialization.py", "src/kedgespec/schemas/nir-v0.1.schema.json"):
            with self.subTest(name=name):
                path = root / name
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b"\n")
                    with self.assertRaisesRegex(RuntimeError, "integrity"):
                        pin_loader.verify_snapshot()
                finally:
                    path.write_bytes(original)
        pin_loader.verify_snapshot()

    def test_unexpected_submodule_origin_is_rejected(self):
        with patch.dict(sys.modules, {"kedgespec.imposter": SimpleNamespace(__file__=__file__)}):
            with self.assertRaisesRegex(RuntimeError, "Unexpected import origin"):
                pin_loader.verify_snapshot()

    def test_incorrect_extracted_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pyproject.toml").write_text('[project]\nversion = "1.0"\n')
            with self.assertRaisesRegex(RuntimeError, "Expected KedgeSpec 0.8.0a4"):
                pin_loader.validate_version(root)

    def test_pin_is_required_in_repository_history(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pin_loader, "KEDGESPEC_REPO", Path(tmp)):
            import subprocess

            subprocess.run(["git", "init", "-q", tmp], check=True)
            with self.assertRaises(subprocess.CalledProcessError):
                pin_loader.local_provenance(pin_loader.PINNED_COMMIT)
