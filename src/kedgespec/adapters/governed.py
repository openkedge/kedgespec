"""Shared preflight and invocation for host-enrolled local framework adapters."""

from collections.abc import Callable, Mapping

from ..case import Proposal
from ..execution.admission import AdmissionError, LocalRestart
from ..execution.approvals import ApprovalError
from ..execution.invocation import Phase, outcome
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
    "APPROVAL_OUTSTANDING": (
        "EXECUTION_REQUIREMENT_OUTSTANDING",
        "Obtain approval for the original operation before reserving capacity.",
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
    approvals_for: Callable[[Operation, tuple[str, ...]], Mapping[str, str]]
    | None = None,
    publish: Callable[[dict], None] | None = None,
) -> dict:
    preflight = inspection["discovery"]["preflight"]
    requirements = inspection["requirements"]
    advisory = inspection["advisory"] + inspection["preference"]["judgments"]
    records = []
    degraded: set[str] = set()

    def report(result: dict, phase: Phase, next_action: str) -> dict:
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
        try:
            state = provider.inspect_invocation(operation, credential)
        except Exception:  # noqa: BLE001 - preserve provider state across callback failures
            degraded.add("provider_state")
            state = {}
        try:
            duties = (
                [
                    row
                    for row in provider.aggregate_records()
                    if row["kind"] == "DUTY_CREATED"
                    and row["definition"]["operation"] == operation.digest
                ]
                if state.get("receipt") or result.get("receipt")
                else []
            )
        except Exception:  # noqa: BLE001 - preserve provider state across callback failures
            degraded.add("obligations")
            duties = []
        if publish:
            for row in {
                row["id"]: row for row in (*advisory, *records, *duties)
            }.values():
                try:
                    publish(row)
                except Exception:  # noqa: BLE001 - preserve provider state across callback failures
                    degraded.add("reasoning_publication")
                    break
        obligations = [
            {"id": row["duty"], "deadline": row["definition"]["deadline"]}
            for row in duties
        ]
        return {
            "result": result,
            "records": [row["id"] for row in (*records, *duties)],
            "obligations": obligations,
            "invocation": outcome(
                phase,
                operation,
                provider="kedgespec/local-sqlite-restart",
                governance=state.get("governance", preflight["governance"]),
                state=state,
                reference=(result.get("receipt") or {}).get("id")
                or (records[-1]["id"] if records else None),
                obligations=None
                if "obligations" in degraded
                or (not state and not result.get("receipt"))
                else obligations,
                next_action=next_action,
            ),
            "reporting": {
                "status": "DEGRADED" if degraded else "AVAILABLE",
                "missing": sorted(degraded),
            },
        }

    def uncertain(code: str) -> dict:
        return report(
            {"status": "OUTCOME_UNKNOWN", "code": code},
            Phase.RECONCILIATION_REQUIRED,
            "QUERY_ORIGINAL_OPERATION",
        )

    try:
        prepared = provider.prepare(
            operation,
            credential,
            proposal_dependencies=(preflight["id"], requirements["id"]),
        )
    except AdmissionError as exc:
        return report(
            {"status": "REFUSED", "code": exc.code},
            Phase.INVALID_PROPOSAL,
            "REVIEW_PROPOSAL",
        )
    except Exception:  # noqa: BLE001 - preserve provider state across callback failures
        return uncertain("PREPARATION_UNAVAILABLE")
    binding = prepared["binding"]
    records.extend(prepared["records"])
    phase = prepared.get("operation_state")
    if phase == "PROVEN_NON_COMMIT":
        return report(
            {"status": "REJECTED", "code": "OPERATION_FENCED"},
            Phase.PROVEN_NON_COMMIT,
            "REVIEW_NEW_PROPOSAL",
        )
    if phase in {"RECONCILIATION_REQUIRED", "DISPATCH_PENDING"}:
        return uncertain("RECONCILIATION_REQUIRED")
    if phase == "COMMITTED":
        try:
            result = provider.execute(operation, binding, credential, ())
        except Exception:  # noqa: BLE001 - preserve provider state across callback failures
            return uncertain("RECEIPT_UNAVAILABLE")
        return report(result, Phase.HISTORICAL_RESULT, "INSPECT_ORIGINAL_RECEIPT")
    grants = None
    if approvals_for is not None:
        try:
            requests = provider.request_operation_approvals(
                operation, binding, credential
            )
            grants = approvals_for(operation, requests) if requests else {}
        except (AdmissionError, ApprovalError) as exc:
            return report(
                {"status": "REFUSED", "code": exc.code},
                Phase.REQUIREMENT_OUTSTANDING,
                "REVIEW_CURRENT_REQUIREMENTS",
            )
        except Exception:  # noqa: BLE001 - a failed operator callback cannot authorize dispatch
            return report(
                {"status": "REFUSED", "code": "APPROVAL_OUTSTANDING"},
                Phase.REQUIREMENT_OUTSTANDING,
                "REVIEW_CURRENT_REQUIREMENTS",
            )
    reserved = False
    if inspection["budget"]["budgets"]:
        try:
            reservation = provider.reserve(
                operation, binding, credential, grants=grants
            )
        except AdmissionError as exc:
            return report(
                {"status": "REFUSED", "code": exc.code},
                Phase.INVALID_PROPOSAL,
                "REVIEW_PROPOSAL",
            )
        except Exception:  # noqa: BLE001 - preserve provider state across callback failures
            return uncertain("RESERVATION_OUTCOME_UNKNOWN")
        records.extend(reservation.get("judgments", ()))
        if reservation.get("judgment"):
            records.append(reservation["judgment"])
        if reservation["status"] != "RESERVED":
            code = reservation["code"]
            classification = (
                Phase.MANDATORY_REFUSAL
                if code == "RESERVATION_INELIGIBLE"
                else Phase.REQUIREMENT_OUTSTANDING
            )
            return report(
                {"status": "REFUSED", "code": code},
                classification,
                "REVIEW_CURRENT_REQUIREMENTS",
            )
        reserved = True
    try:
        evidence = evidence_for(operation)
    except Exception:  # noqa: BLE001 - preserve provider state across callback failures
        classification = (
            Phase.RESERVED_NOT_DISPATCHED if reserved else Phase.REQUIREMENT_OUTSTANDING
        )
        return report(
            {"status": "REFUSED", "code": "EVIDENCE_UNAVAILABLE"},
            classification,
            "INSPECT_RESERVATION_OR_REFRESH_EVIDENCE",
        )
    try:
        claimed = provider.mark_dispatch(operation, binding, credential)
        if claimed == "PROVEN_NON_COMMIT":
            return report(
                {"status": "REJECTED", "code": "OPERATION_FENCED"},
                Phase.PROVEN_NON_COMMIT,
                "REVIEW_NEW_PROPOSAL",
            )
        if claimed not in {"DISPATCH_CLAIMED", "COMMITTED"}:
            return uncertain("RECONCILIATION_REQUIRED")
        result = provider.execute(
            operation, binding, credential, evidence, grants=grants
        )
    except Exception:  # noqa: BLE001 - preserve provider state across callback failures
        return uncertain("DISPATCH_OUTCOME_UNKNOWN")

    records.extend(result.pop("records", []))
    if result["status"] == "OUTCOME_UNKNOWN":
        return report(result, Phase.OUTCOME_UNKNOWN, "QUERY_ORIGINAL_OPERATION")
    if result["status"] in {"COMMITTED", "REPLAYED"}:
        classification = (
            Phase.EFFECT_COMMITTED
            if result["status"] == "COMMITTED"
            else Phase.HISTORICAL_RESULT
        )
        return report(result, classification, "INSPECT_DUTIES")
    code = result.get("code")
    classification = (
        Phase.MANDATORY_REFUSAL
        if code == "CURRENT_MANDATORY_DENIED"
        else Phase.REQUIREMENT_OUTSTANDING
        if code in FEEDBACK
        else Phase.PROVEN_NON_COMMIT
    )
    return report(result, classification, "REVIEW_CURRENT_REQUIREMENTS")
