import os
import runpy
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

DEMO = (
    Path(__file__).resolve().parents[2]
    / "examples/interoperable-agent-governance/demo.py"
)


class GovernedFrameworks(unittest.TestCase):
    def setUp(self):
        if not all(find_spec(name) for name in ("agents", "langgraph")):
            message = "The pinned OpenAI Agents SDK and LangGraph extras are required"
            if os.environ.get("KEDGESPEC_REQUIRE_GOVERNED"):
                self.fail(message)
            self.skipTest(message)
        self.demo = runpy.run_path(str(DEMO))

    def test_native_sdk_runner_and_graph_share_governance(self):
        with TemporaryDirectory() as temp:
            rows = self.demo["compare_frameworks"](Path(temp))
            self.assertEqual(rows["langgraph"], rows["openai-agents"])
            self.assertEqual(
                rows["openai-agents"]["native_authorization"], "CEDAR_AUTHORIZED"
            )
            self.assertEqual(rows["openai-agents"]["less_preferred"]["duty_count"], 1)

    def test_native_sdk_runner_failures_replanning_and_reconciliation(self):
        with TemporaryDirectory() as temp:
            result = self.demo["sdk_scenarios"](Path(temp))
        self.assertEqual(
            result["missing_sdk_approval"]["code"], "SDK_APPROVAL_OUTSTANDING"
        )
        self.assertEqual(result["unsupported_approval"], "BLOCKED")
        self.assertEqual(result["reconciliation"]["status"], "RECONCILED")
