"""Prepare, atomically switch one generation, verify, and persist local deployment."""

import os
import shutil
from pathlib import Path
from uuid import uuid4

from ..compiler.pipeline import Compilation, read_compilation
from ..serialization import ValidationError, digest
from .approval import ApprovalVerifier, LocalApproval, verify_approval
from .drift import findings
from .plan import (
    budget_impacts,
    compatibility,
    deployment_inputs,
    desired,
    disposition,
    input_changes,
    verify_plan,
)
from .providers import (
    PreparedProvider,
    inspect,
    load_generation,
    local_providers,
    read_pointer,
    verify_execution,
)
from .records import record
from .state import StateStore
from .workspace import Workspace, sync_directory, write_json


def _result(status: str, state: dict, *records: dict) -> dict:
    return {
        "version": "0.3",
        "status": status,
        "generation": state["generation"],
        "records": list(records),
    }


def _reject(
    store: StateStore,
    state: dict,
    plan: dict,
    status: str,
    detail: str,
    *,
    stale: bool = False,
) -> dict:
    item = record(
        store.workspace,
        "STALE_PLAN_REJECTED" if stale else "APPLY_REJECTED",
        state["generation"],
        plan=plan,
        artifacts=(plan["compilation"],),
        detail={"status": status, "reason": detail},
        assurance="INCOMPLETE",
    )
    store.append(item)
    return _result(status, state, item)


def _stage(workspace: Workspace, compiled: Compilation, release: str) -> Path:
    destination = workspace.release_dir(release)
    directory = destination.with_name(f".preparing-{release}")
    directory.mkdir(parents=True, exist_ok=False)
    try:
        compiled.write(directory)
        for file in directory.iterdir():
            with file.open("rb") as stream:
                os.fsync(stream.fileno())
        sync_directory(directory)
        os.replace(directory, destination)
        sync_directory(destination.parent)
    finally:
        if directory.exists():
            shutil.rmtree(directory)
    return destination


def _save_pending(
    store: StateStore, state: dict, pending: dict, item: dict, *additional: dict
) -> dict:
    current = {
        **state,
        "pending": {**pending, "record": item["id"]},
        "last_operation": {
            "status": pending["phase"],
            "transaction": pending["pointer"]["release"],
            "record": item["id"],
        },
    }
    store.save(state, current, item, *additional)
    return current


def _failure(
    store: StateStore,
    state: dict,
    pending: dict,
    status: str,
    exc: Exception,
    *,
    recoverable: bool,
) -> tuple[dict, dict]:
    plan, pointer = pending["plan"], pending["pointer"]
    actual, _, evidence = read_pointer(store.workspace)
    item = record(
        store.workspace,
        "RECOVERY_REQUIRED" if recoverable else "ACTIVATION_FAILED",
        state["generation"],
        plan=plan,
        transaction=pointer["release"],
        artifacts=(pointer["compilation"],),
        evidence=(evidence,) if evidence else (),
        assurance="INCOMPLETE",
        dependencies=(pending["record"],),
        detail={"status": status, "pointer_status": actual, "reason": str(exc)},
    )
    current = {
        **state,
        "pending": {**pending, "phase": status, "record": item["id"]}
        if recoverable
        else None,
        "last_operation": {
            "status": status,
            "transaction": pointer["release"],
            "record": item["id"],
        },
    }
    store.save(state, current, item)
    return current, item


def _finalize(
    store: StateStore,
    state: dict,
    pending: dict,
    prepared: tuple[PreparedProvider, ...] | None = None,
) -> dict:
    workspace, plan, pointer = store.workspace, pending["plan"], pending["pointer"]
    if read_pointer(workspace)[:2] != ("ACTIVE", pointer):
        raise ValidationError("the active pointer differs from the approved activation")
    compiled = load_generation(workspace, pointer)
    if compiled.manifest != plan["manifest"]:
        raise ValidationError("the active manifest differs from the approved plan")
    providers = local_providers(workspace)
    ready = prepared or tuple(
        provider.expected(plan["manifest"]) for provider in providers
    )
    observed = inspect(workspace)
    if observed["pointer"] != pointer or any(
        item["status"] != "LOADED" for item in observed["providers"]
    ):
        raise ValidationError(
            "provider inspection did not verify both active artifacts"
        )
    verified = []
    for provider, expected in zip(providers, ready, strict=True):
        provider.verify(compiled, expected)
        verified.append(
            record(
                workspace,
                "PROVIDER_VERIFIED",
                pointer["generation"],
                plan=plan,
                provider=provider.target,
                transaction=pointer["release"],
                artifacts=expected.artifact_digests,
                evidence=(digest(observed),),
                dependencies=(pending["record"],),
                detail={"plane": provider.plane, "scope": "local_consumer_load"},
            )
        )
    if compiled.effect_ready:
        contract = verify_execution(compiled)
        verified.append(
            record(
                workspace,
                "PROVIDER_VERIFIED",
                pointer["generation"],
                plan=plan,
                provider=contract["provider"],
                transaction=pointer["release"],
                artifacts=(contract["id"],),
                evidence=(digest(observed),),
                dependencies=(pending["record"],),
                detail={"plane": "execution", "scope": "installed_contract_verified"},
            )
        )
    previous_effect = (
        (state["deployed"] or {})
        .get("manifest", {})
        .get("execution", {})
        .get("enforcement_digest")
    )
    current_effect = compiled.manifest.get("execution", {}).get("enforcement_digest")
    policy_epoch = state.get("policy_epoch", 0) + int(previous_effect != current_effect)
    item = record(
        workspace,
        "DEPLOYMENT_VERIFIED",
        pointer["generation"],
        plan=plan,
        transaction=pointer["release"],
        artifacts=(pointer["compilation"],),
        evidence=(digest(observed),),
        dependencies=tuple(entry["id"] for entry in verified),
        detail={
            "activation": "local_atomic_pointer",
            "inputs": deployment_inputs(plan),
            "locations": plan.get("locations", {}),
        },
    )
    current = {
        **state,
        "version": "0.4",
        "policy_epoch": policy_epoch,
        "generation": pointer["generation"],
        "pending": None,
        "last_observed": observed,
        "deployed": {
            "pointer": pointer,
            "declared": plan["declared"],
            "manifest": plan["manifest"],
            "verified_record": item["id"],
            "verified_observed": observed,
            **({"approval": pending["approval"]} if "approval" in pending else {}),
        },
        "last_operation": {
            "status": "DEPLOYED",
            "transaction": pointer["release"],
            "record": item["id"],
        },
    }
    store.save(state, current, *verified, item)
    return _result("DEPLOYED", current, *verified, item)


def _reject_after_prepare(
    store: StateStore, state: dict, pending: dict, plan: dict, records: list[dict]
) -> dict:
    pointer = pending["pointer"]
    item = record(
        store.workspace,
        "STALE_PLAN_REJECTED",
        state["generation"],
        plan=plan,
        artifacts=(plan["compilation"],),
        transaction=pointer["release"],
        dependencies=(pending["record"],),
        assurance="INCOMPLETE",
        detail={
            "reason": "Source, provider configuration, or observed state changed during preparation."
        },
    )
    current = {
        **state,
        "pending": None,
        "last_operation": {
            "status": "STALE_PLAN",
            "transaction": pointer["release"],
            "record": item["id"],
        },
    }
    store.save(state, current, item)
    return _result("STALE_PLAN", current, *records, item)


def apply(
    workspace: Workspace, plan: dict, *, verifier: ApprovalVerifier | None = None
) -> dict:
    verify_plan(plan)
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        if (
            plan["workspace"] != workspace.identity
            or Workspace.load(workspace.root).identity != workspace.identity
        ):
            return _reject(
                store,
                state,
                plan,
                "STALE_PLAN",
                "The workspace configuration differs.",
                stale=True,
            )
        if state["pending"] is not None:
            return _reject(
                store,
                state,
                plan,
                "RECOVERY_REQUIRED",
                "A prior activation must be resolved.",
            )
        action = plan["disposition"]
        if action == "RECOVERY_REQUIRED":
            return _reject(
                store, state, plan, "STALE_PLAN", "Replan after recovery.", stale=True
            )
        if action == "BLOCKED":
            return _reject(
                store,
                state,
                plan,
                "UNSUPPORTED",
                "The saved plan has unresolved requirements.",
            )
        if action != "NO_CHANGES":
            try:
                approval_verifier = verifier or LocalApproval()
                approval = verify_approval(approval_verifier, workspace, plan)
            except ValidationError as exc:
                return _reject(store, state, plan, "APPROVAL_REQUIRED", str(exc))
        try:
            _, config, compiled, resolved = desired(workspace)
        except (ValidationError, OSError) as exc:
            return _reject(
                store,
                state,
                plan,
                "STALE_PLAN",
                f"The current desired source or provider configuration cannot be validated: {exc}",
                stale=True,
            )
        if (
            digest(config) != plan["provider_config_digest"]
            or compiled.spec.digest != plan["declared"]["digest"]
            or compiled.manifest != plan["manifest"]
            or (resolved.lock["id"] if resolved.lock else None)
            != plan["changes"].get("dependency_lock")
        ):
            return _reject(
                store,
                state,
                plan,
                "STALE_PLAN",
                "Source, provider configuration, or compiled artifacts changed.",
                stale=True,
            )
        impacts = budget_impacts(workspace, compiled)
        planned_changes = plan["changes"]["changes"]
        if compatibility(
            workspace, compiled, impacts
        ) or impacts != planned_changes.get("budget_impacts", []):
            return _reject(
                store,
                state,
                plan,
                "UNSUPPORTED",
                "The plan has unresolved mandatory coverage or an inspection gap.",
            )
        observed = inspect(workspace)
        deployment = state["deployed"]
        if (
            deployment
            and deployment["pointer"]["plan"] == plan["id"]
            and observed["pointer"] == deployment["pointer"]
            and deployment["verified_observed"] == observed
            and all(
                provider["status"] == "LOADED" for provider in observed["providers"]
            )
        ):
            return _result("ALREADY_APPLIED", state)
        if (
            state["generation"] != plan["expected_generation"]
            or observed != plan["expected_observed"]
        ):
            return _reject(
                store,
                state,
                plan,
                "STALE_PLAN",
                "Deployment generation or observed state changed.",
                stale=True,
            )

        if (
            findings(workspace, state, observed) != plan["drift"]
            or input_changes(store, state, plan) != planned_changes["inputs"]
            or disposition(state, plan) != action
        ):
            return _reject(
                store,
                state,
                plan,
                "STALE_PLAN",
                "Deployment disposition changed.",
                stale=True,
            )
        if action == "NO_CHANGES":
            return _result("NO_CHANGES", state)

        pointer = {
            "workspace": workspace.id,
            "generation": state["generation"] + 1,
            "release": uuid4().hex,
            "plan": plan["id"],
            "compilation": plan["compilation"],
        }
        pending = {
            "pointer": pointer,
            "plan": plan,
            "phase": "PREPARING",
            "record": approval["id"],
            "approval": {
                "mechanism": approval_verifier.mechanism,
                "receipt": approval["id"],
            },
        }
        state = {
            **state,
            "version": "0.4",
            "policy_epoch": state.get("policy_epoch", 0),
            "pending": pending,
        }
        # Commit the intent before any artifact preparation or pointer mutation.
        previous = store.read()
        store.save(previous, state, approval)
        records = []
        try:
            staged = _stage(workspace, compiled, pointer["release"])
            verified = read_compilation(staged)
            if verified.manifest != plan["manifest"]:
                raise ValidationError(
                    "prepared artifacts do not match the approved compilation"
                )
            if verified.effect_ready:
                verify_execution(verified)
            prepared = tuple(
                provider.prepare(verified) for provider in local_providers(workspace)
            )
            for provider in prepared:
                records.append(
                    record(
                        workspace,
                        "PROVIDER_PREPARED",
                        pointer["generation"],
                        plan=plan,
                        provider=provider.target,
                        transaction=pointer["release"],
                        artifacts=provider.artifact_digests,
                        dependencies=(approval["id"],),
                        detail={"plane": provider.plane},
                    )
                )
            state = _save_pending(
                store,
                state,
                {**pending, "phase": "PREPARED"},
                records[-1],
                *records[:-1],
            )
            pending = state["pending"]
            current_source, current_config, _, current_resolution = desired(workspace)
            if (
                Workspace.load(workspace.root).identity != workspace.identity
                or digest(current_source) != plan["declared"]["digest"]
                or digest(current_config) != plan["provider_config_digest"]
                or (current_resolution.lock["id"] if current_resolution.lock else None)
                != plan["changes"].get("dependency_lock")
                or workspace.execution()
                != plan["manifest"].get("execution", {}).get("configuration")
                or inspect(workspace) != observed
            ):
                return _reject_after_prepare(store, state, pending, plan, records)
        except (OSError, ValidationError, ValueError) as exc:
            state, failure = _failure(
                store, state, pending, "PREPARATION_FAILED", exc, recoverable=False
            )
            return _result("PREPARATION_FAILED", state, *records, failure)

        pending = {**pending, "phase": "ACTIVATING"}
        activating = {**state, "pending": pending}
        store.save(state, activating)
        state = activating
        try:
            write_json(workspace.pointer, pointer)
        except (OSError, ValidationError) as exc:
            state, failure = _failure(
                store, state, pending, "OUTCOME_UNKNOWN", exc, recoverable=True
            )
            return _result("RECOVERY_REQUIRED", state, *records, failure)

        activated = record(
            workspace,
            "GOVERNANCE_ACTIVATED",
            pointer["generation"],
            plan=plan,
            transaction=pointer["release"],
            artifacts=(pointer["compilation"],),
            dependencies=tuple(item["id"] for item in records),
            evidence=(digest(pointer),),
            detail={"scope": "local_pointer_switched_verification_pending"},
        )
        state = _save_pending(store, state, pending, activated)
        pending = state["pending"]
        try:
            final = _finalize(store, state, pending, prepared)
        except (OSError, ValidationError, ValueError) as exc:
            state, failure = _failure(
                store, state, pending, "VERIFY_FAILED", exc, recoverable=True
            )
            return _result("RECOVERY_REQUIRED", state, *records, activated, failure)
        final["records"] = [*records, activated, *final["records"]]
        return final
