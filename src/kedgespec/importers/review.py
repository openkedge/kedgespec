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
        result["migration"] = {"status": "REVIEW_REQUIRED", **plan}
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
    return "\n".join(lines)
