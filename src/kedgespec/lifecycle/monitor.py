"""Read-only checks. Runtime observations come from the operator's scoped collector."""

from ..serialization import ValidationError, digest
from .team import now_ms


def monitor(group, inventory, operator):
    if not operator.strip():
        raise ValidationError("name the responsible operator")
    _, state = group._stored()
    findings = []

    def add(code, evidence, command):
        findings.append(
            {
                "code": code,
                "operator": operator,
                "address": state["address"],
                "evidence": digest(evidence),
                "next": command,
            }
        )

    audit = group.journal.audit()
    if not audit["active"]:
        add("INACTIVE_JOURNAL", audit, "kedgespec team audit")
    proof = group.verify()
    if proof["status"] != "IN_SYNC":
        add(
            proof["observed"]["diagnostic"]
            if proof["observed"].get("writer") == "EXACT"
            else "ADOPTION_UNKNOWN",
            proof,
            "kedgespec binding recover"
            if state["pending"]
            else "kedgespec binding drift",
        )
    try:
        proposed = group.propose()
        if proposed["disposition"] != "NO_CHANGES":
            add("DEPLOYMENT_OR_CAPABILITY_DRIFT", proposed, "kedgespec binding plan")
    except (OSError, ValidationError):
        add("PROVIDER_UNKNOWN", state["inputs"], "kedgespec binding drift")
    now = now_ms()
    if (
        inventory.get("identity") != state["identity"]
        or type(inventory.get("at_ms")) is not int
        or not 0 <= now - inventory["at_ms"] < 300000
        or any(
            not isinstance(inventory.get(k), list)
            for k in ("holds", "duties", "unknown", "receipts")
        )
    ):
        add(
            "RUNTIME_INVENTORY_UNKNOWN",
            state["identity"],
            "refresh the scoped collector",
        )
    else:
        for key, code in (
            ("unknown", "UNKNOWN_OUTCOME"),
            ("holds", "RETAINED_CAPACITY"),
            ("duties", "PENDING_DUTY"),
        ):
            for item in inventory[key]:
                add(
                    code,
                    item,
                    "inspect the original receipt and reconcile at its authoritative writer",
                )
                if key == "unknown":
                    since = item.get("since_ms") if isinstance(item, dict) else None
                    findings[-1]["age_ms"] = (
                        now - since if type(since) is int and since <= now else None
                    )
                if key == "duties":
                    due = item.get("due_at_ms") if isinstance(item, dict) else None
                    if type(due) is not int or due <= now:
                        add(
                            "MISSED_DEADLINE"
                            if type(due) is int
                            else "DEADLINE_UNKNOWN",
                            item,
                            "verify the historical duty and escalate",
                        )
    return {
        "operator": operator,
        "address": state["address"],
        "checked_at_ms": now,
        "findings": findings,
        "repair": False,
    }
