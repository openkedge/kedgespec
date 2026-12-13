"""End-to-end convergence checks across the four local workspace profiles."""

import unittest
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from kedgespec.language import LOCK, resolve
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.state import StateStore
from kedgespec.lifecycle.workspace import Workspace, initialize, write_json

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def starter(root: Path, profile: str) -> Workspace:
    work = initialize(
        root,
        unit="fleet" if profile == "modular" else "sre",
        execution=profile in {"modular", "composed"},
    )
    source = work.path("source")
    if profile == "modular":
        sample = EXAMPLES / "agent-controls-as-code"
        source.write_bytes((sample / "governance.yaml").read_bytes())
        copytree(sample / "modules", root / "modules")
        pinned = resolve(
            source,
            providers=work.providers(),
            execution=work.execution(),
            update_lock=True,
        )
        write_json(root / LOCK, pinned.lock)
    elif profile == "composed":
        sample = EXAMPLES / "compositional-governance"
        source.write_bytes((sample / "governance.json").read_bytes())
        work.path("execution").write_bytes((sample / "provider.json").read_bytes())
    elif profile == "stateless":
        source.write_bytes((EXAMPLES / "cross-plane-sre/governance.yaml").read_bytes())
    return work


class ConvergenceTests(unittest.TestCase):
    def test_repeated_plans_keep_one_verified_generation(self):
        for profile in ("empty", "stateless", "modular", "composed"):
            with self.subTest(profile=profile), TemporaryDirectory() as temp:
                workspace = starter(Path(temp), profile)
                first = create(workspace)
                LocalApproval().approve(workspace, first, first["id"])
                self.assertEqual(apply(workspace, first)["status"], "DEPLOYED")
                store = StateStore(workspace)
                initial = store.read()
                pointer = workspace.pointer.read_bytes()
                for cycle in range(20):
                    reopened = Workspace.load(workspace.root)
                    plan = create(reopened, include_review=bool(cycle % 2))
                    self.assertEqual(plan["disposition"], "NO_CHANGES")
                    self.assertEqual(plan["activation"]["operations"], [])
                    self.assertEqual(apply(reopened, plan)["status"], "NO_CHANGES")
                self.assertEqual(initial, store.read())
                self.assertEqual(pointer, workspace.pointer.read_bytes())
                self.assertEqual(len(list((store.root / "releases").iterdir())), 1)
                self.assertEqual(apply(workspace, first)["status"], "ALREADY_APPLIED")
