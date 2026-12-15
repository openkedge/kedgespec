"""Read-only assessment and migration review of native imports."""

from collections import defaultdict
from pathlib import Path

from ..compiler.planning import transition
from ..nir import load_governance
from ..serialization import digest, validate_structure
from .consistency import analyze


def _rules(document: dict) -> dict:
    return {
        rule["id"]: rule
        for group in ("mandates", "hard_policies", "tenets", "obligations")
        for rule in document.get(group, [])
    }


_REVIEW_AREAS = {
    "proven_inconsistencies": "Review the exact finite witness and confirm the declared gateway-mirroring expectation.",
    "potential_authority_drift": "Compare visibility with intended exposure and independently enforced gateway policy.",
    "potential_discretion_loss": "Confirm whether narrowing the available tool surface is intentional.",
    "unsupported_mappings": "Supply explicit bindings or select a provider covering the unresolved fragment.",
    "unresolved_dynamic_visibility": "Supply an attributable runtime observation for the same tool scope.",
    "revision_discrepancies": "Obtain the deployed revision and compare it with the owner-approved revision.",
    "missing_provenance": "Bind decisions to their native artifact digests and stable rule identifiers.",
    "other_observations": "Review these observations in their assurance scope.",
}
_AREA_BY_LABEL = {
    "PROVEN_INCONSISTENCY": "proven_inconsistencies",
    "POTENTIAL_AUTHORITY_DRIFT": "potential_authority_drift",
    "POTENTIAL_AUTONOMY_LOSS": "potential_discretion_loss",
    "UNRESOLVED_TOOL_VISIBILITY": "unresolved_dynamic_visibility",
    "MISSING_POLICY_MAPPING": "unsupported_mappings",
    "UNRESOLVED_POLICY_MAPPING": "unsupported_mappings",
    "UNSUPPORTED_PROVIDER_SEMANTICS": "unsupported_mappings",
    "UNRESOLVED_RULE_LINK": "unsupported_mappings",
    "INCONSISTENT_DEPLOYMENT_REVISION": "revision_discrepancies",
    "UNRESOLVED_DEPLOYMENT": "revision_discrepancies",
    "UNATTRIBUTABLE_DECISION": "missing_provenance",
}


def _consolidate(
    report: dict, gateway: dict, harness: dict, inventory: dict | None
) -> dict:
    areas: dict[str, list[int]] = {name: [] for name in _REVIEW_AREAS}
    for index, finding in enumerate(report["findings"]):
        area = _AREA_BY_LABEL.get(finding["assurance"]) or _AREA_BY_LABEL.get(
            finding["kind"], "other_observations"
        )
        areas[area].append(index)
    bindings = gateway["bindings"]
    catalog_source = harness["provenance"]
    return {
        "version": "0.1",
        "summary": {
            "status": report["status"],
            "compared_cases": report["cases"],
            "total_findings": len(report["findings"]),
            "counts": {area: len(indices) for area, indices in areas.items()},
            **({"reason": report["reason"]} if report.get("reason") else {}),
        },
        "source_artifacts": {
            "gateway": [
                {"name": row["name"], "digest": row["digest"]}
                for row in gateway["sources"]
            ],
            "bindings_digest": digest(bindings),
            "tool_catalog": catalog_source,
            "tool_catalog_content_digest": digest(harness["tools"]),
            "tool_revision": harness.get("source_revision"),
            "reported_inventory_digest": digest(inventory)
            if inventory is not None
            else None,
        },
        "scope_assumptions": {
            "visibility_expectation": harness["expectation"],
            "observation_basis": "Saved tool exposure and native gateway responses on the finite declared mappings.",
            "mapped_principals": sorted(
                {row["bind"] for row in bindings["principals"]}
            ),
            "mapped_resources": sorted({row["bind"] for row in bindings["resources"]}),
            "mapped_actions_and_scopes": [
                {"action": action, "scope": scope}
                for action, scope in sorted(
                    {(row["bind"], row["scope"]) for row in bindings["actions"]}
                )
            ],
            "mapped_boolean_facts": sorted(bindings["facts"].values()),
            "limitations": [
                "Exposure describes what the catalog presents. Gateway authorization and protected effect admission are separate.",
                "Reported deployment observations are attributed and require independent verification.",
                "Use these findings within the mapped finite domain and selected exposure expectation.",
            ],
        },
        "finding_indexes": areas,
        "suggested_next_steps": [
            {"category": key, "action": _REVIEW_AREAS[key]}
            for key, indices in areas.items()
            if indices
        ]
        + (
            []
            if inventory is not None
            else [
                {
                    "category": "missing_provenance",
                    "action": "Supply reported revision and decision provenance with --inventory when available.",
                }
            ]
        ),
    }


def assess(
    gateway: dict,
    harness: dict,
    *,
    inventory: dict | None = None,
    intended: dict | None = None,
    providers: dict | None = None,
    opa_binary: Path | None = None,
) -> dict:
    result = analyze(gateway, harness, opa_binary=opa_binary)
    source = gateway["candidate"]
    imported = _rules(source) if source else {}
    findings = result["findings"]
    findings.extend(
        {"kind": "UNRESOLVED_POLICY_MAPPING", "assurance": "INCOMPLETE", **item}
        for item in result.get("unresolved", ())
    )
    duplicates = defaultdict(list)
    modalities = defaultdict(lambda: defaultdict(list))
    for key, rule in imported.items():
        duplicates[digest({k: value for k, value in rule.items() if k != "id"})].append(
            key
        )
        modalities[digest(rule["selector"])][rule["modality"]].append(key)
    for group in duplicates.values():
        if len(group) > 1:
            findings.append(
                {
                    "kind": "DUPLICATED_RULE",
                    "assurance": "STRUCTURAL_MATCH",
                    "rules": sorted(group),
                }
            )
    for group in modalities.values():
        if group["MAY"] and group["MUST_NOT"]:
            findings.append(
                {
                    "kind": "OPPOSED_RULE_REPRESENTATIONS",
                    "assurance": "SAME_SELECTOR",
                    "mandates": sorted(group["MAY"]),
                    "prohibitions": sorted(group["MUST_NOT"]),
                }
            )
    result["review_status"] = "UNAPPROVED_REVIEW"
    result["source_digests"] = [item["digest"] for item in gateway["sources"]]
    result["reported_tool_approvals"] = [
        {"tool": tool["id"], **tool["approval"]}
        for tool in harness["tools"]
        if "approval" in tool
    ]

    if intended is not None:
        load_governance(intended)
    if inventory is not None:
        validate_structure("assessment-inventory", inventory)
        provenance = {
            row["candidate_rule"]: row["digest"] for row in gateway["provenance"]
        }
        findings.extend(_inventory(inventory, intended, imported, provenance))
    if source and intended is not None and providers is not None:
        plan = transition(source, intended, providers, finite=True)
        result["migration"] = {
            "status": "REVIEW_REQUIRED",
            "provider_config_digest": digest(providers),
            **plan,
        }
        new_rules = _rules(intended)
        result["migration"]["new_requirements"] = [
            {"rule": item["rule"], **req}
            for item in plan["changes"]["execution_requirements"]["added"]
            for req in new_rules[item["rule"]].get("requirements", ())
            if req["id"] == item["requirement"]
        ]
        for gap in plan["coverage"]["unresolved"]:
            findings.append(
                {
                    "kind": "UNSUPPORTED_PROVIDER_SEMANTICS",
                    "assurance": "STATIC_COVERAGE_GAP",
                    "requirement": gap,
                }
            )
    elif intended is not None:
        result["migration"] = {
            "status": "UNDETERMINED",
            "reason": "A resolved import and provider configuration are required.",
        }
    result["assessment"] = _consolidate(result, gateway, harness, inventory)
    return result


def _inventory(
    inventory: dict, intended: dict | None, imported: dict, provenance: dict
) -> list[dict]:
    findings = []
    for item in inventory.get("deployments", []):
        if item["observed"] is None:
            findings.append(
                {"kind": "UNRESOLVED_DEPLOYMENT", "assurance": "INCOMPLETE", **item}
            )
        elif item["observed"] != item["intended"]:
            findings.append(
                {
                    "kind": "INCONSISTENT_DEPLOYMENT_REVISION",
                    "assurance": "REPORTED_MISMATCH",
                    **item,
                }
            )
    for item in inventory.get("decisions", []):
        if (
            not item.get("artifact")
            or not item.get("rules")
            or any(
                ident not in imported or provenance.get(ident) != item["artifact"]
                for ident in item["rules"]
            )
        ):
            findings.append(
                {"kind": "UNATTRIBUTABLE_DECISION", "assurance": "INCOMPLETE", **item}
            )
    wanted = _rules(intended or {})
    for item in inventory.get("rule_links", []):
        left, right = wanted.get(item["intended"]), imported.get(item["imported"])
        if left is None or right is None:
            findings.append(
                {"kind": "UNRESOLVED_RULE_LINK", "assurance": "INCOMPLETE", **item}
            )
        elif left.get("modality") in {"SHOULD", "SHOULD_NOT"} and right.get(
            "modality"
        ) in {"MAY", "MUST", "MUST_NOT"}:
            findings.append(
                {
                    "kind": "MODALITY_CONFUSION",
                    "assurance": "DECLARED_MAPPING_MISMATCH",
                    **item,
                }
            )
    return findings


def render(report: dict) -> str:
    lines = [f"Assessment {report['status']}", f"Compared cases {report['cases']}"]
    if report.get("reason"):
        lines.append(report["reason"])
    assessment = report.get("assessment", {})
    if assessment:
        sources = assessment["source_artifacts"]
        lines.append(
            "Gateway sources "
            + ", ".join(
                f"{row['name']} ({row['digest']})" for row in sources["gateway"]
            )
        )
        lines.append("Tool catalog " + str(sources["tool_catalog"]))
        scope = assessment["scope_assumptions"]
        lines.append(f"Visibility expectation {scope['visibility_expectation']}")
        lines.append(scope["limitations"][0])
        lines.extend(
            f"{area.replace('_', ' ').capitalize()} {count}"
            for area, count in assessment["summary"]["counts"].items()
            if count
        )
    for item in report["findings"]:
        detail = ", ".join(
            f"{key}={value}"
            for key, value in item.items()
            if key not in ("kind", "assurance")
        )
        lines.append(f"{item['kind']} [{item['assurance']}] {detail}")
    if migration := report.get("migration"):
        lines.append(f"Migration {migration['status']}")
        for category, changes in migration.get("changes", {}).items():
            if any(changes.values()):
                lines.append(f"  {category}: {changes}")
        for witness in migration.get("authority", {}).get("witnesses", ()):
            lines.append(
                f"  {witness['direction']} {witness['before']['id']} -> {witness['after']['id']}"
            )
    if assessment.get("suggested_next_steps"):
        lines.append("Suggested next steps")
        lines.extend(f"  {row['action']}" for row in assessment["suggested_next_steps"])
    return "\n".join(lines)
