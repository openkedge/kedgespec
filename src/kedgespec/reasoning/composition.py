"""Attributable relationships for already verified external observations."""

from ..execution.profiles import identity
from ..serialization import ValidationError


def composition_trace(
    original, result, *, successor=None, witnesses=None, accounting=None, credit=None
):
    """Build a typed native evidence trace. This graph conveys no execution authority."""
    value = original.value
    operation, request, context = (
        value["operation"],
        value["original"],
        value["context"],
    )
    nodes = []

    def add(kind, native, evidence, *dependencies):
        body = {
            "kind": kind,
            "native_id": native,
            "evidence": evidence,
            "depends_on": list(dependencies),
            "operation": operation["digest"],
        }
        record = {"id": identity("external-composition-evidence", body), **body}
        nodes.append(record)
        return record["id"]

    attempt = add(
        "original_attempt",
        request["attempt_id"],
        {
            "grant": request["grant_digest"],
            "root": request["root_id"],
            "proposal": context["proposal_digest"],
            "authority": context["authority"],
            "resource": request["resource"],
        },
    )
    proof = result.get("proof")
    terminal = None
    if result["disposition"] == "TERMINAL_NON_COMMIT":
        terminal = add("terminal_proof", proof["id"], proof, attempt)
        add(
            "superseded_attempt" if successor else "terminally_fenced_attempt",
            request["attempt_id"],
            proof["id"],
            terminal,
            attempt,
        )
    elif result["disposition"] == "COMMITTED":
        add("historical_effect", request["attempt_id"], result["receipt"], attempt)
    elif result["disposition"] == "UNKNOWN":
        add(
            "original_outcome_unknown",
            request["attempt_id"],
            "retain_native_liability",
            attempt,
        )
    else:
        raise ValidationError("unknown external disposition")
    if successor is not None:
        if terminal is None or successor["lineage"]["resolution"] != proof:
            raise ValidationError("successor lineage has no matching terminal proof")
        native = successor["lineage"]["successor"]
        add("successor_operation", native["proposal_digest"], successor, terminal)
    if witnesses is not None:
        if (
            result["disposition"] != "COMMITTED"
            or result["receipt"] != witnesses["native_receipt"]
        ):
            raise ValidationError("witness consumption requires its historical effect")
        selected = add(
            "verified_witness_set", witnesses["set"]["id"], witnesses["set"], attempt
        )
        for member in witnesses["consumed"]:
            add("consumed_witness", member, witnesses["native_receipt"], selected)
    if accounting and "hold" in accounting:
        hold = accounting["hold"]
        hold_node = add(
            "outstanding_liability"
            if accounting["status"] == "reserved"
            else "provider_liability",
            hold["id"],
            accounting,
            attempt,
        )
        if accounting["status"] == "terminal" and terminal:
            add("released_capacity", hold["id"], hold["quantity"], terminal, hold_node)
        if credit is not None:
            if (
                credit["recovery"]["original_hold"] != hold["id"]
                or accounting["status"] != "recovered"
            ):
                raise ValidationError(
                    "recovery credit does not refer to this liability"
                )
            entry = add("verified_recovery_credit", credit["id"], credit, hold_node)
            add("released_capacity", credit["id"], credit["quantity"], entry, hold_node)
    body = {
        "profile": "external-composition-trace/0.1",
        "operation": operation["digest"],
        "entries": nodes,
    }
    return {"id": identity("external-composition-trace", body), **body}
