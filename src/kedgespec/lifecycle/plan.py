"""Deterministic plans that bind desired source, provider state, and deployment generation."""

from pathlib import Path

from ..adapters.harness import BUNDLE
from ..compiler.pipeline import SOURCE, Compilation, compile_governance
from ..compiler.planning import transition
from ..execution.aggregate import plan_impacts
from ..language import Resolution, resolve
from ..serialization import ValidationError, digest, read_document, validate_structure
from .drift import findings
from .providers import inspect
from .records import record
from .state import StateStore
from .workspace import VERSION, Workspace


def verify_plan(plan: dict) -> None:
    validate_structure("governance-plan", plan, VERSION)
    validate_structure(
        "compilation-manifest", plan["manifest"], plan["manifest"].get("version", "0.2")
    )
    if plan["id"] != digest({key: value for key, value in plan.items() if key != "id"}):
        raise ValidationError("saved plan identity does not match its content")
    if (
        plan["compilation"] != digest(plan["manifest"])
        or plan["declared"]["digest"] != plan["manifest"]["governance"]["digest"]
        or plan["declared"]["revision"] != plan["manifest"]["governance"]["revision"]
        or plan["compiler_version"] != plan["manifest"]["compiler_version"]
    ):
        raise ValidationError(
            "saved plan identities are inconsistent with its compilation manifest"
        )


def desired(workspace: Workspace) -> tuple[dict, dict, Compilation, Resolution]:
    config = workspace.providers()
    execution = workspace.execution()
    source = resolve(workspace.path("source"), providers=config, execution=execution)
    if source.lock is not None and source.lock["unit"] != workspace.config["unit"]:
        raise ValidationError(
            "the declaration's locked unit differs from the workspace governance unit"
        )
    compiled = compile_governance(
        source.document,
        config,
        execution=execution,
        unit=workspace.config["unit"],
    )
    source.check_capabilities(compiled.manifest)
    return source.document, config, compiled, source


def budget_impacts(workspace: Workspace, compiled: Compilation) -> list[dict]:
    configuration = compiled.manifest.get("execution", {}).get("configuration", {})
    return plan_impacts(
        workspace.path("state_dir") / "restart.sqlite",
        compiled.spec,
        contraction=configuration.get("capacity_contraction", "reject"),
    )


def compatibility(workspace: Workspace, compiled: Compilation) -> list[dict]:
    gaps = list(compiled.manifest["unsupported"])
    if not compiled.ready:
        return gaps
    for impact in budget_impacts(workspace, compiled):
        if impact["blocked"]:
            gaps.append(
                {
                    "rule": impact["budget"],
                    "code": "OVERCOMMITTED_BUDGET_UPDATE",
                    "detail": "The desired budget or delegated ceilings cannot cover retained liabilities.",
                }
            )
    import json

    selected = {
        "cedar": compiled.cedar.id if compiled.cedar else None,
        "harness": json.loads(compiled.artifacts[BUNDLE])["provider"],
    }
    for plane, target in workspace.config["targets"].items():
        if selected[plane] != target:
            gaps.append(
                {
                    "rule": "$workspace",
                    "code": "TARGET_MISMATCH",
                    "detail": f"The compiled {plane} provider {selected[plane]!r} does not match {target!r}.",
                }
            )
    return gaps


def create(
    workspace: Workspace,
    *,
    source_path: Path | None = None,
    witnesses: tuple[dict, ...] = (),
    finite: bool = False,
    include_review: bool = False,
) -> dict:
    if source_path is not None and source_path.resolve() != workspace.path("source"):
        raise ValidationError(
            "the proposed source must match the workspace's configured source path"
        )
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        source, config, compiled, resolved = desired(workspace)
        observed = inspect(workspace)
        declared = {
            "unit": workspace.config["unit"],
            "revision": compiled.spec.revision,
            "digest": compiled.spec.digest,
            "semantic_profile": compiled.spec.version,
            "owner": workspace.config["owner"],
        }
        gaps = compatibility(workspace, compiled)
        if state["pending"] is not None:
            gaps.append(
                {
                    "rule": "$workspace",
                    "code": "RECOVERY_REQUIRED",
                    "detail": "Resolve the incomplete deployment before applying a new plan.",
                }
            )
        if any(item["status"] == "UNKNOWN" for item in observed["providers"]):
            gaps.append(
                {
                    "rule": "$workspace",
                    "code": "UNKNOWN_PROVIDER_STATE",
                    "detail": "The relevant provider state could not be inspected.",
                }
            )
        old = state["deployed"]
        prior = None
        if old:
            try:
                candidate = read_document(
                    workspace.release_dir(old["pointer"]["release"]) / SOURCE
                )
                if digest(candidate) == old["declared"]["digest"]:
                    prior = candidate
            except (OSError, ValidationError):
                pass
        else:
            prior = {
                **source,
                "revision": "no-recorded-deployment",
                "mandates": [],
                "hard_policies": [],
                "tenets": [],
                "obligations": [],
                **({"budgets": []} if "budgets" in source else {}),
            }
        if prior:
            comparison = transition(
                prior,
                source,
                config,
                witnesses=witnesses,
                finite=finite,
                execution=workspace.execution() if include_review else None,
                unit=workspace.config["unit"] if include_review else None,
                include_review=include_review,
            )
            comparison["authority"]["comparison_basis"] = (
                "LAST_VERIFIED_SOURCE" if old else "EMPTY_DECLARATION"
            )
        else:
            comparison = {
                "authority": {
                    "relationship": "UNDETERMINED",
                    "assurance": "BASELINE_SOURCE_UNAVAILABLE",
                },
                "changes": {},
                "coverage": {},
            }
        changes = comparison["changes"]
        if resolved.lock:
            comparison["dependency_lock"] = resolved.lock["id"]
        impacts = budget_impacts(workspace, compiled)
        if impacts or compiled.spec.budgets:
            changes["budget_impacts"] = impacts
        prior_manifest = old["manifest"] if old else {}
        changes["artifacts"] = _diff(
            {
                item["name"]: item["digest"]
                for item in prior_manifest.get("artifacts", [])
            },
            {item["name"]: item["digest"] for item in compiled.manifest["artifacts"]},
        )
        changes["capabilities"] = {
            kind: [
                {
                    "rule": rule,
                    "requirement": requirement or None,
                    "capability": capability,
                }
                for rule, requirement, capability in entries
            ]
            for kind, entries in _diff(
                _capabilities(prior_manifest), _capabilities(compiled.manifest)
            ).items()
        }
        if include_review:
            if "review" not in comparison:
                comparison["review"] = {
                    "version": "0.1",
                    "kind": "governance_change_review",
                    "status": "BASELINE_SOURCE_UNAVAILABLE",
                    "authority": {
                        "expansion": "UNKNOWN",
                        "contraction": "UNKNOWN",
                        "review_required": True,
                    },
                    "approval": "REVIEW_EXACT_PLAN_BEFORE_DEPLOYMENT",
                }
            comparison["review"]["affected_artifacts"] = changes["artifacts"]
            comparison["review"]["coverage_gaps"] = gaps
        comparison["coverage"]["new_gaps"] = [
            gap for gap in gaps if gap not in prior_manifest.get("unsupported", ())
        ]
        body = {
            "version": VERSION,
            "kind": "governance_plan",
            "workspace": workspace.identity,
            "declared": declared,
            "provider_config_digest": digest(config),
            "compiler_version": compiled.manifest["compiler_version"],
            "compilation": digest(compiled.manifest),
            "manifest": compiled.manifest,
            "expected_generation": state["generation"],
            "expected_observed": observed,
            "changes": comparison,
            "drift": findings(workspace, state, observed),
            "unsupported": gaps,
            "activation": {
                "status": "BLOCKED" if gaps else "READY",
                "operations": []
                if gaps
                else [
                    "PREPARE_CEDAR",
                    "PREPARE_HARNESS",
                    "SWITCH_GENERATION",
                    "VERIFY_BOTH",
                ],
                "revalidation": [
                    "SOURCE",
                    "PROVIDER_CONFIGURATION",
                    "GENERATION",
                    "OBSERVED_PROVIDER_STATE",
                    "NATIVE_POLICY_LOAD",
                ],
            },
            "approval": {
                "mechanism": "local_explicit",
                "status": "REQUIRES_LOCAL_APPROVAL",
            },
        }
        plan = {"id": digest(body), **body}
        verify_plan(plan)
        store.append(
            record(
                workspace,
                "PLAN_CREATED",
                state["generation"],
                plan=plan,
                artifacts=(plan["compilation"],),
                evidence=(digest(observed),),
                assurance="STRUCTURAL_ANALYSIS",
                detail={"activation": body["activation"]["status"]},
            )
        )
        return plan


def _capabilities(manifest: dict) -> dict:
    return {
        (item["rule"], item.get("requirement", ""), item["capability"]): item
        for item in manifest.get("assignments", ())
    }


def _diff(before: dict, after: dict) -> dict:
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "modified": sorted(
            key for key in before.keys() & after.keys() if before[key] != after[key]
        ),
    }
