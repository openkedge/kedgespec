"""Gateway faults use a protocol double. The separate replay exercises SQL."""

import json
import runpy
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from kedgespec.cli import main
from kedgespec.lifecycle.bindings import GatewayGroup
from kedgespec.lifecycle.external import PROFILE
from kedgespec.lifecycle.journal import SQLiteJournal
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.review import workspace_review
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.serialization import ValidationError, digest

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

    def command(self, *args, expected=0):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(expected, main(list(map(str, args))), stderr.getvalue())
        return stdout.getvalue()

    def test_offline_gateway_review_and_live_revalidation(self):
        summary, _ = workspace_review(self.root, self.root)
        saved = self.root / "plan.json"
        review = self.root / "review.json"
        write_json(review, summary)
        plan = self.group().propose()
        write_json(saved, plan)
        display = self.command("show", saved)
        for field in (
            "ADOPT",
            plan["id"],
            plan["address"],
            "EXACT",
            "ACKNOWLEDGEMENT_CURRENT",
        ):
            self.assertIn(field, display)
        self.assertEqual(
            plan, json.loads(self.command("show", saved, "--format", "json"))
        )
        args = ("review", "--against", review, "--plan", saved)
        self.assertEqual([], json.loads(self.command(*args))["changed"])
        self.assertEqual(["query"], self.traffic)
        self.assertFalse(self.journal.history())
        self.change(owner="new-owner")
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            self.group().activate(plan)
        write_json(saved, self.group().propose())
        self.assertEqual(
            ["workspace"], json.loads(self.command(*args, expected=3))["changed"]
        )

    def test_saved_create_update_and_clean_plans_preserve_disposition(self):
        original = self.remote
        saved = self.root / "plan.json"

        def check(action):
            plan = self.group().propose()
            write_json(saved, plan)
            self.assertIn(action, self.command("show", saved))
            review = self.root / "summary.json"
            write_json(review, workspace_review(self.root, self.root)[0])
            report = json.loads(
                self.command("review", "--against", review, "--plan", saved)
            )
            self.assertEqual(report["disposition"], action)
            self.assertEqual(report["changed"], [])

        self.remote = {"installation": None, "acknowledgement": None}
        check("CREATE")
        self.remote = original
        self.adopt()
        check("NO_CHANGES")
        self.work, self.signed, _, self.writer = fixture(self.root, inputs, 2)
        check("UPDATE")

    def test_protected_review_compares_the_verified_gateway_predecessor(self):
        self.adopt()
        saved = self.root / "plan.json"
        review = self.root / "summary.json"
        args = ("review", "--against", review, "--plan", saved, "--check-deployed-base")
        write_json(review, workspace_review(self.root, self.root)[0])
        write_json(saved, self.group().propose())
        self.assertEqual(json.loads(self.command(*args))["baseline"]["status"], "MATCH")
        self.work, self.signed, _, self.writer = fixture(self.root, inputs, 2)
        write_json(review, workspace_review(self.root, self.root)[0])
        write_json(saved, self.group().propose())
        report = json.loads(self.command(*args, expected=3))
        self.assertEqual(report["changed"], [])
        self.assertIn("compilation", report["baseline"]["changed"])
        self.assertEqual(report["baseline"]["status"], "DIFFERENT")
        self.assertEqual(set(self.traffic), {"query"})

    def test_offline_review_blocks_unavailable_or_inconsistent_adoption(self):
        review, saved = self.root / "review.json", self.root / "plan.json"
        summary, _ = workspace_review(self.root, self.root)
        write_json(review, summary)
        self.clock = 60100
        blocked = self.group().propose()
        write_json(saved, blocked)
        self.assertIn("ACKNOWLEDGEMENT_EXPIRED", self.command("show", saved))
        args = ("review", "--against", review, "--plan", saved)
        self.assertEqual(
            "BLOCKED", json.loads(self.command(*args, expected=3))["disposition"]
        )
        edited = {**blocked, "disposition": "ADOPT", "reason": None}
        for value in (
            edited,
            {**edited, "id": digest({k: v for k, v in edited.items() if k != "id"})},
        ):
            write_json(saved, value)
            self.command("show", saved, expected=2)
            self.command(*args, expected=2)
        self.change(
            targets={
                "cedar": "wrong",
                "harness": self.work.config["targets"]["harness"],
            }
        )
        summary, report = workspace_review(self.root, self.root)
        self.assertEqual(1, summary["gaps"])
        self.assertEqual("TARGET_MISMATCH", report["coverage"]["unresolved"][0]["code"])

    def test_adopt_only_cannot_create_or_change_a_gateway(self):
        group = self.group()
        existing = self.remote
        self.remote = {"installation": None, "acknowledgement": None}
        self.assertEqual(group.propose()["disposition"], "CREATE")
        blocked = group.propose(adopt_only=True)
        self.assertEqual("BLOCKED", blocked["disposition"])
        self.assertIn("installation", blocked["adoption"]["differences"])
        with self.assertRaises(ValidationError):
            group.activate(blocked)
        self.remote = existing
        plan = group.propose(adopt_only=True)
        self.assertEqual("ADOPT", plan["disposition"])
        self.assertNotEqual(plan["id"], group.propose()["id"])
        self.remote = {"installation": None, "acknowledgement": None}
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            group.activate(plan)
        self.assertEqual([], self.journal.history())
        self.remote = existing
        self.assertEqual(1, group.activate(plan)["generation"])
        self.assertEqual("NO_CHANGES", group.propose(adopt_only=True)["disposition"])
        self.work, self.signed, _, self.writer = fixture(self.root, inputs, 2)
        blocked = self.group().propose(adopt_only=True)
        self.assertEqual("BLOCKED", blocked["disposition"])
        self.assertIn("policy", blocked["adoption"]["differences"])
        self.assertEqual("UPDATE", self.group().propose()["disposition"])
        self.assertEqual({"query"}, set(self.traffic))

    def test_review_import_to_binding_cli(self):
        from kedgespec.importers import cedar, harness

        config = self.work.execution()
        bindings = {
            "version": "0.3",
            "revision": "imported",
            "principals": [
                {"entity_type": "User", "id": "agent", "bind": config["principal"]}
            ],
            "resources": [
                {"entity_type": "Slot", "id": "slot", "bind": config["resource"]["id"]}
            ],
            "actions": [
                {
                    "entity_type": "Action",
                    "id": "reserve",
                    "bind": config["action"]["id"],
                    "scope": config["scope"],
                }
            ],
            "facts": {"available": "capacity_available"},
        }
        source = self.root / "existing.cedar"
        source.write_text(
            '@id("reserve") permit(principal == User::"agent", action == Action::"reserve", resource == Slot::"slot") when { context.available };'
        )
        tools = self.root / "tools.json"
        write_json(
            tools,
            {
                "version": "0.3",
                "expectation": "unspecified",
                "tools": [
                    {
                        "id": "reserve",
                        "action": config["action"]["id"],
                        "principals": [config["principal"]],
                        "resources": [config["resource"]["id"]],
                        "scopes": [config["scope"]],
                        "exposed": True,
                    }
                ],
            },
        )
        policy = self.root / "policy-import.json"
        catalog = self.root / "catalog-import.json"
        write_json(policy, cedar.read(source, bindings))
        write_json(catalog, harness.read(tools))
        report = json.loads(
            self.command(
                "analyze",
                policy,
                catalog,
                "--intended",
                self.work.path("source"),
                "--providers",
                self.work.path("providers"),
            )
        )
        assessment = self.root / "assessment.json"
        write_json(assessment, report)
        saved = self.root / "adopt.json"
        args = [
            "--workspace",
            self.root,
            "--control",
            "unused",
            "--observer",
            "unused",
            "--journal",
            self.journal.path,
            "--signed",
            self.root / "signed.json",
            "--assessment",
            assessment,
        ]
        with (
            patch("kedgespec.lifecycle.binding_cli.transport", return_value=self.send),
            patch(
                "kedgespec.lifecycle.binding_cli.observer",
                return_value=self.group().reader,
            ),
            patch(
                "kedgespec.lifecycle.bindings.time_ns",
                return_value=self.clock * 1000000,
            ),
        ):
            plan = json.loads(
                self.command(
                    "binding",
                    "plan",
                    *args,
                    "--adopt-only",
                    "--out",
                    saved,
                    "--detailed-exitcode",
                    expected=2,
                )
            )
            self.assertEqual("ADOPT", plan["disposition"])
            self.assertIn(digest(report), self.command("show", saved))
            self.assertIn(
                "delegate-reservation",
                plan["adoption"]["assessment"]["unresolved_rules"],
            )
            for incompatible in (
                {**report, "status": "UNDETERMINED"},
                {
                    **report,
                    "migration": {
                        **report["migration"],
                        "provider_config_digest": digest("wrong"),
                    },
                },
                {**report, "migration": {**report["migration"], "after": {}}},
                {
                    **report,
                    "assessment": {
                        **report["assessment"],
                        "scope_assumptions": {
                            **report["assessment"]["scope_assumptions"],
                            "mapped_resources": ["other"],
                        },
                    },
                },
                None,
            ):
                write_json(assessment, incompatible)
                self.command(
                    "binding",
                    "plan",
                    *args,
                    "--adopt-only",
                    "--detailed-exitcode",
                    expected=1,
                )
            write_json(assessment, report)
            self.command("binding", "plan", *args, "--detailed-exitcode", expected=1)

            self.assertNotIn("context.available", saved.read_text())
            apply = [
                "binding",
                "apply",
                saved,
                *args,
                "--operator",
                "ops",
                "--plan-id",
                plan["id"],
            ]
            write_json(assessment, {**report, "cases": 99})
            self.command(*apply, expected=2)
            self.assertEqual([], self.journal.history())
            write_json(assessment, report)
            self.assertEqual(1, json.loads(self.command(*apply))["generation"])
        self.assertEqual({"query"}, set(self.traffic))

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

    def test_concurrent_intent_cannot_pass_as_a_clean_observation(self):
        self.adopt()
        group = self.group()
        clean = group.propose()
        self.assertEqual(clean["disposition"], "NO_CHANGES")
        reader = group.reader

        def race(*args):
            other = SQLiteJournal(self.journal.path)
            latest = other.history()[-1]
            state = latest["state"]
            if state["pending"]:
                other.append(latest["id"], "PARTIAL", state)
            else:
                other.append(
                    latest["id"], "INTENT", {**state, "pending": digest("next")}
                )
            return reader(*args)

        group.reader = race
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            group.activate(clean)
        self.assertEqual("JOURNAL_CHANGED", group.verify()["status"])
        self.assertEqual("RECOVERY_REQUIRED", self.group().propose()["disposition"])

    def test_sealed_journal_retains_audit_history_but_cannot_report_a_clean_plan(self):
        self.adopt()
        group = self.group()
        clean = group.propose()
        self.journal.seal(clean["journal"], "team-instance")
        with self.assertRaisesRegex(ValidationError, "sealed"):
            group.activate(clean)
        with self.assertRaisesRegex(ValidationError, "sealed"):
            self.group().propose()
        self.assertEqual(self.journal.history()[-1]["id"], clean["journal"])

    def test_input_change_during_observation_stops_before_intent(self):
        group = self.group()
        plan = group.propose()
        reader = group.reader

        def edit(*args):
            source = self.work.path("source")
            write_json(source, {**json.loads(source.read_bytes()), "revision": "next"})
            return reader(*args)

        group.reader = edit
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            group.activate(plan)
        self.assertFalse(self.journal.history())
        self.assertEqual({"query"}, set(self.traffic))

    def test_workspace_change_during_approval_stops_before_intent(self):
        group = self.group()
        plan = group.propose()

        def approve(work, proposal):
            self.change(owner="successor")
            return {"plan": proposal["id"]}

        group.approval = approve
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            group.activate(plan)
        self.assertFalse(self.journal.history())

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
