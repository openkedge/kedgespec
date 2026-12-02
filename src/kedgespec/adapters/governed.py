"""Shared preflight and invocation for host-enrolled local framework adapters."""

from collections.abc import Callable

from ..case import Proposal
from ..execution.admission import AdmissionError, LocalRestart
from ..execution.operations import Operation
from ..lifecycle.runtime import active_harness

FEEDBACK = {
    "CAPACITY_EXHAUSTED": (
        "EXECUTION_REQUIREMENT_OUTSTANDING",
        "Choose a smaller candidate or wait for verified recovery.",
    ),
    "EVIDENCE_MISSING": (
        "EXECUTION_REQUIREMENT_OUTSTANDING",
        "Request fresh evidence from the enrolled issuer.",
    ),
    "CURRENT_MANDATORY_DENIED": ("PROHIBITED", "Evaluate a different candidate."),
    "RESERVATION_INELIGIBLE": ("PROHIBITED", "Evaluate a different candidate."),
    "STALE_EXECUTION_CONTRACT": (
        "REVALIDATION_REQUIRED",
        "Rediscover current governance and replan.",
    ),
    "CONTRACT_OR_AUDIENCE_MISMATCH": (
        "REVALIDATION_REQUIRED",
        "Rediscover current governance and replan.",
    ),
}


def inspect_candidate(provider, candidates, choice, credential):
    operation, snapshot = candidates[choice]
    harness, _ = active_harness(provider.workspace)
    proposal = Proposal(operation.action, snapshot)
    return {
        "advisory": [
            item.to_dict() for item in harness.assess(operation.action, snapshot)
        ],
        "discovery": harness.capabilities(proposal),
        "preference": harness.compare_candidates(
            {
                label: Proposal(op.action, observation)
                for label, (op, observation) in candidates.items()
            }
        ),
        "requirements": harness.requirements(operation.action, snapshot).to_dict(),
        "budget": provider.budget_status(operation, credential),
    }


def invoke_candidate(
    provider: LocalRestart,
    operation: Operation,
    inspection: dict,
    *,
    credential: bytes,
    evidence_for: Callable[[Operation], tuple[dict, ...]],
    publish: Callable[[dict], None] | None = None,
) -> dict:
    preflight = inspection["discovery"]["preflight"]
    requirements = inspection["requirements"]
    advisory = inspection["advisory"] + inspection["preference"]["judgments"]
    records = []

    def report(result: dict, duties: list[dict]) -> dict:
        if publish:
            for row in {
                row["id"]: row for row in (*advisory, *records, *duties)
            }.values():
                publish(row)
        code = result.get("code")
        if code in FEEDBACK:
            verdict, reason = FEEDBACK[code]
            result["feedback"] = {
                "verdict": verdict,
                "reason": reason,
                "rules": sorted(
                    set(requirements["rule_references"])
                    | set(preflight["rule_references"])
                ),
                "requirements": requirements["outstanding_requirements"],
            }
        return {
            "result": result,
            "records": [row["id"] for row in (*records, *duties)],
            "obligations": [
                {"id": row["duty"], "deadline": row["definition"]["deadline"]}
                for row in duties
            ],
        }

    try:
        prepared = provider.prepare(
            operation,
            credential,
            proposal_dependencies=(preflight["id"], requirements["id"]),
        )
        binding = prepared["binding"]
        records.extend(prepared["records"])
        phase = prepared.get("operation_state")
        if phase == "RECONCILIATION_REQUIRED":
            return report({"status": "OUTCOME_UNKNOWN", "code": phase}, [])
        if phase != "COMMITTED" and inspection["budget"]["budgets"]:
            reservation = provider.reserve(operation, binding, credential)
            if reservation.get("judgment"):
                records.append(reservation["judgment"])
            if reservation["status"] != "RESERVED":
                return report({"status": "REFUSED", "code": reservation["code"]}, [])
        result = provider.execute(
            operation,
            binding,
            credential,
            () if phase == "COMMITTED" else evidence_for(operation),
        )
    except AdmissionError as exc:
        return report({"status": "REFUSED", "code": exc.code}, [])
    records.extend(result.pop("records", []))
    duties = [
        row
        for row in provider.aggregate_records()
        if row["kind"] == "DUTY_CREATED"
        and row["definition"]["operation"] == operation.digest
    ]
    return report(result, duties)
