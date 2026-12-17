"""Deterministic plans that bind desired source, provider state, and deployment generation."""

from pathlib import Path

from ..adapters.harness import BUNDLE
from ..compiler.pipeline import SOURCE, Compilation, compile_governance
from ..compiler.planning import compare, projection_changes
from ..execution.aggregate import plan_impacts
from ..language import Resolution, resolve
from ..nir import load_governance
from ..serialization import ValidationError, digest, read_document, validate_structure
from .drift import findings
from .providers import inspect
from .records import record
from .review import annotate, deployed_fingerprint, locations, pending_duties
from .state import StateStore
from .workspace import Workspace

PLAN_VERSION = "0.4"
ACTIVATIONS = {"CREATE", "UPDATE", "REPAIR"}
OPERATIONS = ("PREPARE_CEDAR", "PREPARE_HARNESS", "SWITCH_GENERATION", "VERIFY_BOTH")


def deployment_inputs(plan: dict) -> dict:
    return {
        "workspace": plan["workspace"]["config_digest"],
        "providers": plan["provider_config_digest"],
        "dependency_lock": plan["changes"].get("dependency_lock"),
    }


def input_changes(store: StateStore, state: dict, plan: dict) -> list[str]:
    previous = state["deployed"]
    if previous is None:
        return []
    verified = store.verification(previous).get("inputs")
    if verified is None:
        return ["UNRECORDED_INPUTS"]
    return [
        key
        for key, value in deployment_inputs(plan).items()
        if verified.get(key) != value
    ]


def disposition(state: dict, plan: dict) -> str:
    """Classify revalidated inputs and observations under the workspace lock."""
    if state["pending"] is not None:
        return "RECOVERY_REQUIRED"
    if plan["unsupported"]:
        return "BLOCKED"
    previous = state["deployed"]
    if previous is None:
        return "CREATE"
    observed = plan["expected_observed"]
    if (
        plan["drift"]
        or observed != previous["verified_observed"]
        or observed["pointer"] != previous["pointer"]
        or any(item["status"] != "LOADED" for item in observed["providers"])
    ):
        return "REPAIR"
    if (
        previous["manifest"] != plan["manifest"]
        or previous["declared"] != plan["declared"]
        or previous["pointer"]["compilation"] != plan["compilation"]
        or plan["changes"]["changes"]["inputs"]
    ):
        return "UPDATE"
    return "NO_CHANGES"


def _statuses(action: str) -> tuple[str, str]:
    if action in ACTIVATIONS:
        return "READY", "REQUIRES_LOCAL_APPROVAL"
    if action == "NO_CHANGES":
        return "NO_CHANGES", "NOT_REQUIRED"
    return "BLOCKED", "BLOCKED"


def verify_plan(plan: dict) -> None:
    if isinstance(plan, dict) and plan.get("version") == "0.3":
        raise ValidationError(
            "this saved v0.3 plan requires replanning before approval or apply"
        )
    validate_structure("governance-plan", plan, PLAN_VERSION)
    if not isinstance(plan["changes"].get("review", {}), dict):
        raise ValidationError("malformed plan review")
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

    action = plan["disposition"]
    activation, approval = _statuses(action)
    coverage = plan["changes"]["coverage"]
    if (
        plan["activation"]["status"] != activation
        or plan["approval"]["status"] != approval
        or plan["activation"]["operations"]
        != (list(OPERATIONS) if action in ACTIVATIONS else [])
        or bool(plan["unsupported"]) != (activation == "BLOCKED")
        or any(
            gap not in plan["unsupported"] for gap in plan["manifest"]["unsupported"]
        )
        or coverage["after"] != plan["manifest"]["deployment_status"]
        or coverage["unresolved"] != plan["unsupported"]
        or (
            action == "NO_CHANGES"
            and (plan["drift"] or plan["changes"]["changes"]["inputs"])
        )
    ):
        raise ValidationError(
            "saved plan disposition is inconsistent with deployment facts"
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


def reviewed_compilation(workspace: Workspace, plan: dict) -> Compilation:
    """Resolve the saved input identities, including pins absent from the artifacts."""
    if (
        workspace.identity != plan["workspace"]
        or Workspace.load(workspace.root).identity != workspace.identity
    ):
        raise ValidationError("STALE_PLAN: workspace configuration changed")
    _, providers, compiled, resolved = desired(workspace)
    if (
        digest(providers) != plan["provider_config_digest"]
        or compiled.spec.digest != plan["declared"]["digest"]
        or compiled.manifest != plan["manifest"]
        or (resolved.lock["id"] if resolved.lock else None)
        != plan["changes"].get("dependency_lock")
    ):
        raise ValidationError(
            "STALE_PLAN: source, provider or dependency inputs changed"
        )
    return compiled


def budget_impacts(workspace: Workspace, compiled: Compilation) -> list[dict]:
    configuration = compiled.manifest.get("execution", {}).get("configuration", {})
    return plan_impacts(
        workspace.path("state_dir") / "restart.sqlite",
        compiled.spec,
        contraction=configuration.get("capacity_contraction", "reject"),
    )


def compatibility(
    workspace: Workspace, compiled: Compilation, impacts: list[dict]
) -> list[dict]:
    gaps = list(compiled.manifest["unsupported"])
    if not compiled.ready:
        return gaps
    for impact in impacts:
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
        impacts = budget_impacts(workspace, compiled)
        gaps = compatibility(workspace, compiled, impacts)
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
        prior_manifest = old["manifest"] if old else {}
        if prior:
            comparison = compare(
                prior,
                source,
                load_governance(prior),
                prior_manifest,
                compiled,
                witnesses=witnesses,
                finite=finite,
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
                "changes": projection_changes(prior_manifest, compiled.manifest),
            }
        comparison["coverage"] = {
            "basis": "LAST_VERIFIED_MANIFEST" if old else "NO_DEPLOYMENT",
            "before": prior_manifest.get("deployment_status"),
            "after": compiled.manifest["deployment_status"],
            "unresolved": gaps,
        }
        changes = comparison["changes"]
        if resolved.lock:
            comparison["dependency_lock"] = resolved.lock["id"]
        if impacts or compiled.spec.budgets:
            changes["budget_impacts"] = impacts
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
            review = comparison["review"]
            verification = store.verification(old) if old else {}
            review["baseline_inputs"] = deployed_fingerprint(old, verification)
            if "rules" in review:
                annotate(
                    review,
                    verification.get("locations", {}),
                    locations(resolved),
                )
            review["pending_duties"] = pending_duties(workspace)
            review["adoption"] = [
                {"target": row["target"], "status": row["status"]}
                for row in observed["providers"]
            ]
            comparison["review"]["affected_artifacts"] = changes["artifacts"]
            comparison["review"]["coverage_gaps"] = gaps
        comparison["coverage"]["new_gaps"] = [
            gap for gap in gaps if gap not in prior_manifest.get("unsupported", ())
        ]
        body = {
            "version": PLAN_VERSION,
            "kind": "governance_plan",
            "workspace": workspace.identity,
            "declared": declared,
            "provider_config_digest": digest(config),
            "compiler_version": compiled.manifest["compiler_version"],
            "compilation": digest(compiled.manifest),
            "manifest": compiled.manifest,
            "locations": locations(resolved),
            "expected_generation": state["generation"],
            "expected_observed": observed,
            "changes": comparison,
            "drift": findings(workspace, state, observed),
            "unsupported": gaps,
        }
        changes["inputs"] = input_changes(store, state, body)
        action = disposition(state, body)
        activation, approval = _statuses(action)
        body["disposition"] = action
        body["activation"] = {
            "status": activation,
            "operations": list(OPERATIONS) if action in ACTIVATIONS else [],
            "revalidation": [
                "SOURCE",
                "PROVIDER_CONFIGURATION",
                "GENERATION",
                "OBSERVED_PROVIDER_STATE",
                "NATIVE_POLICY_LOAD",
            ],
        }
        body["approval"] = {"mechanism": "local_explicit", "status": approval}
        if include_review and action not in ACTIVATIONS:
            comparison["review"]["approval"] = approval
        plan = {"id": digest(body), **body}
        verify_plan(plan)
        if action == "NO_CHANGES":
            reviewed_compilation(workspace, plan)
        store.append(
            record(
                workspace,
                "PLAN_CREATED",
                state["generation"],
                plan=plan,
                artifacts=(plan["compilation"],),
                evidence=(digest(observed),),
                assurance="STRUCTURAL_ANALYSIS",
                detail={"activation": activation, "disposition": action},
            )
        )
        return plan


def render(plan: dict) -> str:
    """Summarize the saved workspace plan without inspecting live providers."""
    verify_plan(plan)
    workspace = plan["workspace"]
    comparison = plan["changes"]
    changes = comparison["changes"]
    lines = [
        f"{plan['disposition']}  {workspace['unit']} / {workspace['environment']}",
        f"Plan {plan['id']}",
        f"Generation {plan['expected_generation']}  Desired revision {plan['declared']['revision']}",
        f"Compiled profile {plan['manifest']['deployment_status']}",
    ]
    for name in changes["inputs"]:
        if name == "UNRECORDED_INPUTS":
            lines.append(
                "Prior deployment predates input tracking. Review once to establish the baseline."
            )
        else:
            lines.append(f"Deployment input changed  {name}")
    if comparison["authority"]["assurance"] == "BASELINE_SOURCE_UNAVAILABLE":
        lines.append("Prior source unavailable. Authority changes are unknown.")
    if review := comparison.get("review"):
        authority = review["authority"]
        lines.append(
            f"Snapshot authority  expansion {authority['expansion']}  contraction {authority['contraction']}"
        )
        for target in review.get("adoption", []):
            lines.append(f"Adoption  {target['target']}  {target['status']}")
        for item in review.get("pending_duties", []):
            lines.append(
                f"Duty {item['rule']}  {item['state']}  count {item['count']}  earliest {item['earliest_deadline']}"
            )
        for row in review.get("rules", []):
            for side in ("before", "after"):
                rule = row[side]
                if not rule:
                    continue
                location = row.get("location", {}).get(side)
                origin = (
                    f"{location['path']}:{location['line']}"
                    if location
                    else "location unavailable"
                )
                selector = rule.get("selector", rule.get("trigger", {}))
                scope = " ".join(
                    f"{key}={','.join(value)}" for key, value in selector.items()
                )
                lines.append(f"{row['rule']} {side}  {origin}  {scope}".rstrip())
                if row["group"] == "budgets":
                    lines.append(
                        f"  Limit {rule['limit']} {rule['unit']}  scope {rule['scope']}"
                    )
        for row in review.get("execution_requirements", []):
            for side in ("before", "after"):
                if req := row[side]:
                    lines.append(
                        f"{row['rule']} / {req['id']} {side}  {req['kind']}  {req.get('payload', {})}"
                    )
        if review.get("preference_only"):
            lines.append("Only preferences changed in the declaration.")
    else:
        lines.append(f"Snapshot authority  {comparison['authority']['relationship']}")
    authority = comparison["authority"]
    if domain := authority.get("finite_comparison"):
        limit = f"  limit {domain['limit']}" if "limit" in domain else ""
        lines.append(
            f"Finite comparison  {domain['status']}  {domain['cases']} cases{limit}"
        )
    for witness in authority.get("witnesses", ()):
        if "case" in witness:
            action = witness["case"]["action"]
            lines.append(
                f"  {witness['direction']}  {action['principal']}  {action['type']}  "
                f"{action['resource']}  {action['scope']}"
            )
    for group in (
        "mandates",
        "hard_policies",
        "tenets",
        "obligations",
        "budgets",
        "artifacts",
    ):
        for change, names in changes.get(group, {}).items():
            if names:
                lines.append(f"{group} {change}  {', '.join(names)}")
    for change, entries in changes.get("execution_requirements", {}).items():
        for entry in entries:
            lines.append(
                f"Requirement {change}  {entry['rule']} / {entry['requirement']}"
            )
    for impact in changes.get("budget_impacts", ()):
        lines.append(
            f"Budget {impact['budget']}  committed {impact['committed']}  "
            f"reserved {impact['reserved']}  desired limit {impact['desired_limit']}"
        )
    for finding in plan["drift"]:
        lines.append(
            f"{finding['kind']}  {finding['provider']}  {finding.get('artifact') or finding['detail']}"
        )
    for gap in plan["unsupported"]:
        lines.append(f"{gap['code']}  {gap['rule']}  {gap['detail']}")
    lines.append(f"Deployment approval  {plan['approval']['status']}")
    return "\n".join(lines)
