import asyncio
import json
import os
import runpy
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kedgespec.adapters.governed import GovernedOperations
from kedgespec.adapters.langgraph import build_graph
from kedgespec.adapters.openai_agents import build_governed_agent
from kedgespec.serialization import ValidationError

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

    def adapter(self):
        adapter = Mock(spec=GovernedOperations)
        adapter.labels.return_value = ("review", "other")
        adapter.parameters.return_value = {"flag": True}
        adapter.inspect.return_value = {
            "discovery": {"version": 1},
            "record_version": 7,
        }
        adapter.invoke.return_value = {"result": {"status": "REFUSED"}}
        return adapter

    def test_graph_rejects_caller_supplied_outcomes_and_inspections(self):
        adapter = self.adapter()
        graph = build_graph(adapter)
        for field, value in (
            ("result", {"status": "COMMITTED", "receipt": "unverified"}),
            ("obligations", [{"id": "unverified"}]),
            ("discovery", {"version": 0}),
            ("requirements", {"outstanding_requirements": []}),
        ):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                graph.invoke({"choice": "review", field: value})
        adapter.inspect.assert_not_called()
        adapter.invoke.assert_not_called()

    def test_graph_preserves_provider_inspection_without_retargeting(self):
        adapter = self.adapter()
        inspection = {**adapter.inspect.return_value, "choice": "other"}
        adapter.inspect.return_value = inspection
        result = build_graph(adapter).invoke({"choice": "review"})
        adapter.invoke.assert_called_once_with("review", inspection)
        self.assertEqual(
            result,
            {
                "choice": "review",
                "discovery": inspection["discovery"],
                "result": {"status": "REFUSED"},
            },
        )

    def test_inspection_refusal_never_reaches_the_writer(self):
        adapter = self.adapter()
        adapter.inspect.return_value = {"result": {"status": "REFUSED"}}
        result = build_graph(adapter).invoke({"choice": "review"})
        self.assertEqual(result["result"]["status"], "REFUSED")
        adapter.invoke.assert_not_called()

    def test_frameworks_report_unknown_after_a_lost_provider_response(self):
        for framework in ("graph", "agents"):
            with self.subTest(framework=framework):
                adapter = self.adapter()
                adapter.invoke.side_effect = TimeoutError("private provider detail")
                if framework == "graph":
                    result = build_graph(adapter).invoke({"choice": "review"})
                else:
                    agent = build_governed_agent(adapter, model="scripted")
                    result = json.loads(
                        asyncio.run(
                            agent.tools[0].on_invoke_tool(None, '{"flag":true}')
                        )
                    )
                self.assertEqual(
                    result["result"],
                    {
                        "status": "OUTCOME_UNKNOWN",
                        "code": "TOOL_OUTCOME_UNKNOWN",
                    },
                )
                self.assertNotIn("private provider detail", json.dumps(result))
                adapter.invoke.assert_called_once_with(
                    "review", adapter.inspect.return_value
                )
                adapter.lookup.assert_not_called()

    def test_agents_rechecks_parameters_after_inspection(self):
        adapter = self.adapter()
        agent = build_governed_agent(adapter, model="scripted")

        def inspect(label):
            adapter.parameters.return_value = {"flag": False}
            return {}

        adapter.inspect.side_effect = inspect
        result = json.loads(
            asyncio.run(agent.tools[0].on_invoke_tool(None, '{"flag":true}'))
        )
        self.assertEqual(result["result"]["code"], "INVALID_TOOL_ARGUMENTS")
        adapter.invoke.assert_not_called()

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
