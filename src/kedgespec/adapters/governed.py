"""Shared preflight and invocation for host-enrolled local framework adapters."""

from collections.abc import Callable, Mapping
from typing import Protocol

from ..case import Proposal
from ..execution.admission import AdmissionError, LocalRestart
from ..execution.approvals import ApprovalError
from ..execution.invocation import Phase, outcome
from ..execution.operations import Operation
from ..lifecycle.runtime import active_harness
from ..serialization import ValidationError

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


class GovernedOperations(Protocol):
    """Host-bound choices. Credentials never enter graph state or function arguments."""

    def labels(self) -> tuple[str, ...]: ...
    def parameters(self, label: str) -> dict: ...
    def guidance(self) -> dict: ...
    def inspect(self, label: str) -> dict: ...
    def invoke(self, label: str, inspection: dict) -> dict: ...
    def lookup(self, label: str) -> dict: ...


def unknown_outcome():
    """A failed provider response cannot establish whether the write committed."""
    return {"result": {"status": "OUTCOME_UNKNOWN", "code": "TOOL_OUTCOME_UNKNOWN"}}


class RestartOperations:
    def __init__(self, provider, candidates, credential, evidence_for, publish):
        from ..execution.operations import load_operation

        self.provider = provider
        self.candidates = {
            label: (load_operation(op.document), snapshot)
            for label, (op, snapshot) in candidates.items()
        }
        self.credential = credential
        self.evidence_for = evidence_for
        self.publish = publish

    def labels(self):
        return tuple(self.candidates)

    def parameters(self, label):
        return dict(self.candidates[label][0].document["parameters"])

    def guidance(self):
        harness, _ = active_harness(self.provider.workspace)
        return {
            **harness.guidance(),
            "registered_capabilities": {
                label: {
                    "scope": op.action,
                    "outstanding_requirements": harness.requirements(
                        op.action, snapshot
                    ).to_dict()["outstanding_requirements"],
                }
                for label, (op, snapshot) in self.candidates.items()
            },
        }

    def inspect(self, label):
        try:
            return inspect_candidate(
                self.provider, self.candidates, label, self.credential
            )
        except AdmissionError as exc:
            return {"result": {"status": "REFUSED", "code": exc.code}}

    def lookup(self, label):
        return self.provider.inspect_invocation(
            self.candidates[label][0], self.credential
        )

    def invoke(self, label, inspection):
        return invoke_candidate(
            self.provider,
            self.candidates[label][0],
            inspection,
            credential=self.credential,
            evidence_for=self.evidence_for,
            publish=self.publish,
        )


def bind(provider, candidates, credential, evidence_for, publish) -> GovernedOperations:
    if candidates is not None:
        if not candidates or credential is None or not callable(evidence_for):
            raise ValidationError("restart candidates require credentials and evidence")
        return RestartOperations(
            provider, candidates, credential, evidence_for, publish
        )
    if any(
        option is not None for option in (credential, evidence_for, publish)
    ) or not all(
        callable(getattr(provider, name, None))
        for name in ("labels", "parameters", "guidance", "inspect", "invoke", "lookup")
    ):
        raise ValidationError("provide host-bound governed operations")
    labels = provider.labels()
    if not labels or len(labels) != len(set(labels)):
        raise ValidationError("provide distinct host-bound choices")
    return provider


def exact_schema(parameters):
    types = {str: "string", int: "integer", bool: "boolean"}
    if not isinstance(parameters, dict) or any(
        type(v) not in types for v in parameters.values()
    ):
        raise ValidationError("framework choices require exact scalar parameters")
    return {
        "type": "object",
        "properties": {
            k: {"type": types[type(v)], "enum": [v]} for k, v in parameters.items()
        },
        "required": list(parameters),
        "additionalProperties": False,
    }
