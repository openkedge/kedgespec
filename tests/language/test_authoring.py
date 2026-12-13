import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from kedgespec.cli import main
from kedgespec.compiler.planning import transition
from kedgespec.language import LOCK, SourceError, expression, format_source, resolve
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import ValidationError, read_document

HERE = Path(__file__).resolve().parents[2] / "examples" / "agent-controls-as-code"


class AuthoringTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.workspace = initialize(self.root, unit="fleet", execution=True)
        self.source = self.workspace.path("source")
        self.source.write_bytes((HERE / "governance.yaml").read_bytes())
        copytree(HERE / "modules", self.root / "modules")
        self.config = {
            "providers": self.workspace.providers(),
            "execution": self.workspace.execution(),
        }
        self.lock = self.root / LOCK

    def pin(self):
        result = resolve(self.source, update_lock=True, **self.config)
        write_json(self.lock, result.lock)
        return result

    def test_closed_typed_expression_frontend(self):
        self.assertEqual(
            expression(
                'action.type == "restart_instance" and not fact.safe',
                {"safe": "boolean"},
            )["op"],
            "and",
        )
        self.assertEqual(
            expression("fact.quantity in [1, 2]", {"quantity": "integer"})["args"][1][
                "type"
            ],
            "integer_set",
        )
        for invalid in (
            "unknown()",
            "fact.safe + 1",
            "fact.missing",
            "fact.safe == 3",
            "fact.safe.attr",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                expression(invalid, {"safe": "boolean"})

    def test_source_identity_mapping_and_deterministic_normalization(self):
        locked = self.pin()
        loaded = resolve(self.source, **self.config)
        self.assertEqual(locked.document, loaded.document)
        self.assertEqual(loaded.document["version"], "0.6")
        self.assertEqual(loaded.mapping["sre.urgent"]["module"], "sre")
        self.assertGreater(loaded.mapping["sre.urgent"]["line"], 1)
        self.assertIn(
            "when: fact.instance_unhealthy", loaded.mapping["sre.urgent"]["syntax"]
        )
        self.assertEqual(loaded.mapping["disruption"]["canonical"]["limit"], 5)
        self.source.write_text(format_source(self.source))
        formatted = resolve(self.source, **self.config)
        self.assertEqual(formatted.document, loaded.document)
        self.assertEqual(formatted.lock, locked.lock)

    def test_unlocked_path_cycles_and_delegation_fail_closed(self):
        with self.assertRaisesRegex(ValidationError, "missing dependency lock"):
            resolve(self.source, **self.config)
        raw = read_document(self.source)
        raw["imports"][0]["delegate"]["principals"] = ["incident"]
        write_json(self.source, raw)
        with self.assertRaisesRegex(SourceError, "explicit delegation"):
            self.pin()
        raw["imports"][0]["source"] = "../forbidden.yaml"
        write_json(self.source, raw)
        with self.assertRaisesRegex(SourceError, "escapes"):
            self.pin()
        raw = read_document(HERE / "governance.yaml")
        write_json(self.source, raw)
        module = self.root / "modules" / "autonomous-sre.yaml"
        child = read_document(module)
        child["imports"] = [
            {"as": "self-import", "source": "autonomous-sre.yaml", "version": "0.1.0"}
        ]
        write_json(module, child)
        with self.assertRaisesRegex(SourceError, "cyclic"):
            self.pin()

    def test_module_budget_identity_and_conflicting_versions(self):
        root = read_document(self.source)
        other = deepcopy(root["imports"][0])
        other["as"] = "secondary"
        root["imports"].append(other)
        write_json(self.source, root)
        merged = self.pin()
        self.assertEqual(len(merged.document["budgets"]), 1)
        self.assertEqual(len(merged.mapping["disruption"]["additional_loci"]), 1)
        other["inputs"]["limit"] = 6
        write_json(self.source, root)
        with self.assertRaisesRegex(SourceError, "shared budget identity"):
            self.pin()
        other["inputs"]["limit"] = 5
        other["version"] = "1.2.3"
        write_json(self.source, root)
        with self.assertRaisesRegex(SourceError, "requested version"):
            self.pin()

    def test_malformed_lock_is_rejected_during_source_validation(self):
        write_json(self.lock, [])
        with self.assertRaisesRegex(ValidationError, "must be a mapping"):
            resolve(self.source)

    def test_repinning_identical_module_semantics_requires_review(self):
        self.pin()
        plan = create(self.workspace)
        LocalApproval().approve(self.workspace, plan, plan["id"])
        self.assertEqual(apply(self.workspace, plan)["status"], "DEPLOYED")
        clean = create(self.workspace)
        self.assertEqual(clean["disposition"], "NO_CHANGES")
        module = self.root / "modules" / "autonomous-sre.yaml"
        module.write_text(module.read_text() + "\n# reviewed new dependency bytes\n")
        self.pin()
        changed = create(self.workspace)
        self.assertEqual(changed["compilation"], clean["compilation"])
        self.assertEqual(changed["disposition"], "UPDATE")
        self.assertEqual(apply(self.workspace, clean)["status"], "STALE_PLAN")

    def test_lock_blocks_changed_module_provider_and_approved_plan(self):
        self.pin()
        plan = create(self.workspace)
        LocalApproval().approve(self.workspace, plan, plan["id"])
        module = self.root / "modules" / "autonomous-sre.yaml"
        module.write_text(module.read_text() + "\n# changed dependency bytes\n")
        with self.assertRaisesRegex(ValidationError, "lock drift"):
            resolve(self.source, **self.config)
        self.pin()
        self.assertEqual(apply(self.workspace, plan)["status"], "STALE_PLAN")
        config = deepcopy(self.config)
        config["execution"]["audience"] = "another-audience"
        with self.assertRaisesRegex(ValidationError, "lock drift"):
            resolve(self.source, **config)

    def test_installed_command_flow_and_semantic_plan_witness(self):
        self.pin()
        base = [
            str(self.source),
            "--providers",
            str(self.workspace.path("providers")),
            "--execution",
            str(self.workspace.path("execution")),
        ]
        out = self.root / "out"
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.assertEqual(main(["compile", *base, "--out", str(out)]), 0)
            self.assertEqual(main(["validate", str(self.source)]), 0)
            self.assertEqual(main(["normalize", str(self.source)]), 0)
            self.assertEqual(main(["providers"]), 0)
        links = json.loads((out / "source.map.json").read_text())
        self.assertTrue(links["rules"]["sre.urgent"]["artifacts"])
        compatible = resolve(self.source, **self.config).document
        left, right = deepcopy(compatible), deepcopy(compatible)
        for doc in (left, right):
            doc["mandates"] = [doc["mandates"][0]]
            doc["mandates"][0]["selector"]["resources"] = ["instance-1"]
            doc["mandates"][0]["selector"]["principals"] = ["incident"]
        right["mandates"] = []
        plan = transition(left, right, self.config["providers"], finite=True)
        self.assertEqual(plan["authority"]["finite_comparison"]["status"], "ENUMERATED")
        self.assertTrue(
            any(
                row["direction"] == "CONTRACTION"
                for row in plan["authority"]["witnesses"]
            )
        )
