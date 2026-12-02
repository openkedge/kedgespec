"""Compare imported tool visibility and native gateway authority on a finite mapped domain."""

from itertools import product
from pathlib import Path

from cedarpy import Decision, PolicySet, is_authorized

from ..case import load_case
from ..evaluation import evaluate
from ..judgments import JudgmentType, Verdict
from ..nir import load_governance
from ..serialization import ValidationError
from . import cedar as cedar_importer
from . import rego
from .harness import validate as validate_harness

_LIMIT = 4096
_STAMP = "2000-01-01T00:00:00Z"


def _matches(tool: dict, action: dict) -> bool:
    return tool["action"] == action["type"] and all(
        "*" in tool[group] or action[field] in tool[group]
        for group, field in (
            ("principals", "principal"),
            ("resources", "resource"),
            ("scopes", "scope"),
        )
    )


def _entity(value: dict) -> dict:
    return {"type": value["entity_type"], "id": value["id"]}


def analyze(gateway: dict, harness: dict, *, opa_binary: Path | None = None) -> dict:
    if not isinstance(gateway, dict) or not isinstance(harness, dict):
        raise ValidationError("consistency analysis requires two saved import objects")
    kind = gateway.get("kind")
    if (
        kind not in {"cedar_import", "rego_import"}
        or harness.get("kind") != "harness_import"
    ):
        raise ValidationError("consistency analysis requires two saved import reports")
    if (
        not {"sources", "bindings"} <= gateway.keys()
        or not {"tools", "expectation", "provenance"} <= harness.keys()
    ):
        raise ValidationError(
            "an import report is missing source, bindings or tool data"
        )
    validate_harness(
        {
            "version": "0.3",
            "expectation": harness["expectation"],
            "tools": harness["tools"],
            **{
                key: harness[key]
                for key in ("framework", "source_revision")
                if key in harness
            },
        }
    )
    importer = cedar_importer if kind == "cedar_import" else rego
    checked = importer.project(gateway["sources"], gateway["bindings"])
    if checked != gateway:
        raise ValidationError(
            "saved policy import differs from its source and mappings"
        )
    result: dict = {
        "version": "0.3",
        "status": "COMPARED_FINITE_DOMAIN",
        "cases": 0,
        "findings": [],
        "provenance": {
            kind.removesuffix("_import"): gateway["provenance"],
            "harness": harness["provenance"],
        },
    }
    if gateway["candidate"] is None:
        result["status"] = "UNDETERMINED"
        result["unresolved"] = gateway["unresolved"]
        return result
    spec = load_governance(gateway["candidate"])
    source = gateway["bindings"]
    mapped = {
        group: {item["bind"] for item in source[group]}
        for group in ("principals", "resources", "actions")
    }
    action_scopes = {(item["bind"], item["scope"]) for item in source["actions"]}
    for tool in harness["tools"]:
        missing = (
            tool["action"] not in mapped["actions"]
            or any(
                (tool["action"], scope) not in action_scopes
                for scope in tool["scopes"]
                if scope != "*"
            )
            or any(
                value not in mapped[group]
                for group in ("principals", "resources")
                for value in tool[group]
                if value != "*"
            )
        )
        if missing:
            result["findings"].append(
                {
                    "kind": "MISSING_POLICY_MAPPING",
                    "assurance": "INCOMPLETE",
                    "tool": tool["id"],
                }
            )
    count = (
        len(source["principals"])
        * len(source["actions"])
        * len(source["resources"])
        * 2 ** len(source["facts"])
    )
    if count == 0 or count > _LIMIT:
        result.update(
            status="UNDETERMINED",
            reason="The mapped comparison domain is empty or exceeds 4096 cases.",
        )
        return result
    facts = sorted(source["facts"].items())
    cases = []
    for principal, action, resource, values in product(
        source["principals"],
        source["actions"],
        source["resources"],
        product((False, True), repeat=len(facts)),
    ):
        proposal = {
            "principal": principal["bind"],
            "type": action["bind"],
            "resource": resource["bind"],
            "scope": action["scope"],
        }
        context = {
            external: value for (external, _), value in zip(facts, values, strict=True)
        }
        observations = [
            {"id": fact, "fact": fact, "value": context[external]}
            for external, fact in facts
        ]
        cases.append(
            (
                proposal,
                observations,
                {
                    "principal": _entity(principal),
                    "action": _entity(action),
                    "resource": _entity(resource),
                    "context": context,
                },
            )
        )

    if kind == "cedar_import":
        native = PolicySet.from_str(
            "\n".join(part["text"] for part in gateway["sources"])
        )
        comparisons = []
        for _, _, request in cases:
            decision = is_authorized(request, native, [])
            valid = not decision.diagnostics.errors and decision.decision in (
                Decision.Allow,
                Decision.Deny,
            )
            comparisons.append(
                (
                    decision.decision is Decision.Allow if valid else None,
                    sorted(decision.diagnostics.reasons),
                )
            )
    else:
        try:
            values = rego.decisions(
                gateway["sources"][0]["text"],
                [
                    {
                        "action": proposal,
                        "facts": {
                            entry["fact"]: entry["value"] for entry in observations
                        },
                    }
                    for proposal, observations, _ in cases
                ],
                opa_binary,
            )
        except ValidationError as exc:
            result.update(status="UNDETERMINED", reason=str(exc))
            return result
        comparisons = [(allowed, []) for allowed in values]

    for (proposal, observations, _), (allowed, native_ids) in zip(
        cases, comparisons, strict=True
    ):
        case = load_case(
            {
                "version": "0.2",
                "action": proposal,
                "snapshot": {
                    "id": "import-witness",
                    "at": _STAMP,
                    "observations": observations,
                },
            }
        )
        reference = next(
            item
            for item in evaluate(spec, case)
            if item.type is JudgmentType.AUTHORIZATION
        )
        result["cases"] += 1
        if allowed is None or allowed != (reference.verdict is Verdict.AUTHORIZED):
            result["status"] = "UNDETERMINED"
            result["findings"].append(
                {
                    "kind": "SEMANTIC_RELATIONSHIP_UNDETERMINED",
                    "assurance": "INCOMPLETE",
                    "action": proposal,
                    "facts": {entry["fact"]: entry["value"] for entry in observations},
                }
            )
            continue
        matching = [item for item in harness["tools"] if _matches(item, proposal)]
        visible = any(tool["exposed"] is True for tool in matching)
        if not visible and any(tool["exposed"] is None for tool in matching):
            result["findings"].append(
                {
                    "kind": "UNRESOLVED_TOOL_VISIBILITY",
                    "assurance": "INCOMPLETE",
                    "action": proposal,
                    "tools": sorted(tool["id"] for tool in matching),
                }
            )
            continue
        if visible == allowed:
            continue
        expectation = harness["expectation"]
        if visible:
            kind = "AUTHORITY_DRIFT"
            assurance = (
                "PROVEN_INCONSISTENCY"
                if expectation == "mirror_gateway"
                else "POTENTIAL_AUTHORITY_DRIFT"
            )
        else:
            kind = "DISCRETION_LOSS"
            assurance = {
                "narrower_scope": "INTENTIONAL_NARROWING",
                "mirror_gateway": "PROVEN_INCONSISTENCY",
                "unspecified": "POTENTIAL_AUTONOMY_LOSS",
            }[expectation]
        result["findings"].append(
            {
                "kind": kind,
                "assurance": assurance,
                "action": proposal,
                "facts": {entry["fact"]: entry["value"] for entry in observations},
                "harness": {
                    "visible": visible,
                    "tools": sorted(item["id"] for item in matching),
                },
                "gateway": {
                    "decision": "ALLOW" if allowed else "DENY",
                    "rules": list(reference.rule_references),
                    "native_policy_ids": native_ids,
                },
            }
        )
    return result
