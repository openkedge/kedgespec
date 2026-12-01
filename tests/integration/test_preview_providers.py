import json
import os
import runpy
import shutil
import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kedgespec.adapters.langgraph import build_graph
from kedgespec.adapters.opa import MANIFEST, NativeOPA, qualify
from kedgespec.case import Case, Observation, Proposal, Snapshot
from kedgespec.evaluation import evaluate
from kedgespec.execution.evidence import attest
from kedgespec.nir import load_governance
from kedgespec.provider_kit import conformance
from kedgespec.serialization import ValidationError

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def native_available(test, available, reason):
    if available:
        return
    if os.getenv("KEDGESPEC_REQUIRE_NATIVE") == "1":
        test.fail(reason)
    test.skipTest(reason)


def policy():
    any_action = {
        "principals": ["*"],
        "actions": ["*"],
        "resources": ["*"],
        "scopes": ["*"],
    }
    lit = lambda value: {"op": "literal", "type": "boolean", "value": value}
    fact = lambda name: {"op": "fact", "name": name}
    return {
        "version": "0.2",
        "revision": "opa-conformance",
        "facts": {"healthy": "boolean", "locked": "boolean"},
        "mandates": [
            {
                "id": "restart",
                "modality": "MAY",
                "selector": {
                    **any_action,
                    "actions": ["restart_instance"],
                    "principals": ["sre"],
                },
                "when": {"op": "or", "args": [fact("healthy"), lit(False)]},
            },
        ],
        "hard_policies": [
            {
                "id": "protect",
                "modality": "MUST_NOT",
                "selector": any_action,
                "condition": {"op": "and", "args": [fact("locked"), lit(True)]},
            }
        ],
        "tenets": [
            {
                "id": "prefer-fast",
                "modality": "SHOULD",
                "prefer": fact("healthy"),
                "over": {"op": "not", "arg": fact("healthy")},
            }
        ],
        "obligations": [],
    }


class NativePreview(unittest.TestCase):
    def test_missing_conformance_scenarios_are_unqualified(self):
        report = conformance(MANIFEST, {"default_deny": lambda: True})
        self.assertEqual(report["status"], "UNQUALIFIED")
        self.assertIn("SKIPPED", {row["status"] for row in report["results"]})

    def test_opa_rejects_malformed_native_decisions(self):
        action = {"principal": "sre", "type": "restart_instance", "resource": "host", "scope": "fleet"}
        proposal = Proposal(action, Snapshot(
            "shape-case", datetime(2026, 11, 30, 12, tzinfo=UTC), ()
        ))
        with patch.object(NativeOPA, "_run", return_value="Version: 1.23.0"):
            engine = NativeOPA(Path("opaque-provider"))
        source = policy()
        projection = engine.compile(source)
        for payload in (
            {"verdict": "AUTHORIZED_AT_SNAPSHOT", "rules": {"restart": True}},
            {"verdict": "AUTHORIZED_AT_SNAPSHOT", "rules": ["restart", "restart"]},
            {"verdict": "AUTHORIZED_AT_SNAPSHOT", "rules": ["restart"], "receipt": "invalid"},
        ):
            encoded = json.dumps({"result": [{"expressions": [{"value": payload}]}]})
            with self.subTest(payload=payload), patch.object(engine, "_run", return_value=encoded):
                with self.assertRaisesRegex(ValidationError, "malformed decision"):
                    engine.authorize(projection, proposal, source)

    def test_opa_differential_and_real_failure_behavior(self):
        location = os.getenv("KEDGESPEC_OPA") or shutil.which("opa")
        native_available(self, location, "OPA 1.23.0 is missing")
        engine = NativeOPA(Path(location))
        stamp = datetime(2026, 11, 30, 12, tzinfo=UTC)

        def proposal(
            principal="sre", kind="restart_instance", healthy=True, locked=False
        ):
            return Proposal(
                {
                    "principal": principal,
                    "type": kind,
                    "resource": "host",
                    "scope": "fleet",
                },
                Snapshot(
                    "native-case",
                    stamp,
                    tuple(
                        Observation(name, name, value)
                        for name, value in (("healthy", healthy), ("locked", locked))
                        if value is not None
                    ),
                ),
            )

        source = policy()
        cases = {
            "default_deny": proposal(kind="delete"),
            "prohibition": proposal(locked=True),
            "selector": proposal(principal="other"),
            "predicate": proposal(),
            "missing_evidence": proposal(locked=None),
        }
        report = qualify(engine, source, cases)
        self.assertEqual(
            report["status"], "QUALIFIED_FOR_TESTED_PROFILE", report["results"]
        )
        projection = engine.prepare(engine.compile(source))
        spec = load_governance(source)
        for healthy in (None, False, True):
            for locked in (None, False, True):
                action = proposal(healthy=healthy, locked=locked)
                expected = next(
                    j.verdict
                    for j in evaluate(spec, Case(action, version="0.2"))
                    if j.type == "authorization"
                )
                self.assertEqual(
                    engine.authorize(projection, action, source)["verdict"], expected
                )
        unsupported = deepcopy(source)
        unsupported["mandates"][0]["requirements"] = [
            {
                "id": "b",
                "kind": "reservation",
                "payload": {
                    "budget": "shared",
                    "unit": "item",
                    "quantity": {"op": "literal", "type": "integer", "value": 1},
                    "scope": "action_resource",
                },
            }
        ]
        with self.assertRaisesRegex(ValidationError, "unsupported"):
            engine.prepare(engine.compile(unsupported))

    def test_langgraph_uses_real_nodes_and_independent_protected_admission(self):
        from importlib.util import find_spec

        native_available(self, find_spec("langgraph"), "LangGraph 1.2.24 is missing")
        with TemporaryDirectory() as temp:
            fleet = runpy.run_path(str(EXAMPLES / "multi-agent-governance/demo.py"))[
                "Fleet"
            ](Path(temp))
            operation = fleet.operation("incident", 1)
            client = fleet.operation("incident", 4)
            records = []

            def evidence(op):
                now = fleet.clock.now()
                return (
                    attest(
                        op,
                        "health",
                        fleet.issuer,
                        value=True,
                        observed_at=now,
                        expires_at=now + timedelta(seconds=60),
                    ),
                )

            graph = build_graph(
                fleet.runtime,
                {
                    "urgent": (operation[0], fleet.snapshot(operation[0])),
                    "smaller": (client[0], fleet.snapshot(client[0], local=False)),
                },
                credential=operation[2],
                evidence_for=evidence,
                publish=records.append,
            )
            result = graph.invoke({"choice": "urgent"})
            self.assertEqual(result["result"]["status"], "COMMITTED")
            self.assertTrue(result["obligations"])
            self.assertTrue(result["discovery"]["mandates"])
            self.assertTrue(result["preference"]["judgments"])
            self.assertTrue(result["requirements"]["outstanding_requirements"])
            self.assertTrue(records)
            refused = graph.invoke({"choice": "smaller"})
            self.assertEqual(refused["result"]["code"], "CAPACITY_EXHAUSTED")
            self.assertEqual(
                fleet.runtime.target.resource("instance-4")["restart_count"], 0
            )
