import runpy
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.recovery import recover
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.operations_cli import deployment, original, runtime
from kedgespec.serialization import ValidationError

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


class OperationalGovernance(unittest.TestCase):
    def test_disposable_deployment_and_operational_campaign(self):
        demo = runpy.run_path(str(EXAMPLES / "operational-governance/demo.py"))["demo"]
        with TemporaryDirectory() as directory:
            result = demo(Path(directory))
        self.assertEqual(
            result["configuration"]["approval"]["approvals"][0]["state"], "CONSUMED"
        )
        self.assertEqual(result["restart"]["draining"]["mode"], "DRAINING")
        self.assertEqual(result["restart"]["after_verified_recovery"]["mode"], "NORMAL")
        self.assertEqual(result["restart"]["fenced"], "PROVEN_NON_COMMIT")

    def test_pending_activation_and_missing_artifact_stay_unknown(self):
        fleet_type = runpy.run_path(str(EXAMPLES / "multi-agent-governance/demo.py"))[
            "Fleet"
        ]
        with TemporaryDirectory() as directory:
            fleet = fleet_type(Path(directory))
            workspace = fleet.workspace
            operation, _, credential = fleet.operation("incident", 4)
            actor = operation.document["actor"]
            next_source = deepcopy(fleet.source)
            next_source["revision"] = "changed"
            write_json(workspace.path("source"), next_source)
            plan = create(workspace)
            LocalApproval().approve(workspace, plan, plan["id"])
            with patch(
                "kedgespec.lifecycle.apply._finalize",
                side_effect=ValidationError("fixture interrupted"),
            ):
                self.assertEqual(apply(workspace, plan)["status"], "RECOVERY_REQUIRED")
            reopened = Workspace.load(workspace.root)
            self.assertEqual(deployment(reopened)["status"], "UNKNOWN")
            self.assertEqual(
                runtime(reopened, actor, "fleet", credential)["status"],
                "UNKNOWN_POLICY",
            )
            self.assertEqual(recover(reopened)["status"], "DEPLOYED")
            status = deployment(reopened)
            self.assertEqual(status["status"], "IN_SYNC")
            artifact = (
                reopened.release_dir(status["observed"]["pointer"]["release"])
                / "cedar.policies.cedar"
            )
            artifact.rename(artifact.with_suffix(".fixture-hidden"))
            self.assertEqual(
                deployment(reopened)["observed"]["providers"][0]["status"], "MISSING"
            )
            self.assertEqual(
                runtime(reopened, actor, "fleet", credential)["status"],
                "UNKNOWN_POLICY",
            )

    def test_original_inspection_hides_other_scopes_and_evidence_contents(self):
        fleet_type = runpy.run_path(str(EXAMPLES / "multi-agent-governance/demo.py"))[
            "Fleet"
        ]
        with TemporaryDirectory() as directory:
            fleet = fleet_type(Path(directory))
            first = fleet.operation("incident", 4)
            second = fleet.operation("deployment", 5)
            fleet.runtime.reserve(*first)
            fleet.execute(first)
            actor, credential = first[0].document["actor"], first[2]
            scope = runtime(fleet.workspace, actor, "fleet", credential)
            self.assertEqual([op["id"] for op in scope["operations"]], [first[0].id])
            self.assertEqual(
                original(fleet.workspace, second[0].id, actor, "fleet", credential)[
                    "status"
                ],
                "UNKNOWN",
            )
            explanation = original(
                fleet.workspace, first[0].id, actor, "fleet", credential
            )
            self.assertTrue(any(row["evidence"] for row in explanation["explanation"]))
            self.assertTrue(
                all("explanation" not in row for row in explanation["explanation"])
            )
