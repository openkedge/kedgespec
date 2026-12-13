"""Gateway faults use a protocol double. The separate replay exercises SQL."""

import json
import runpy
import tempfile
import unittest
from pathlib import Path

from kedgespec.lifecycle.bindings import GatewayGroup
from kedgespec.lifecycle.external import PROFILE
from kedgespec.lifecycle.journal import SQLiteJournal
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.serialization import ValidationError

ROOT = Path(__file__).resolve().parents[2] / "qualification/m22d"
inputs = runpy.run_path(str(ROOT / "run.py"))["inputs"]
fixture = runpy.run_path(str(ROOT / "gateway.py"))["fixture"]


class BindingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.work, self.signed, self.remote, self.writer = fixture(self.root, inputs)
        self.clock = 101
        self.journal = SQLiteJournal(self.root / "journal")
        self.traffic = []

    def send(self, request):
        self.traffic.append(request["operation"])
        if request["operation"] != "query":
            raise AssertionError("metadata change wrote to provider")
        return {
            "request_id": request["request_id"],
            "profile": PROFILE,
            "operation": "snapshot",
            **self.remote,
        }

    def group(self, **options):
        return GatewayGroup(
            self.work,
            self.journal,
            self.send,
            lambda *_: {
                "request": self.writer,
                "status": "installed",
                "target_time_ms": 1,
            },
            signed=self.signed,
            clock=lambda: self.clock,
            approval=lambda w, p: {"plan": p["id"]},
            **options,
        )

    def change(self, **kw):
        write_json(self.root / "workspace.yaml", {**self.work.config, **kw})
        self.work = Workspace.load(self.root)

    def adopt(self):
        group = self.group()
        plan = group.propose()
        self.assertEqual("ADOPT", plan["disposition"])
        self.assertNotIn("signature", json.dumps(plan))
        self.assertEqual("DEPLOYED", group.activate(plan)["status"])
        self.signed = None
        self.assertEqual("NO_CHANGES", self.group().propose()["disposition"])
        return plan

    def test_single_owner_and_no_silent_deletion(self):
        plan = self.adopt()
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            self.group().activate(plan)
        with self.assertRaisesRegex(ValidationError, "external"):
            create(self.work)
        self.change(unit="other")
        with self.assertRaisesRegex(ValidationError, "owns"):
            self.group().propose()
        data = self.work.config.copy()
        del data["binding"]
        write_json(self.root / "workspace.yaml", data)
        with self.assertRaises(ValidationError):
            Workspace.load(self.root)
        self.assertEqual(2, len(self.journal.history()))

    def test_reviewed_move_and_handoff(self):
        plan = self.adopt()
        self.change(
            binding={**self.work.config["binding"], "address": "test/reservation/new"}
        )
        self.assertEqual("BLOCKED", self.group().propose()["disposition"])
        move = self.group(move_from=plan["address"])
        self.assertEqual(2, move.activate(move.propose())["generation"])
        self.change(owner="other")
        with self.assertRaises(ValidationError):
            self.group().propose()
        handoff = self.group(
            handoff={
                "from": "ops",
                "to": "other",
                "holds": "retain",
                "receipts": "retain",
                "duties": "retain",
                "protections": "retain",
            }
        )
        self.assertEqual(3, handoff.activate(handoff.propose())["generation"])
        self.assertEqual({"query"}, set(self.traffic))
        self.assertEqual(
            {plan["identity"]}, {r["state"]["identity"] for r in self.journal.history()}
        )

    def test_stale_ack_and_unverified_writer(self):
        self.adopt()
        self.clock = 60100
        group = self.group()
        self.assertEqual("BLOCKED", group.propose()["disposition"])
        self.assertEqual(
            "ACKNOWLEDGEMENT_EXPIRED", group.verify()["observed"]["diagnostic"]
        )
        self.clock = 150
        self.writer["id"] = "f" * 64
        self.assertEqual("UNVERIFIED", group.verify()["observed"]["writer"])
        self.assertEqual("BLOCKED", group.propose()["disposition"])
        self.remote = {"installation": None, "acknowledgement": None}
        self.assertEqual("DRIFT", group.verify()["status"])
        self.assertEqual("BLOCKED", group.propose()["disposition"])

    def test_unreviewed_changed_head_cannot_activate(self):
        group = self.group()
        plan = group.propose()
        self.remote["acknowledgement"] = None
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            group.activate(plan)
        self.assertEqual([], self.journal.history())

    def test_pending_after_loss_does_not_reissue(self):
        self.adopt()
        self.work, self.signed, updated, self.writer = fixture(self.root, inputs, 2)
        group = self.group()
        plan = group.propose()
        self.assertEqual("UPDATE", plan["disposition"])

        def send(request):
            if request["operation"] == "query":
                return self.send(request)
            kind = json.loads(request["record"])["kind"]
            self.traffic.append(kind)
            if kind == "install":
                self.remote = updated
                raise TimeoutError
            from kedgespec.adapters.kedgeflow import wire_digest

            return {
                "request_id": request["request_id"],
                "profile": PROFILE,
                "operation": "applied",
                "kind": kind,
                "record": request["record"],
                "digest": wire_digest(
                    "enforcement-record", json.loads(request["record"])
                ),
            }

        group.send = send
        self.assertEqual("RECOVERY_REQUIRED", group.activate(plan)["status"])
        self.clock = 60100
        self.assertEqual("RECOVERY_REQUIRED", self.group().recover()["status"])
        self.assertEqual("RECOVERY_REQUIRED", self.group().propose()["disposition"])
        self.clock = 150
        self.assertEqual(2, self.group().recover()["generation"])
        self.assertEqual("NO_RECOVERY_NEEDED", self.group().recover()["status"])
        self.assertEqual(1, self.traffic.count("install"))
