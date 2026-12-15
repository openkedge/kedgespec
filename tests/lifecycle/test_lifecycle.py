import json
import subprocess
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kedgespec.case import load_case
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.groups import LocalGroup
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.providers import LocalProvider, inspect
from kedgespec.lifecycle.records import verify_record
from kedgespec.lifecycle.recovery import recover
from kedgespec.lifecycle.runtime import active_harness, authorize, observe
from kedgespec.lifecycle.state import StateStore
from kedgespec.lifecycle.workspace import Workspace, initialize, write_json
from kedgespec.serialization import ValidationError, digest, read_document

ROOT = Path(__file__).resolve().parents[2] / "examples"
CROSS = ROOT / "cross-plane-sre"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = initialize(self.root / "workspace")
        self.store = StateStore(self.workspace)
        self.source = read_document(CROSS / "governance.yaml")
        self.raw_case = read_document(CROSS / "case.yaml")
        self.proposal = load_case(self.raw_case).proposal
        self.approval = LocalApproval()
        self.source_update(self.source)

    def source_update(self, source):
        write_json(self.workspace.path("source"), source)

    def approved(self):
        plan = create(self.workspace)
        self.approval.approve(self.workspace, plan, plan["id"])
        return plan

    def deploy(self):
        result = apply(self.workspace, self.approved())
        self.assertEqual("DEPLOYED", result["status"], result)
        return result

    def test_deterministic_plan_requires_exact_local_approval_and_is_idempotent(self):
        plan = create(self.workspace)
        self.assertEqual(plan, create(self.workspace))
        denied = apply(self.workspace, plan)
        self.assertEqual("APPROVAL_REQUIRED", denied["status"])
        self.assertFalse(self.workspace.pointer.exists())
        with self.assertRaises(ValidationError):
            self.approval.approve(self.workspace, plan, digest("a different plan"))
        self.approval.approve(self.workspace, plan, plan["id"])
        result = apply(self.workspace, plan)
        self.assertEqual("DEPLOYED", result["status"])
        self.assertEqual(
            "ALREADY_APPLIED",
            apply(Workspace.load(self.workspace.root), plan)["status"],
        )
        state = StateStore(Workspace.load(self.workspace.root)).read()
        self.assertEqual(1, state["generation"])
        self.assertEqual(plan["id"], state["deployed"]["pointer"]["plan"])
        for item in self.store.records():
            verify_record(item)
        self.assertIn(
            "PROVIDER_VERIFIED", {item["event"] for item in result["records"]}
        )

    def test_clean_plan_preserves_verified_deployment_without_approval(self):
        first = self.approved()
        self.assertEqual(first["disposition"], "CREATE")
        apply(self.workspace, first)
        state = self.store.read()
        pointer = self.workspace.pointer.read_bytes()
        for review in (False, True):
            plan = create(self.workspace, include_review=review)
            self.assertEqual(plan["disposition"], "NO_CHANGES")
            self.assertEqual(plan["activation"]["operations"], [])
            self.assertEqual(plan["approval"]["status"], "NOT_REQUIRED")
            with self.assertRaisesRegex(ValidationError, "NO_CHANGES"):
                self.approval.approve(self.workspace, plan, plan["id"])
            with patch("kedgespec.lifecycle.apply._stage") as stage:
                self.assertEqual(apply(self.workspace, plan)["status"], "NO_CHANGES")
                stage.assert_not_called()
            self.assertEqual(self.store.read(), state)
            self.assertEqual(self.workspace.pointer.read_bytes(), pointer)
        self.source_update({**self.source, "revision": "changed"})
        self.assertEqual(apply(self.workspace, plan)["status"], "STALE_PLAN")
        self.assertEqual(create(self.workspace)["disposition"], "UPDATE")

    def test_coverage_uses_actual_execution_profile_and_recorded_baseline(self):
        work = initialize(self.root / "effect", execution=True)
        sample = ROOT / "compositional-governance"
        for name, file in (
            ("source", "governance.json"),
            ("execution", "provider.json"),
        ):
            work.path(name).write_bytes((sample / file).read_bytes())
        plain, review = create(work), create(work, include_review=True)
        self.assertEqual(plain["changes"]["coverage"], review["changes"]["coverage"])
        self.assertEqual(
            plain["changes"]["coverage"]["after"], "READY_FOR_EFFECT_ADMISSION"
        )
        self.assertEqual(plain["changes"]["coverage"]["unresolved"], [])
        self.approval.approve(work, plain, plain["id"])
        self.assertEqual(apply(work, plain)["status"], "DEPLOYED")
        self.assertEqual(create(work)["disposition"], "NO_CHANGES")
        provider = work.execution()
        del provider["requirement_composition"]
        write_json(work.path("execution"), provider)
        blocked = create(work, include_review=True)
        self.assertEqual(blocked["disposition"], "BLOCKED")
        self.assertEqual(
            blocked["changes"]["coverage"]["before"], "READY_FOR_EFFECT_ADMISSION"
        )
        self.assertEqual(blocked["changes"]["coverage"]["after"], "ANALYSIS_ONLY")
        self.assertEqual(
            blocked["changes"]["coverage"]["unresolved"], blocked["unsupported"]
        )

    def test_missing_baseline_repairs_artifact_without_inventing_authority_diff(self):
        self.deploy()
        release = self.store.read()["deployed"]["pointer"]["release"]
        (self.workspace.release_dir(release) / "source.nir.json").unlink()
        plan = create(self.workspace, include_review=True)
        self.assertEqual(plan["disposition"], "REPAIR")
        self.assertEqual(
            plan["changes"]["review"]["status"], "BASELINE_SOURCE_UNAVAILABLE"
        )
        self.assertEqual(
            plan["changes"]["coverage"]["after"], plan["manifest"]["deployment_status"]
        )
        self.deploy()
        self.assertEqual(create(self.workspace)["disposition"], "NO_CHANGES")

    def test_legacy_generation_requires_one_review_and_old_plan_cannot_be_reapproved(
        self,
    ):
        # Simulate a generation verified by a writer that did not journal input pins.
        first = self.approved()
        with patch("kedgespec.lifecycle.apply.deployment_inputs", return_value=None):
            self.assertEqual(apply(self.workspace, first)["status"], "DEPLOYED")
        update = create(self.workspace)
        self.assertEqual(update["disposition"], "UPDATE")
        self.assertEqual(update["changes"]["changes"]["inputs"], ["UNRECORDED_INPUTS"])
        self.deploy()
        self.assertEqual(create(self.workspace)["disposition"], "NO_CHANGES")
        legacy = {**first, "version": "0.3"}
        with self.assertRaisesRegex(ValidationError, "replanning"):
            self.approval.approve(self.workspace, legacy, legacy["id"])
        with self.assertRaisesRegex(ValidationError, "replanning"):
            apply(self.workspace, legacy)

    def test_config_only_edit_is_reviewable_even_if_artifacts_match(self):
        self.deploy()
        plan = create(self.workspace)
        config = {**self.workspace.config, "source": "renamed.yaml"}
        self.workspace.path("source").rename(self.workspace.root / "renamed.yaml")
        write_json(self.workspace.root / "workspace.yaml", config)
        work = Workspace.load(self.workspace.root)
        update = create(work)
        self.assertEqual(update["compilation"], plan["compilation"])
        self.assertEqual(update["disposition"], "UPDATE")
        self.assertEqual(update["changes"]["changes"]["inputs"], ["workspace"])
        self.assertEqual(apply(work, plan)["status"], "STALE_PLAN")
        self.assertEqual(apply(work, update)["status"], "APPROVAL_REQUIRED")

    def test_provider_input_change_alone_cannot_silently_converge(self):
        self.deploy()
        providers = self.workspace.providers()
        providers["providers"].reverse()
        write_json(self.workspace.path("providers"), providers)
        update = create(self.workspace)
        self.assertEqual(update["disposition"], "UPDATE")
        self.assertEqual(update["changes"]["changes"]["inputs"], ["providers"])
        self.assertEqual(apply(self.workspace, update)["status"], "APPROVAL_REQUIRED")
        self.deploy()
        self.assertEqual(create(self.workspace)["disposition"], "NO_CHANGES")

    def test_clean_result_rechecks_provider_pins_after_observation(self):
        first = self.approved()
        self.assertEqual(apply(self.workspace, first)["status"], "DEPLOYED")
        clean = create(self.workspace)
        providers = self.workspace.providers()

        def changing(work):
            result = inspect(work)
            changed = deepcopy(providers)
            changed["providers"].reverse()
            write_json(work.path("providers"), changed)
            return result

        with (
            patch("kedgespec.lifecycle.plan.inspect", changing),
            self.assertRaisesRegex(ValidationError, "STALE_PLAN"),
        ):
            create(self.workspace)
        with patch("kedgespec.lifecycle.apply.inspect", changing):
            for saved in (clean, first):
                write_json(self.workspace.path("providers"), providers)
                self.assertEqual(apply(self.workspace, saved)["status"], "STALE_PLAN")
        self.assertEqual(self.store.read()["generation"], 1)

    def test_group_prepare_requires_the_reviewed_workspace(self):
        saved = create(self.workspace)
        self.assertTrue(LocalGroup(self.workspace).prepare(saved))
        write_json(
            self.workspace.root / "workspace.yaml",
            {**self.workspace.config, "owner": "successor"},
        )
        with self.assertRaisesRegex(ValidationError, "STALE_PLAN"):
            LocalGroup(self.workspace).prepare(saved)

    def test_misleading_operation_list_fails_even_when_rehashed(self):
        plan = create(self.workspace)
        plan["activation"]["operations"].clear()
        plan["id"] = digest({k: v for k, v in plan.items() if k != "id"})
        with self.assertRaisesRegex(ValidationError, "disposition"):
            self.approval.approve(self.workspace, plan, plan["id"])

    def test_tampered_plan_and_rehashed_unapproved_plan_are_rejected(self):
        plan = self.approved()
        altered = deepcopy(plan)
        altered["changes"]["authority"]["scope"] = "unapproved change"
        with self.assertRaisesRegex(ValidationError, "plan identity"):
            apply(self.workspace, altered)
        altered["id"] = digest(
            {key: value for key, value in altered.items() if key != "id"}
        )
        self.assertEqual("APPROVAL_REQUIRED", apply(self.workspace, altered)["status"])

    def test_plan_binds_source_provider_configuration_and_observation(self):
        plan = self.approved()
        changed = {**self.source, "revision": "outside-edit"}
        self.source_update(changed)
        self.assertEqual("STALE_PLAN", apply(self.workspace, plan)["status"])
        self.source_update(self.source)
        cfg = self.workspace.providers()
        cfg["providers"].reverse()
        write_json(self.workspace.path("providers"), cfg)
        self.assertEqual("STALE_PLAN", apply(self.workspace, plan)["status"])
        cfg["providers"].reverse()
        write_json(self.workspace.path("providers"), cfg)
        self.deploy()
        next_plan = create(self.workspace)
        release = self.workspace.release_dir(
            self.store.read()["deployed"]["pointer"]["release"]
        )
        (release / "harness.guidance.txt").write_text(
            "out-of-band change", encoding="utf-8"
        )
        self.assertEqual("STALE_PLAN", apply(self.workspace, next_plan)["status"])

    def test_stale_generation_cannot_overwrite_verified_deployment(self):
        first = self.approved()
        other = {**self.source, "revision": "parallel-plan"}
        self.source_update(other)
        second = self.approved()
        self.assertEqual(first["expected_generation"], second["expected_generation"])
        self.source_update(self.source)
        self.assertEqual("DEPLOYED", apply(self.workspace, first)["status"])
        pointer = self.workspace.pointer.read_bytes()
        self.source_update(other)
        self.assertEqual("STALE_PLAN", apply(self.workspace, second)["status"])
        self.assertEqual(pointer, self.workspace.pointer.read_bytes())

    def test_concurrent_processes_share_guard_and_one_activation(self):
        plan = self.approved()
        path = self.root / "plan.json"
        write_json(path, plan)
        command = [
            sys.executable,
            "-m",
            "kedgespec",
            "apply",
            str(path),
            "--workspace",
            str(self.workspace.root),
        ]
        with (
            subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            ) as first,
            subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            ) as second,
        ):
            results = []
            for process in (first, second):
                out, err = process.communicate(timeout=30)
                self.assertEqual(0, process.returncode, err)
                results.append(json.loads(out)["status"])
        self.assertCountEqual(["DEPLOYED", "ALREADY_APPLIED"], results)
        self.assertEqual(1, self.store.read()["generation"])

    def test_preparation_failure_keeps_previous_pointer_and_records_failure(self):
        self.deploy()
        previous = self.workspace.pointer.read_bytes()
        self.source_update({**self.source, "revision": "next"})
        plan = self.approved()
        with patch.object(
            LocalProvider,
            "prepare",
            side_effect=ValidationError("injected preparation failure"),
        ):
            result = apply(self.workspace, plan)
        self.assertEqual("PREPARATION_FAILED", result["status"])
        self.assertEqual(previous, self.workspace.pointer.read_bytes())
        self.assertIsNone(self.store.read()["pending"])
        self.assertEqual("ACTIVATION_FAILED", result["records"][-1]["event"])

    def test_interrupted_preparation_and_recovery_survive_restart(self):
        plan = self.approved()
        with (
            patch("kedgespec.lifecycle.apply._stage", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            apply(self.workspace, plan)
        reloaded = Workspace.load(self.workspace.root)
        self.assertEqual("PREPARING", StateStore(reloaded).read()["pending"]["phase"])
        blocked = create(reloaded)
        self.assertEqual(blocked["disposition"], "RECOVERY_REQUIRED")
        with self.assertRaisesRegex(ValidationError, "RECOVERY_REQUIRED"):
            self.approval.approve(reloaded, blocked, blocked["id"])
        self.assertEqual("ABORTED", recover(reloaded)["status"])
        self.assertFalse(self.workspace.pointer.exists())
        self.assertEqual("DEPLOYED", apply(reloaded, plan)["status"])

    def test_pointer_failure_after_switch_is_unknown_until_verified_recovery(self):
        plan = self.approved()

        def after_switch(path, pointer):
            write_json(path, pointer)
            raise OSError("simulated sync failure after rename")

        with patch("kedgespec.lifecycle.apply.write_json", side_effect=after_switch):
            result = apply(self.workspace, plan)
        self.assertEqual("RECOVERY_REQUIRED", result["status"])
        self.assertEqual("OUTCOME_UNKNOWN", self.store.read()["pending"]["phase"])
        self.assertEqual(0, self.store.read()["generation"])
        with self.assertRaises(ValidationError):
            authorize(self.workspace, self.proposal)
        self.assertEqual(
            "DEPLOYED", recover(Workspace.load(self.workspace.root))["status"]
        )
        self.assertEqual(
            "CEDAR_AUTHORIZED",
            authorize(self.workspace, self.proposal)["judgments"][0]["verdict"],
        )

    def test_pointer_failure_before_switch_does_not_restore_or_mark_success(self):
        plan = self.approved()
        with patch(
            "kedgespec.lifecycle.apply.write_json",
            side_effect=OSError("simulated rename failure"),
        ):
            self.assertEqual("RECOVERY_REQUIRED", apply(self.workspace, plan)["status"])
        self.assertFalse(self.workspace.pointer.exists())
        self.assertEqual("ABORTED", recover(self.workspace)["status"])

    def test_failed_post_activation_verification_does_not_roll_back(self):
        self.deploy()
        prior = self.workspace.pointer.read_bytes()
        self.source_update({**self.source, "revision": "new-verified"})
        plan = self.approved()
        with patch.object(
            LocalProvider,
            "verify",
            side_effect=ValidationError("injected verification failure"),
        ):
            result = apply(self.workspace, plan)
        self.assertEqual("RECOVERY_REQUIRED", result["status"])
        self.assertEqual("VERIFY_FAILED", self.store.read()["pending"]["phase"])
        self.assertEqual(1, self.store.read()["generation"])
        self.assertNotEqual(prior, self.workspace.pointer.read_bytes())
        self.assertEqual("UNKNOWN", observe(self.workspace, persist=False)["status"])
        self.assertEqual("DEPLOYED", recover(self.workspace)["status"])
        self.assertEqual(2, self.store.read()["generation"])

    def test_unfamiliar_pointer_during_recovery_stays_unresolved(self):
        plan = self.approved()
        with patch(
            "kedgespec.lifecycle.apply.write_json", side_effect=OSError("failed")
        ):
            self.assertEqual("RECOVERY_REQUIRED", apply(self.workspace, plan)["status"])
        self.workspace.pointer.write_bytes(b"unreadable pointer")
        self.assertEqual("RECOVERY_REQUIRED", recover(self.workspace)["status"])
        self.assertEqual(b"unreadable pointer", self.workspace.pointer.read_bytes())

    def test_pending_outcome_cannot_be_cleared_by_different_prior_pointer_bytes(self):
        self.deploy()
        self.source_update({**self.source, "revision": "new"})
        plan = self.approved()
        with patch(
            "kedgespec.lifecycle.apply.write_json", side_effect=OSError("failed")
        ):
            self.assertEqual("RECOVERY_REQUIRED", apply(self.workspace, plan)["status"])
        prior = self.workspace.pointer.read_bytes()
        self.workspace.pointer.write_bytes(prior + b" ")
        self.assertEqual("RECOVERY_REQUIRED", recover(self.workspace)["status"])
        self.workspace.pointer.write_bytes(prior)
        self.assertEqual("ABORTED", recover(self.workspace)["status"])

    def test_unsupported_never_prepares_and_active_artifacts_are_unchanged(self):
        self.deploy()
        pointer = self.workspace.pointer.read_bytes()
        unsupported = read_document(ROOT / "autonomous-sre" / "governance.yaml")
        self.source_update(unsupported)
        plan = create(self.workspace)
        self.assertEqual("BLOCKED", plan["activation"]["status"])
        self.assertEqual("BLOCKED", plan["disposition"])
        with self.assertRaisesRegex(ValidationError, "BLOCKED"):
            self.approval.approve(self.workspace, plan, plan["id"])
        self.assertIsNone(self.store.approval(plan["id"]))
        with patch(
            "kedgespec.lifecycle.apply._stage",
            side_effect=AssertionError("unexpected preparation"),
        ):
            self.assertEqual("UNSUPPORTED", apply(self.workspace, plan)["status"])
        self.assertEqual(pointer, self.workspace.pointer.read_bytes())

    def test_active_harness_and_cedar_use_approved_generation_and_revision_revalidation(
        self,
    ):
        self.deploy()
        sdk, pinned = active_harness(self.workspace)
        old = pinned["declared"]["revision"]
        self.assertEqual(
            "FEASIBLE_AT_SNAPSHOT",
            sdk.preflight(self.proposal.action, self.proposal.snapshot).verdict,
        )
        discretionary = {**self.source, "revision": "tenet-only", "tenets": []}
        self.source_update(discretionary)
        plan = self.approved()
        self.assertEqual(
            "SAME_IMMEDIATE_AUTHORIZATION", plan["changes"]["authority"]["relationship"]
        )
        self.assertNotIn(
            "cedar.policies.cedar", plan["changes"]["changes"]["artifacts"]["modified"]
        )
        self.assertEqual("DEPLOYED", apply(self.workspace, plan)["status"])
        self.assertEqual(
            "CEDAR_AUTHORIZED",
            authorize(self.workspace, self.proposal, planning_revision=old)[
                "judgments"
            ][0]["verdict"],
        )
        tighter = deepcopy(discretionary)
        tighter["revision"] = "restrict"
        tighter["hard_policies"][0]["condition"]["args"][0]["args"][1]["value"] = 2
        self.source_update(tighter)
        self.deploy()
        denied = authorize(self.workspace, self.proposal, planning_revision=old)
        judgment, event = denied["judgments"][0], denied["records"][0]
        self.assertEqual("CEDAR_DENIED", judgment["verdict"])
        self.assertEqual(old, event["detail"]["planning_revision"])
        self.assertEqual("restrict", event["detail"]["active_revision"])
        self.assertIn(judgment["id"], event["dependencies"])
        _, new = active_harness(self.workspace)
        self.assertEqual(judgment["governance"]["digest"], new["declared"]["digest"])
        incomplete = replace(
            self.proposal, snapshot=replace(self.proposal.snapshot, observations=())
        )
        rejected = authorize(self.workspace, incomplete, planning_revision=old)
        self.assertEqual("EXECUTION_REJECTED", rejected["judgments"][0]["verdict"])
        self.assertEqual(
            "restrict", rejected["records"][0]["detail"]["active_revision"]
        )

    def test_drift_tracks_observation_without_rewriting_deployment(self):
        self.deploy()
        state = self.store.read()
        deployed = state["deployed"]
        path = self.workspace.release_dir(deployed["pointer"]["release"])
        (path / "cedar.bindings.json").unlink()
        result = observe(self.workspace, persist=True)
        self.assertTrue(
            any(
                item["kind"] == "MISSING_DEPLOYMENT"
                and item["artifact"] == "cedar.bindings.json"
                for item in result["findings"]
            )
        )
        self.assertEqual(deployed, self.store.read()["deployed"])
        self.assertNotEqual(
            deployed["verified_observed"], self.store.read()["last_observed"]
        )
        with self.assertRaises((OSError, ValidationError)):
            authorize(self.workspace, self.proposal)
        self.deploy()
        self.assertEqual("IN_SYNC", observe(self.workspace, persist=False)["status"])

    def test_drift_identifies_harness_revision_normative_and_capability_changes(self):
        self.deploy()
        active = self.workspace.release_dir(
            self.store.read()["deployed"]["pointer"]["release"]
        )
        changed = {**self.source, "revision": "external-tenet", "tenets": []}
        providers = self.workspace.providers()
        projection = compile_governance(changed, providers)
        (active / "harness.bundle.json").write_bytes(
            projection.artifacts["harness.bundle.json"]
        )
        raw = read_document(active / "manifest.json")
        next(item for item in raw["providers"] if item["adapter"] == "cedar")[
            "version"
        ] = "different"
        write_json(active / "manifest.json", raw)
        found = observe(self.workspace, persist=True)["findings"]
        kinds = {item["kind"] for item in found}
        self.assertTrue(
            {"REVISION_DRIFT", "NORMATIVE_DRIFT", "ARTIFACT_DRIFT", "CAPABILITY_DRIFT"}
            <= kinds
        )
        self.assertIn(
            "t-local-first",
            next(item for item in found if item["kind"] == "NORMATIVE_DRIFT")[
                "affected_rules"
            ],
        )

    def test_unknown_pointer_is_never_verified_and_blocks_new_plan(self):
        self.deploy()
        self.workspace.pointer.write_text("{}", encoding="utf-8")
        drift = observe(self.workspace, persist=True)
        self.assertEqual("UNKNOWN", drift["status"])
        self.assertEqual(
            {"UNKNOWN_STATE"}, {item["kind"] for item in drift["findings"]}
        )
        self.assertEqual("BLOCKED", create(self.workspace)["activation"]["status"])

    def test_unrelated_missing_facts_admit_when_actual_applicable_constraints_hold(
        self,
    ):
        source = deepcopy(self.source)
        source["facts"]["other"] = "boolean"
        extra = deepcopy(source["hard_policies"][0])
        extra.update(id="other-scope", when={"op": "fact", "name": "other"})
        extra["selector"]["scopes"] = ["sandbox"]
        source["hard_policies"].append(extra)
        self.source_update(source)
        self.deploy()
        from kedgespec.evaluation import evaluate

        spec = compile_governance(source, self.workspace.providers()).spec
        case = load_case(self.raw_case)
        reference = evaluate(spec, case)[1]
        self.assertEqual("AUTHORIZED_AT_SNAPSHOT", reference.verdict)
        control = authorize(self.workspace, self.proposal)["judgments"][0]
        self.assertEqual("CEDAR_AUTHORIZED", control["verdict"])
        extra["selector"]["scopes"] = ["production"]
        self.source_update(source)
        self.deploy()
        rejected = authorize(self.workspace, self.proposal)["judgments"][0]
        self.assertEqual("EXECUTION_REJECTED", rejected["verdict"])
        self.assertIn("other-scope", rejected["rule_references"])

    def test_workspace_cli_lifecycle_and_record_explanation(self):
        root = self.root / "cli"
        plan_path = self.root / "saved.json"

        def cli(*args, expected=0):
            command = subprocess.run(
                [sys.executable, "-m", "kedgespec", *args],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertEqual(expected, command.returncode, command.stderr)
            return command.stdout

        initialized = json.loads(cli("init", "--workspace", root))
        self.assertEqual("INITIALIZED", initialized["status"])
        write_json(root / "governance.yaml", self.source)
        plan = json.loads(cli("plan", "--workspace", root, "--out", plan_path))
        self.assertEqual("READY", plan["activation"]["status"])
        approved = json.loads(
            cli("approve", plan_path, "--workspace", root, "--plan-id", plan["id"])
        )
        self.assertEqual("PLAN_APPROVED", approved["event"])
        deployed = json.loads(cli("apply", plan_path, "--workspace", root))
        self.assertEqual("DEPLOYED", deployed["status"])
        self.assertEqual(
            "IN_SYNC", json.loads(cli("drift", "--workspace", root))["status"]
        )
        clean_path = self.root / "clean.json"
        clean = cli(
            "plan",
            "--workspace",
            root,
            "--out",
            clean_path,
            "--format",
            "text",
            "--detailed-exitcode",
        )
        self.assertIn("NO_CHANGES", clean)
        self.assertEqual(
            json.loads(cli("apply", clean_path, "--workspace", root))["generation"], 1
        )
        write_json(root / "governance.yaml", {**self.source, "revision": "new"})
        # Show is an offline reading of the saved document, regardless of later edits.
        self.assertEqual(clean, cli("show", clean_path))
        self.assertEqual(plan, json.loads(cli("show", plan_path, "--format", "json")))
        flags = ["plan", "--workspace", root, "--detailed-exitcode"]
        self.assertEqual(json.loads(cli(*flags, expected=2))["disposition"], "UPDATE")
        write_json(
            root / "governance.yaml",
            read_document(ROOT / "autonomous-sre" / "governance.yaml"),
        )
        blocked = json.loads(cli(*flags, expected=3))
        self.assertEqual(blocked["disposition"], "BLOCKED")
        self.assertEqual(json.loads(cli("plan", "--workspace", root)), blocked)
        write_json(root / "governance.yaml", {})
        cli(*flags, expected=1)
        cli(*flags, "--invalid", expected=1)
        report_path = self.root / "records.json"
        report_path.write_text(cli("records", "--workspace", root), encoding="utf-8")
        summary = cli("explain", report_path)
        self.assertIn("PROVIDER_VERIFIED", summary)
        self.assertIn(plan["id"], summary)

    def test_out_of_band_source_change_during_prepare_blocks_switch(self):
        plan = self.approved()
        prepare = LocalProvider.prepare

        def stage(provider, compiled):
            result = prepare(provider, compiled)
            if provider.plane == "harness":
                self.source_update(
                    {**self.source, "revision": "changed-during-prepare"}
                )
            return result

        with patch.object(LocalProvider, "prepare", stage):
            result = apply(self.workspace, plan)
        self.assertEqual("STALE_PLAN", result["status"])
        self.assertFalse(self.workspace.pointer.exists())
        self.assertEqual(0, self.store.read()["generation"])
