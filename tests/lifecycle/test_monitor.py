"""Read-only deployment diagnostics and private evidence lookup."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from kedgespec.cli import main
from kedgespec.lifecycle.monitor import monitor
from kedgespec.lifecycle.team import now_ms
from kedgespec.lifecycle.workspace import write_json


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.group = Mock()
        self.state = {
            "identity": "binding",
            "address": "test/slots/gateway",
            "pending": None,
        }
        self.group._stored.return_value = ("journal-head", self.state)
        self.group.journal.audit.return_value = {"active": True, "head": "journal-head"}
        self.group.verify.return_value = {"status": "IN_SYNC"}
        self.group.propose.return_value = {"disposition": "NO_CHANGES"}
        self.inventory = {
            "identity": "binding",
            "at_ms": now_ms(),
            "holds": ["retained-private"],
            "unknown": [{"id": "private-unknown", "since_ms": now_ms() - 3000}],
            "receipts": [],
            "duties": [{"id": "private-duty", "due_at_ms": now_ms() - 1000}],
        }

    def test_recovery_is_not_a_healthy_acknowledgement(self):
        self.state["pending"] = "pending-plan"
        self.group.verify.return_value = {
            "status": "RECOVERY_REQUIRED",
            "observed": {"writer": "EXACT", "diagnostic": "ACKNOWLEDGEMENT_CURRENT"},
        }
        self.group.propose.return_value = {"disposition": "RECOVERY_REQUIRED"}
        result = monitor(self.group, self.inventory, "operator")
        finding = result["findings"][0]
        self.assertEqual("RECOVERY_REQUIRED", finding["code"])
        self.assertIn("binding recover", finding["next"])
        self.assertIn("--proof", finding["next"])
        self.assertEqual("pending-plan", finding["plan"])
        self.assertEqual("journal-head", result["journal"])
        self.group.recover.assert_not_called()
        self.group.activate.assert_not_called()

    def test_private_evidence_is_bound_to_entry_and_inventory_snapshot(self):
        result = monitor(self.group, self.inventory, "operator")
        self.assertNotIn("private", json.dumps(result))
        findings = {f["code"]: f for f in result["findings"]}
        self.assertEqual(4, len(findings))
        self.assertGreaterEqual(findings["UNKNOWN_OUTCOME"]["age_ms"], 3000)
        self.assertEqual(
            findings["MISSED_DEADLINE"]["reference"],
            findings["PENDING_DUTY"]["reference"],
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "inventory.json"
            write_json(path, self.inventory)
            for code, item in [
                ("UNKNOWN_OUTCOME", "private-unknown"),
                ("MISSED_DEADLINE", "private-duty"),
                ("RETAINED_CAPACITY", "retained-private"),
            ]:
                row = findings[code]
                args = [
                    "team",
                    "evidence",
                    "--inventory",
                    str(path),
                    "--reference",
                    row["reference"],
                ]
                stdout = StringIO()
                with redirect_stdout(stdout):
                    self.assertEqual(0, main(args))
                expanded = json.loads(stdout.getvalue())
                self.assertEqual(item, expanded["id"])
                self.assertEqual(row["evidence"], expanded["evidence"])
                self.assertIn(row["reference"], row["next"])
            for attrs in (
                {"identity": "another-binding"},
                {"at_ms": self.inventory["at_ms"] + 1},
                {"holds": []},
            ):
                write_json(path, {**self.inventory, **attrs})
                with redirect_stderr(StringIO()):
                    self.assertEqual(2, main(args))

    def test_changing_head_and_expired_ack_are_separate_findings(self):
        self.group.journal.audit.side_effect = [
            {"active": True, "head": "journal-head"},
            {"active": True, "head": "moved"},
        ]
        self.group.verify.return_value = {
            "status": "DRIFT",
            "observed": {
                "writer": "UNVERIFIED",
                "gateway": "AWAITING_ACKNOWLEDGEMENT",
                "diagnostic": "ACKNOWLEDGEMENT_EXPIRED",
                "verified": False,
            },
        }
        result = monitor(
            self.group,
            {**self.inventory, "unknown": [], "holds": [], "duties": []},
            "oncall",
        )
        self.assertEqual(
            {"JOURNAL_CHANGED", "ACKNOWLEDGEMENT_EXPIRED", "ADOPTION_UNKNOWN"},
            {row["code"] for row in result["findings"]},
        )

    def test_superseded_intent_does_not_prompt_recovery(self):
        self.state["pending"] = "superseded"
        self.group.journal.audit.side_effect = [
            {"active": True, "head": "journal-head"},
            {"active": True, "head": "recovered"},
        ]
        self.group.verify.return_value = {
            "status": "JOURNAL_CHANGED",
            "observed": {"verified": False, "diagnostic": "JOURNAL_CHANGED"},
        }
        result = monitor(
            self.group,
            {**self.inventory, "unknown": [], "holds": [], "duties": []},
            "operator",
        )
        self.assertEqual(["JOURNAL_CHANGED"], [f["code"] for f in result["findings"]])
        self.assertNotIn("superseded", json.dumps(result))

    def test_invalid_collector_does_not_report_a_clean_workspace(self):
        for bad in (
            None,
            [],
            {**self.inventory, "duties": [{}]},
            {**self.inventory, "holds": [None]},
        ):
            with self.subTest(bad=bad):
                report = monitor(self.group, bad, "oncall")
                self.assertEqual(
                    "RUNTIME_INVENTORY_UNKNOWN", report["findings"][0]["code"]
                )
