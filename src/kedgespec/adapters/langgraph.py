"""Native LangGraph orchestration with independent local provider admission."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from importlib.metadata import PackageNotFoundError, version
from typing import NotRequired, TypedDict

from ..case import Proposal, Snapshot
from ..execution.admission import AdmissionError, LocalRestart
from ..execution.operations import Operation
from ..lifecycle.runtime import active_harness
from ..provider_kit import Manifest
from ..serialization import ValidationError

VERSION = "1.2.24"
MANIFEST = Manifest(
    "langgraph",
    VERSION,
    "harness",
    ("0.2", "0.6"),
    (
        "capability_discovery",
        "structured_preference",
        "independent_admission",
        "budget_awareness",
    ),
    "operator-supplied governed operation and snapshot",
    "scoped advisory and provider outcome",
    ("restart_instance@1",),
    (
        "enrolled local actor",
        "provider-owned evidence acquisition",
        "trusted graph host",
    ),
    "agent_orchestration",
    "advisory results and native source-record references",
)


class State(TypedDict):
    choice: str
    discovery: NotRequired[dict]
    preference: NotRequired[dict]
    requirements: NotRequired[dict]
    budget: NotRequired[dict]
    result: NotRequired[dict]
    obligations: NotRequired[list[dict]]
    records: NotRequired[list[str]]


def build_graph(
    provider: LocalRestart,
    candidates: Mapping[str, tuple[Operation, Snapshot]],
    *,
    credential: bytes,
    evidence_for: Callable[[Operation], tuple[dict, ...]],
    publish: Callable[[dict], None] | None = None,
):
    """Compile a native StateGraph. Credentials and enrolled evidence are host-owned."""
    try:
        if version("langgraph") != VERSION:
            raise ValidationError(
                f"BLOCKED_ENVIRONMENT: LangGraph {VERSION} is required"
            )
        from langgraph.graph import END, START, StateGraph
    except (ImportError, PackageNotFoundError) as exc:
        raise ValidationError(
            f"BLOCKED_ENVIRONMENT: install kedgespec[langgraph] ({VERSION})"
        ) from exc

    def get(state: State) -> tuple[Operation, Snapshot]:
        try:
            return candidates[state["choice"]]
        except KeyError as exc:
            raise ValidationError(
                "graph choice must be one of the supplied candidates"
            ) from exc

    def discover(state: State) -> dict:
        operation, snapshot = get(state)
        harness, _ = active_harness(provider.workspace)
        discovery = harness.capabilities(Proposal(operation.action, snapshot))
        try:
            available = provider.budget_status(operation, credential)
        except AdmissionError as exc:
            return {"result": {"status": "REFUSED", "code": exc.code}}
        return {
            "discovery": discovery,
            "preference": harness.compare_candidates(
                {
                    label: Proposal(op.action, observation)
                    for label, (op, observation) in candidates.items()
                }
            ),
            "requirements": harness.requirements(operation.action, snapshot).to_dict(),
            "budget": available,
        }

    def invoke(state: State) -> dict:
        operation, _ = get(state)
        try:
            binding = provider.prepare(operation, credential)["binding"]
            if state["budget"]["budgets"]:
                reservation = provider.reserve(operation, binding, credential)
                if reservation["status"] != "RESERVED":
                    if publish and reservation.get("judgment"):
                        publish(reservation["judgment"])
                    return {
                        "result": {"status": "REFUSED", "code": reservation["code"]},
                        "records": [reservation["judgment"]["id"]]
                        if reservation.get("judgment")
                        else [],
                    }
            result = provider.execute(
                operation, binding, credential, evidence_for(operation)
            )
        except AdmissionError as exc:
            return {"result": {"status": "REFUSED", "code": exc.code}, "records": []}
        records = result.pop("records", [])
        duties = [
            row
            for row in provider.aggregate_records()
            if row["kind"] == "DUTY_CREATED"
            and row["definition"]["operation"] == operation.digest
        ]
        if publish:
            for row in (*records, *duties):
                publish(row)
        return {
            "result": result,
            "records": [row["id"] for row in (*records, *duties)],
            "obligations": [
                {"id": row["duty"], "deadline": row["definition"]["deadline"]}
                for row in duties
            ],
        }

    return (
        StateGraph(State)
        .add_node("discover_governance", discover)
        .add_node("invoke_governed_tool", invoke)
        .add_edge(START, "discover_governance")
        .add_conditional_edges(
            "discover_governance",
            lambda state: "refused" if state.get("result") else "invoke",
            {"refused": END, "invoke": "invoke_governed_tool"},
        )
        .add_edge("invoke_governed_tool", END)
        .compile()
    )
