"""Structured agent-plane bundle and deterministic advisory guidance."""

from __future__ import annotations

from ..compiler.coverage import ProviderConfig
from ..nir import Governance
from ..serialization import canonical_json, digest, validate_structure

BUNDLE = "harness.bundle.json"
GUIDANCE = "harness.guidance.txt"
RULE_GROUPS = ("mandates", "hard_policies", "tenets", "obligations")


_OPERATORS = {
    "and": " and ",
    "or": " or ",
    "eq": " = ",
    "ne": " ≠ ",
    "lt": " < ",
    "le": " ≤ ",
    "gt": " > ",
    "ge": " ≥ ",
    "in": " in ",
}


def _expression(tree: dict) -> str:
    match tree["op"]:
        case "fact":
            return f"fact {tree['name']}"
        case "literal":
            return canonical_json(tree["value"])
        case "action" | "resource":
            return f"{tree['op']}.{tree['field']}"
        case "not":
            return f"not ({_expression(tree['arg'])})"
        case op:
            return (
                "("
                + _OPERATORS[op].join(_expression(arg) for arg in tree["args"])
                + ")"
            )


def _guidance(document: dict, revision: str) -> str:
    lines = [
        f"Advisory agent guidance for governance revision {revision}",
        "Use independent control-plane admission before executing a proposal.",
    ]
    sections = {
        "mandates": "Delegated authority (default deny)",
        "hard_policies": "Mandatory boundaries",
        "tenets": "Discretionary preferences",
        "obligations": "Duties after committed effects",
    }
    for group, heading in sections.items():
        lines.extend(("", heading))
        if not document[group]:
            lines.append("- No rules declared.")
        for rule in document[group]:
            lines.append(f"- {rule['id']} ({rule.get('modality', 'OBLIGATION')})")
            selector = rule.get("selector", rule.get("trigger"))
            if selector:
                for dimension, choices in sorted(selector.items()):
                    lines.append(
                        f"  {dimension.capitalize()} {canonical_json(choices)}"
                    )
            for field, label in (
                ("when", "When"),
                ("condition", "Predicate"),
                ("prefer", "Preferred pattern"),
                ("over", "Compared with"),
            ):
                if field in rule:
                    lines.append(f"  {label} {_expression(rule[field])}")
            for exception in rule.get("exceptions", ()):
                lines.append(f"  Exception {_expression(exception)}")
            for name, label in (
                ("advisory", "Advisory"),
                ("delegated_judgment", "Delegated judgment"),
                ("deviation_justification", "Optional deviation rationale"),
            ):
                if name in rule:
                    lines.append(f"  {label} {rule[name]}")
            for requirement in rule.get("requirements", ()):
                lines.append(f"  Outstanding {requirement['kind']} {requirement['id']}")
                if "payload" in requirement:
                    lines.append(f"    {canonical_json(requirement['payload'])}")
                if "description" in requirement:
                    lines.append(f"    {requirement['description']}")
            if group == "obligations":
                lines.append(
                    f"  Outcome {rule['outcome']} within {rule['deadline_seconds']} seconds"
                )
                lines.append(f"  Responsible {canonical_json(rule['responsible'])}")
                lines.append(f"  Violation disposition {rule['violation_disposition']}")
    return "\n".join(lines) + "\n"


def project(
    document: dict, spec: Governance, provider: ProviderConfig
) -> tuple[dict, str]:
    disclosed = spec.agent_disclosure == "full"
    body = {
        "version": "0.2",
        "governance": {"revision": spec.revision, "digest": spec.digest},
        "provider": provider.id,
        "disclosure": {"agent_plane": spec.agent_disclosure},
        "rule_ids": [rule["id"] for group in RULE_GROUPS for rule in document[group]]
        if disclosed
        else [],
        "nir": document if disclosed else None,
    }
    bundle = {**body, "artifact_digest": digest(body)}
    validate_structure("harness", bundle, "0.2")
    guidance = (
        _guidance(document, spec.revision)
        if disclosed
        else "Advisory agent guidance is restricted by source disclosure policy.\n"
    )
    return bundle, guidance
