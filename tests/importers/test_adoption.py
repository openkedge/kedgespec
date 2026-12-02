import os
import shutil
import unittest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec import interchange
from kedgespec.adapters import openai_agents
from kedgespec.importers import cedar, harness, rego
from kedgespec.importers.consistency import analyze
from kedgespec.importers.review import assess, render
from kedgespec.language import format_source, resolve
from kedgespec.lifecycle.workspace import initialize
from kedgespec.serialization import ValidationError, bytes_digest, read_document

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
BROWNFIELD = EXAMPLES / "brownfield-adoption"
INCUMBENT = EXAMPLES / "governance-lifecycle"


class AdoptionTests(unittest.TestCase):
    def setUp(self):
        self.bindings = read_document(INCUMBENT / "bindings.yaml")
        self.tools = harness.read(BROWNFIELD / "existing-tools.yaml")

    def test_rego_withholds_unknown_program_and_rechecks_saved_source(self):
        source = BROWNFIELD / "policy.rego"
        imported = rego.read(source, self.bindings)
        self.assertEqual(imported["status"], "UNAPPROVED_CANDIDATE")
        self.assertEqual(imported["provenance"][0]["candidate_rule"], "gateway-restart")
        modified = {**imported, "candidate": {**imported["candidate"], "mandates": []}}
        with self.assertRaisesRegex(ValidationError, "differs from its source"):
            analyze(modified, self.tools)
        text = source.read_text() + "\nother if { true }\n"
        unsupported = rego.project(
            [
                {
                    "name": source.name,
                    "text": text,
                    "digest": bytes_digest(text.encode()),
                }
            ],
            self.bindings,
        )
        self.assertIsNone(unsupported["candidate"])
        self.assertEqual(analyze(unsupported, self.tools)["status"], "UNDETERMINED")

    def test_supported_rego_matches_native_witnesses(self):
        path = os.environ.get("KEDGESPEC_OPA") or shutil.which("opa")
        if not path:
            self.skipTest("pinned OPA required for native observation")
        imported = rego.read(BROWNFIELD / "policy.rego", self.bindings)
        observed = analyze(imported, self.tools, opa_binary=Path(path))
        expected = analyze(
            cedar.read(INCUMBENT / "existing.cedar", self.bindings), self.tools
        )
        self.assertEqual(observed["status"], "COMPARED_FINITE_DOMAIN")
        self.assertEqual(observed["cases"], 6)
        values = lambda report: [
            (item["kind"], item.get("action"), item.get("facts"))
            for item in report["findings"]
        ]
        self.assertEqual(values(observed), values(expected))

    def test_assessment_preserves_approval_and_marks_reported_modality_confusion(self):
        imported = cedar.read(INCUMBENT / "existing.cedar", self.bindings)
        inventory = read_document(BROWNFIELD / "inventory.json")
        inventory["rule_links"] = [
            {"intended": "prefer-local", "imported": "gateway-restart"}
        ]
        with TemporaryDirectory() as root:
            workspace = initialize(Path(root))
            providers = workspace.providers()
            intended = resolve(
                BROWNFIELD / "intended.yaml", providers=providers
            ).document
            intended["mandates"] = [
                rule
                for rule in intended["mandates"]
                if rule["id"] != "gateway-failover"
            ]
            intended["mandates"][0]["requirements"] = [
                {
                    "id": "review-approval",
                    "kind": "approval",
                    "payload": {
                        "approval_type": "change",
                        "authority": "ops-owner",
                        "binding": "exact_action",
                    },
                }
            ]
            report = assess(
                imported,
                self.tools,
                inventory=inventory,
                intended=intended,
                providers=providers,
            )
        flags = {
            finding["kind"]: finding["assurance"] for finding in report["findings"]
        }
        self.assertEqual(flags["MODALITY_CONFUSION"], "DECLARED_MAPPING_MISMATCH")
        self.assertEqual(flags["INCONSISTENT_DEPLOYMENT_REVISION"], "REPORTED_MISMATCH")
        self.assertEqual(flags["UNATTRIBUTABLE_DECISION"], "INCOMPLETE")
        self.assertEqual(report["reported_tool_approvals"][0]["mode"], "always")
        self.assertEqual(report["review_status"], "UNAPPROVED_REVIEW")
        self.assertEqual(
            report["migration"]["new_requirements"][0]["id"], "review-approval"
        )
        self.assertTrue(
            any(
                row["direction"] == "CONTRACTION"
                for row in report["migration"]["authority"]["witnesses"]
            )
        )
        self.assertIn("REVIEW_REQUIRED", render(report))

    def test_interchange_version_and_authority_are_explicit(self):
        packet = {
            "protocol": interchange.PROTOCOL,
            "kind": "governance",
            "schema_version": "0.2",
            "producer": "fixture",
            "record": resolve(BROWNFIELD / "intended.yaml").document,
        }
        self.assertEqual(interchange.inspect(packet)["authority"], "UNVERIFIED")
        self.assertEqual(
            interchange.inspect({**packet, "schema_version": "9.0"})["status"],
            "UNSUPPORTED",
        )
        with self.assertRaises(ValidationError):
            interchange.inspect({**packet, "record": {"version": "0.2"}})
        requirement = {
            "id": "approval",
            "kind": "approval",
            "payload": {
                "approval_type": "change",
                "authority": "owner",
                "binding": "exact_action",
            },
        }
        self.assertEqual(
            interchange.inspect(
                {**packet, "kind": "requirement", "record": requirement}
            )["status"],
            "VALID_RECORD",
        )

    def test_authoring_formatter_retains_editor_schema_reference(self):
        source = BROWNFIELD / "intended.yaml"
        self.assertTrue(
            format_source(source).startswith("# yaml-language-server: $schema=")
        )

    def test_sdk_observes_real_registered_tools_without_invoking_callbacks(self):
        try:
            version("openai-agents")
        except PackageNotFoundError:
            self.skipTest("install the agents-observe extra for the SDK observer")
        from agents import Agent, function_tool

        @function_tool(needs_approval=True)
        def restart() -> str:
            raise AssertionError("observation must never invoke a tool")

        def enabled(*args):
            raise AssertionError("observation must not resolve dynamic visibility")

        @function_tool(is_enabled=enabled)
        def failover() -> str:
            raise AssertionError("observation must never invoke a tool")

        agent = Agent(name="offline", tools=[restart, failover])
        base = {
            "principals": ["sre-agent"],
            "resources": ["instance-42"],
            "scopes": ["production"],
        }
        catalog = openai_agents.observe(
            agent,
            {
                "restart": {"action": "restart_instance", **base},
                "failover": {"action": "failover_zone", **base},
            },
            source_revision="offline-catalog",
        )
        self.assertEqual(catalog["tools"][0]["approval"]["mode"], "always")
        self.assertIsNone(catalog["tools"][1]["exposed"])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tools.json"
            import json

            path.write_text(json.dumps(catalog), encoding="utf-8")
            observed = harness.read(path)
        findings = analyze(
            cedar.read(INCUMBENT / "existing.cedar", self.bindings), observed
        )["findings"]
        self.assertEqual(
            {
                item["kind"]
                for item in findings
                if item["action"]["type"] == "failover_zone"
            },
            {"UNRESOLVED_TOOL_VISIBILITY"},
        )
