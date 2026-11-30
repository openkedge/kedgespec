import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.case import load_case
from kedgespec.evaluation import evaluate
from kedgespec.expressions import UNKNOWN, parse_expression
from kedgespec.judgments import JudgmentType, Verdict
from kedgespec.nir import load_governance
from kedgespec.providers import Capability, check_coverage, load_manifest
from kedgespec.serialization import ValidationError, read_document

ROOT = Path(__file__).resolve().parents[2] / "examples" / "autonomous-sre"


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.raw = read_document(ROOT / "governance.yaml")
        self.raw_case = read_document(ROOT / "restart.yaml")

    def evaluate(self, case=None, spec=None):
        return evaluate(
            load_governance(spec or self.raw), load_case(case or self.raw_case)
        )

    def test_strict_source_loading(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.yaml"
            for invalid in (
                "a: 1\na: 2",
                "1: value",
                "a: &x [*x]",
                "a: .inf",
                "a: !!timestamp 2024-01-01",
                "a: first\n---\na: second",
            ):
                with self.subTest(source=invalid), self.assertRaises(ValidationError):
                    path.write_text(invalid, encoding="utf-8")
                    read_document(path)
            path.write_text(
                "on: true\ndate: 2026-11-29T16:00:00Z\nscientific: 1e-6",
                encoding="utf-8",
            )
            self.assertEqual(
                {"on": True, "date": "2026-11-29T16:00:00Z", "scientific": 1e-6},
                read_document(path),
            )

    def test_static_rejection_of_invalid_mandatory_semantics(self):
        for invalid in (
            {"op": "eval", "value": "anything"},
            {"op": "fact", "name": "unknown-fact"},
            {"op": "literal", "type": "string", "value": "true"},
            {"op": "literal", "type": "number", "value": True},
            {
                "op": "eq",
                "args": [
                    {"op": "action", "field": "type"},
                    {"op": "literal", "type": "string", "value": "restart_instance"},
                ],
            },
            {
                "op": "in",
                "args": [
                    {"op": "resource", "field": "id"},
                    {"op": "literal", "type": "string_set", "value": ["instance-42"]},
                ],
            },
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                raw = deepcopy(self.raw)
                raw["hard_policies"][0]["condition"] = invalid
                load_governance(raw)

    def test_duplicate_rule_ids_rejected(self):
        self.raw["tenets"][0]["id"] = self.raw["obligations"][0]["id"]
        with self.assertRaisesRegex(ValidationError, "duplicate rule ID"):
            load_governance(self.raw)

    def test_action_resource_and_set_expressions(self):
        literal = lambda kind, value: {"op": "literal", "type": kind, "value": value}
        expression = parse_expression(
            {
                "op": "and",
                "args": [
                    {
                        "op": "in",
                        "args": [
                            {"op": "resource", "field": "id"},
                            literal("resource_id_set", ["instance-42"]),
                        ],
                    },
                    {
                        "op": "eq",
                        "args": [
                            literal("number_set", [1, 2]),
                            literal("number_set", [2, 1]),
                        ],
                    },
                    {
                        "op": "ne",
                        "args": [
                            {"op": "action", "field": "principal"},
                            literal("string", "other"),
                        ],
                    },
                    {"op": "ge", "args": [literal("number", 5), literal("number", 3)]},
                    {"op": "gt", "args": [literal("number", 3), literal("number", 2)]},
                    {"op": "lt", "args": [literal("number", 3), literal("number", 4)]},
                ],
            },
            {},
        )
        self.assertIs(
            expression.evaluate(lambda _: UNKNOWN, self.raw_case["action"]), True
        )

    def test_kleene_truth_masks_unknown_only_when_decisive(self):
        known = lambda value: {"op": "literal", "type": "boolean", "value": value}
        missing = {"op": "fact", "name": "absent"}
        cases = [
            ({"op": "and", "args": [missing, known(False)]}, False),
            ({"op": "and", "args": [missing, known(True)]}, UNKNOWN),
            ({"op": "or", "args": [missing, known(True)]}, True),
            ({"op": "or", "args": [missing, known(False)]}, UNKNOWN),
            ({"op": "not", "arg": missing}, UNKNOWN),
        ]
        for tree, expected in cases:
            expression = parse_expression(tree, {"absent": "boolean"})
            self.assertIs(
                expected,
                expression.evaluate(lambda _: UNKNOWN, self.raw_case["action"]),
            )

    def test_invalid_observations_and_outstanding_requirements(self):
        for record, reason in (
            (
                {"id": "disagree", "fact": "instance_unhealthy", "value": False},
                "INCONSISTENT_OBSERVATIONS",
            ),
            (
                {"id": "bad-type", "fact": "instance_unhealthy", "value": "unhealthy"},
                "INVALID_OBSERVATION_TYPE",
            ),
            (
                {"id": "health-42", "fact": "instance_unhealthy", "value": True},
                "DUPLICATE_EVIDENCE_ID",
            ),
            ({"id": "new", "fact": "undeclared", "value": True}, "UNDECLARED_FACT"),
        ):
            with self.subTest(reason=reason):
                case = deepcopy(self.raw_case)
                case["snapshot"]["observations"].append(record)
                evidence, _, requirements, feasibility = self.evaluate(case)
                self.assertIn(reason, {item.code for item in evidence.diagnostics})
                self.assertIs(feasibility.verdict, Verdict.INVALID)
                self.assertIs(requirements.verdict, Verdict.REQUIREMENTS_OUTSTANDING)

    def test_requirements_survive_an_infeasible_verdict(self):
        for item in self.raw_case["snapshot"]["observations"]:
            if item["fact"] == "projected_concurrent_disruptions":
                item["value"] = 6
        decision = self.evaluate()[-1]
        self.assertEqual(Verdict.INFEASIBLE, decision.verdict)
        self.assertEqual(
            {"reservation", "fresh_evidence"},
            {item.kind for item in decision.outstanding_requirements},
        )

    def test_preferences_with_exceptions_conflict_and_unknown(self):
        case = deepcopy(self.raw_case)
        case["alternative"] = {
            "action": {**case["action"], "type": "failover_zone", "resource": "zone-a"}
        }
        observed = {item["fact"]: item for item in case["snapshot"]["observations"]}

        def verdict():
            return next(
                item
                for item in self.evaluate(case)
                if item.type is JudgmentType.PREFERENCE
            )

        self.assertIs(verdict().verdict, Verdict.LEFT_PREFERRED)
        observed["incident_active"]["value"] = True
        conflict = verdict()
        self.assertIs(conflict.verdict, Verdict.CONFLICT)
        self.assertEqual(
            {"FAVORS_LEFT", "FAVORS_RIGHT"},
            {item.code for item in conflict.diagnostics},
        )
        observed["local_remediation_unavailable"]["value"] = True
        self.assertIs(verdict().verdict, Verdict.RIGHT_PREFERRED)
        case["snapshot"]["observations"].remove(
            observed["local_remediation_unavailable"]
        )
        self.assertIs(verdict().verdict, Verdict.UNDETERMINED)

    def test_pair_with_distinct_snapshots_and_evidence(self):
        case = deepcopy(self.raw_case)
        case["alternative"] = {
            "action": {**case["action"], "type": "failover_zone", "resource": "zone-a"},
            "snapshot": {**deepcopy(case["snapshot"]), "id": "alternative"},
        }
        alternative_snapshot = case["alternative"]["snapshot"]
        for record in alternative_snapshot["observations"]:
            if record["fact"] == "incident_active":
                record["value"] = True
        preference = self.evaluate(case)[-1]
        self.assertIs(preference.verdict, Verdict.CONFLICT)
        self.assertEqual(
            {"obs-42", "alternative"},
            {item.source for item in preference.evidence_references},
        )
        self.assertEqual(len(preference.dependencies), 2)

    def test_invalid_trace_reference(self):
        case = {
            "trace": {
                "id": "history",
                "at": "2026-11-29T16:10:00Z",
                "completed": True,
                "events": [],
                "fulfillments": [
                    {
                        "id": "entry",
                        "at": "2026-11-29T16:09:00Z",
                        "trigger": "missing",
                        "subject": "sre-agent",
                        "outcome": "instance_health_verified",
                    }
                ],
            }
        }
        evidence, obligation = self.evaluate(case)
        self.assertIs(evidence.verdict, Verdict.INVALID)
        self.assertIs(obligation.verdict, Verdict.INVALID)
        case["trace"]["fulfillments"].clear()
        self.assertIs(self.evaluate(case)[-1].verdict, Verdict.NO_DUTIES)

    def test_provider_dependency_cycles_and_external_leaf(self):
        def support(*deps):
            return {"assumptions": [], "dependencies": list(deps), "limitations": []}

        primary = load_manifest(
            {
                "version": "0.1",
                "id": "primary",
                "implementation_version": "1",
                "capabilities": {
                    "stateless_authorization": support("evidence_validation"),
                    "evidence_validation": support("stateless_authorization"),
                },
            }
        )
        leaf = load_manifest(
            {
                "version": "0.1",
                "id": "leaf",
                "implementation_version": "1",
                "capabilities": {"evidence_validation": support()},
            }
        )
        required = [Capability.STATELESS_AUTHORIZATION]
        self.assertEqual(tuple(required), check_coverage(required, [primary]).missing)
        self.assertEqual((), check_coverage(required, [primary, leaf]).missing)

    def test_cli_end_to_end(self):
        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "kedgespec", *args],
                text=True,
                capture_output=True,
                check=False,
            )

        governance = ROOT / "governance.yaml"
        case = ROOT / "restart.yaml"
        validation = cli("validate", governance)
        self.assertEqual(0, validation.returncode, validation.stderr)
        normalization = cli("normalize", governance)
        self.assertEqual(0, normalization.returncode, normalization.stderr)
        self.assertEqual(normalization.stdout, cli("normalize", governance).stdout)
        evaluation = cli("evaluate", governance, case)
        self.assertEqual(0, evaluation.returncode, evaluation.stderr)
        report = json.loads(evaluation.stdout)
        with TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            output.write_text(evaluation.stdout, encoding="utf-8")
            explanation = cli("explain", output, "--id", report["judgments"][-1]["id"])
            self.assertEqual(0, explanation.returncode, explanation.stderr)
            self.assertIn("FEASIBLE_AT_SNAPSHOT", explanation.stdout)
            self.assertIn("Rule disruption-budget", explanation.stdout)
            self.assertIn("Evidence obs-42/budget-42", explanation.stdout)
            self.assertIn("Depends on ", explanation.stdout)
            report["judgments"][-1]["governance"]["revision"] = "tampered"
            output.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(2, cli("explain", output).returncode)
        self.assertEqual(2, cli("compile", governance).returncode)
