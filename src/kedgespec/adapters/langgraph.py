"""Native LangGraph orchestration with independent local provider admission."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from importlib.metadata import PackageNotFoundError, version
from typing import NotRequired, TypedDict

from ..case import Snapshot
from ..execution.admission import LocalRestart
from ..execution.operations import Operation
from ..provider_kit import Manifest
from ..serialization import ValidationError
from .governed import GovernedOperations, bind, exact_schema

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
    ("restart_instance@1", "resource.allocate_capacity@1"),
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
    advisory: NotRequired[list[dict]]
    discovery: NotRequired[dict]
    preference: NotRequired[dict]
    requirements: NotRequired[dict]
    budget: NotRequired[dict]
    result: NotRequired[dict]
    obligations: NotRequired[list[dict]]
    records: NotRequired[list[str]]
    invocation: NotRequired[dict]
    reporting: NotRequired[dict]


def build_graph(
    provider: LocalRestart | GovernedOperations,
    candidates: Mapping[str, tuple[Operation, Snapshot]] | None = None,
    *,
    credential: bytes | None = None,
    evidence_for: Callable[[Operation], tuple[dict, ...]] | None = None,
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

    operations = bind(provider, candidates, credential, evidence_for, publish)
    choices = {
        label: exact_schema(operations.parameters(label))
        for label in operations.labels()
    }

    def choice(state):
        label = state["choice"]
        if label not in choices or choices[label] != exact_schema(
            operations.parameters(label)
        ):
            raise ValidationError("graph choice must be one of the supplied candidates")
        return label

    def discover(state: State) -> dict:
        return operations.inspect(choice(state))

    def invoke(state: State) -> dict:
        return operations.invoke(choice(state), state)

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
