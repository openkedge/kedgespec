"""Read-only checks. Runtime observations come from the operator's scoped collector."""

from ..serialization import ValidationError, digest
from .team import now_ms

_GATEWAY = (
    '--workspace "$KS_WORKSPACE" --control "$KS_QUERY_SOCKET" --observer "$KS_OBSERVER"'
)
_RUNTIME = {
    "unknown": (
        "UNKNOWN_OUTCOME",
        "Query the original attempt at the writer. Retain capacity until a terminal result.",
    ),
    "holds": (
        "RETAINED_CAPACITY",
        "Check the original reservation and its release evidence at the writer.",
    ),
    "duties": (
        "PENDING_DUTY",
        'Inspect the original terms with kedgespec external-duty terms "$DUTY_ID" --consumer "$CONSUMER".',
    ),
}


def _identifier(item):
    return item.get("id") if isinstance(item, dict) else item


def _valid(inventory):
    return (
        isinstance(inventory, dict)
        and isinstance(inventory.get("identity"), str)
        and bool(inventory["identity"])
        and type(inventory.get("at_ms")) is int
        and all(
            isinstance(inventory.get(key), list)
            and all(
                isinstance(_identifier(item), str) and _identifier(item).strip()
                for item in inventory[key]
            )
            for key in (*_RUNTIME, "receipts")
        )
    )


def _entries(inventory):
    snapshot = digest(inventory)
    for key in _RUNTIME:
        for index, item in enumerate(inventory[key]):
            ref = digest({"snapshot": snapshot, "collection": key, "index": index})
            yield key, item, ref


def evidence(inventory, reference):
    """Resolve only against the exact retained snapshot, even after its freshness window."""
    if _valid(inventory):
        for key, item, ref in _entries(inventory):
            if ref == reference:
                return {
                    "identity": inventory["identity"],
                    "at_ms": inventory["at_ms"],
                    "collection": key,
                    "id": _identifier(item),
                    "evidence": digest(item),
                    "next": _RUNTIME[key][1],
                }
    raise ValidationError("no matching evidence in this inventory snapshot")


def monitor(group, inventory, operator):
    if not operator.strip():
        raise ValidationError("name the responsible operator")
    head, state = group._stored()
    findings = []

    def add(code, detail, command, **fields):
        findings.append(
            {
                "code": code,
                "operator": operator,
                "address": state["address"],
                "evidence": digest(detail),
                "next": command,
                **fields,
            }
        )

    audit = group.journal.audit()
    if not audit["active"]:
        add("INACTIVE_JOURNAL", audit, "kedgespec team audit")
    proof = group.verify()
    changed = proof["status"] == "JOURNAL_CHANGED"
    drift = "kedgespec binding drift " + _GATEWAY
    if (
        not changed
        and proof["status"] != "IN_SYNC"
        and not proof["observed"].get("verified")
    ):
        observed = proof["observed"]
        if observed.get("writer") != "EXACT":
            add("ADOPTION_UNKNOWN", proof, drift)
        if observed.get("gateway") != "OBSERVED_ADOPTION" and observed.get(
            "diagnostic"
        ) not in (None, "UNVERIFIED_OBSERVATION", "ACKNOWLEDGEMENT_CURRENT"):
            add(observed["diagnostic"], proof, drift)
    try:
        proposed = group.propose()
        if proposed["disposition"] != "NO_CHANGES" and not (
            state["pending"] and proposed["disposition"] == "RECOVERY_REQUIRED"
        ):
            add(
                "DEPLOYMENT_OR_CAPABILITY_DRIFT",
                proposed,
                "kedgespec binding plan " + _GATEWAY,
            )
    except (OSError, ValidationError):
        add("PROVIDER_UNKNOWN", state["inputs"], drift)
    # Reads use independent transactions. A concurrent apply or cutover
    # makes an otherwise clean sample inconclusive.
    latest = group.journal.audit()
    if changed or latest != audit or latest["head"] != head:
        add("JOURNAL_CHANGED", latest, "kedgespec team audit")
    elif state["pending"]:
        add(
            "RECOVERY_REQUIRED",
            proof,
            "kedgespec binding recover " + _GATEWAY + ' --proof "$RECOVERY_PROOF"'
            if audit["active"]
            else "kedgespec team audit",
            plan=state["pending"],
        )
    now = now_ms()
    if (
        not _valid(inventory)
        or inventory["identity"] != state["identity"]
        or not 0 <= now - inventory["at_ms"] < 300000
    ):
        add(
            "RUNTIME_INVENTORY_UNKNOWN",
            state["identity"],
            "kedgespec team monitor "
            + _GATEWAY
            + ' --inventory "$KS_INVENTORY" --operator "$OPERATOR"',
        )
    else:
        for key, item, ref in _entries(inventory):
            command = (
                'kedgespec team evidence --inventory "$KS_INVENTORY" --reference ' + ref
            )
            add(_RUNTIME[key][0], item, command, reference=ref)
            if key == "unknown":
                since = item.get("since_ms") if isinstance(item, dict) else None
                findings[-1]["age_ms"] = (
                    now - since if type(since) is int and 0 <= since <= now else None
                )
            if key == "duties":
                due = item.get("due_at_ms") if isinstance(item, dict) else None
                if type(due) is not int or due <= now:
                    add(
                        "MISSED_DEADLINE" if type(due) is int else "DEADLINE_UNKNOWN",
                        item,
                        command,
                        reference=ref,
                    )
    return {
        "operator": operator,
        "address": state["address"],
        "journal": head,
        "inventory": digest(inventory),
        "checked_at_ms": now,
        "findings": findings,
        "repair": False,
    }
