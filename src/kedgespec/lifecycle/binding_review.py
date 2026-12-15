"""Offline inspection of saved gateway plans. Apply always reobserves the targets."""

import re

from ..serialization import ValidationError, canonical_json, digest
from .bindings import ACTIONS, GatewayGroup

STOPPED = {"BLOCKED", "RECOVERY_REQUIRED"}


def verify_saved(plan):
    """Check the saved content and consistency of the displayed observation."""
    if plan.get("id") != digest({k: v for k, v in plan.items() if k != "id"}):
        raise ValidationError("binding plan identity mismatch")
    try:
        action = plan["disposition"]
        workspace, inputs = plan["workspace"], plan["inputs"]
        binding, declared = inputs["binding"], plan["declared"]
        if (
            plan["version"] != "1"
            or plan["kind"] != "binding_plan"
            or plan["contract"] != GatewayGroup.contract
            or action not in ACTIONS | STOPPED | {"NO_CHANGES"}
            or type(plan["generation"]) is not int
            or plan["generation"] < 0
            or not re.fullmatch(r"[a-zA-Z0-9_-]+(/[a-zA-Z0-9_-]+){2}", plan["address"])
            or plan["address"] != binding["address"]
            or (
                inputs["lock"] is not None
                and not re.fullmatch("sha256:[0-9a-f]{64}", inputs["lock"])
            )
            or plan["address"].split("/")[0] != workspace["environment"]
            or plan["owner"] != workspace["owner"]
            or declared["owner"] != plan["owner"]
            or declared["unit"] != workspace["unit"]
            or inputs["governance"] != {k: declared[k] for k in ("digest", "revision")}
            or any(
                not re.fullmatch("sha256:[0-9a-f]{64}", pin)
                for pin in (
                    workspace["config_digest"],
                    inputs["execution"],
                    inputs["providers"],
                    plan["compilation"],
                    plan["identity"],
                    declared["digest"],
                )
            )
            or (action in STOPPED) != (plan["reason"] is not None)
        ):
            raise ValidationError("inconsistent gateway plan")
        if "adoption" in plan and (
            plan["adoption"]["mode"] != "ADOPT_ONLY"
            or action not in STOPPED | {"ADOPT", "NO_CHANGES"}
            or (action not in STOPPED and plan["adoption"]["differences"] != [])
        ):
            raise ValidationError("inconsistent adoption-only plan")
        if action in STOPPED:
            return
        observed, gateway = plan["observed"], plan["gateway"]
        if (
            plan["writer"]["id"] != binding["publication"]
            or observed["writer"] != "EXACT"
            or not re.fullmatch("sha256:[0-9a-f]{64}", observed["writer_evidence"])
            or (action == "MOVE") != ("move_from" in plan)
            or (action == "HANDOFF") != ("handoff" in plan)
            or observed["installed"] != plan["prior_installation"]
            or not re.fullmatch("[0-9a-f]{64}", gateway["installation_digest"])
            or (action in {"ADOPT", "CREATE"}) != (plan["generation"] == 0)
            or (action == "CREATE") != (plan["prior_installation"] is None)
            or (
                action in {"UPDATE", "CREATE"}
                and gateway["expected_installation"] != plan["prior_installation"]
            )
            or (
                action not in {"UPDATE", "CREATE"}
                and (
                    observed["verified"] is not True
                    or observed["gateway"] != "OBSERVED_ADOPTION"
                    or observed["installed"] != gateway["installation_digest"]
                    or observed["diagnostic"] != "ACKNOWLEDGEMENT_CURRENT"
                    or type(observed["valid_until_ms"]) is not int
                    or not observed["acknowledgement"]
                )
            )
        ):
            raise ValidationError("inconsistent gateway or writer observation")
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValidationError("malformed gateway plan") from exc


def render_saved(plan):
    verify_saved(plan)
    lines = [
        f"{plan['disposition']}  {canonical_json(plan['address'])}",
        f"Plan  {plan['id']}",
        f"Generation  {plan['generation']}  Owner  {canonical_json(plan['owner'])}",
        f"Compilation  {plan['compilation']}",
        "Saved observations only. Apply rechecks the journal, gateway and writer.",
    ]
    for key in (
        "backend",
        "journal",
        "adoption",
        "move_from",
        "handoff",
        "prior_installation",
        "reason",
    ):
        if plan.get(key) is not None:
            lines.append(f"{key}  {canonical_json(plan[key])}")
    for key, fields in (
        ("gateway", ("installation_digest", "id")),
        ("writer", ("tenant", "resource", "authority")),
        ("observed", ("writer", "gateway", "diagnostic", "valid_until_ms")),
        ("protections", ("lost", "runtime_liabilities", "visibility", "retirement")),
    ):
        data = plan.get(key)
        if isinstance(data, dict):
            lines.extend(
                f"{key}.{field}  {canonical_json(data[field])}"
                for field in fields
                if field in data
            )
    return "\n".join(lines)
