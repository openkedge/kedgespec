"""Resolve one approved generation per local harness or control-plane evaluation."""

from ..adapters.cedar import CedarAdapter
from ..case import Proposal
from ..sdk import Harness
from ..serialization import ValidationError, digest
from .drift import report
from .providers import (
    Consumer,
    Plane,
    inspect,
    load_generation,
    local_providers,
    read_pointer,
)
from .records import record
from .state import StateStore
from .workspace import Workspace


def observe(workspace: Workspace, *, persist: bool) -> dict:
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        snapshot = inspect(workspace)
        result = report(workspace, state, snapshot)
        if persist:
            deployed = state["deployed"]
            basis = (
                {"id": deployed["pointer"]["plan"], "declared": deployed["declared"]}
                if deployed
                else None
            )
            item = record(
                workspace,
                "DRIFT_DETECTED" if result["findings"] else "STATE_OBSERVED",
                state["generation"],
                plan=basis,
                evidence=(digest(snapshot),),
                artifacts=(deployed["pointer"]["compilation"],) if deployed else (),
                assurance="INCOMPLETE"
                if result["status"] == "UNKNOWN"
                else "OBSERVED_LOCAL",
                detail={"status": result["status"], "findings": result["findings"]},
            )
            store.save(state, {**state, "last_observed": snapshot}, item)
            result["record"] = item
        return result


def active_consumer(workspace: Workspace, plane: Plane) -> tuple[Consumer, dict]:
    status, pointer, _ = read_pointer(workspace)
    state = StateStore(workspace).read()
    deployed = state["deployed"]
    if status != "ACTIVE" or deployed is None or pointer != deployed["pointer"]:
        raise ValidationError("no matching verified active generation is available")
    compiled = load_generation(workspace, deployed["pointer"])
    if compiled.manifest != deployed["manifest"]:
        raise ValidationError("active compilation differs from the recorded deployment")
    provider = next(item for item in local_providers(workspace) if item.plane == plane)
    return provider.verify(compiled, provider.expected(deployed["manifest"])), deployed


def active_harness(workspace: Workspace) -> tuple[Harness, dict]:
    consumer, deployed = active_consumer(workspace, "harness")
    if not isinstance(consumer, Harness):
        raise ValidationError("active harness provider loaded the wrong consumer")
    return consumer, deployed


def authorize(
    workspace: Workspace, proposal: Proposal, *, planning_revision: str | None = None
) -> dict:
    consumer, deployed = active_consumer(workspace, "cedar")
    if not isinstance(consumer, CedarAdapter):
        raise ValidationError("active Cedar provider loaded the wrong consumer")
    decision = consumer.authorize(proposal)
    pointer, declaration = deployed["pointer"], deployed["declared"]
    item = record(
        workspace,
        "PROPOSAL_REVALIDATED",
        pointer["generation"],
        plan={"id": pointer["plan"], "declared": declaration},
        provider=workspace.config["targets"]["cedar"],
        transaction=pointer["release"],
        artifacts=(pointer["compilation"],),
        evidence=tuple(ref.digest for ref in decision.context_references),
        dependencies=(deployed["verified_record"], decision.id),
        assurance="PROVIDER_EVALUATED"
        if decision.assurance == "PROVIDER_EVALUATED"
        else "INCOMPLETE",
        detail={
            "planning_revision": planning_revision,
            "active_revision": declaration["revision"],
            "revision_changed": planning_revision is not None
            and planning_revision != declaration["revision"],
            "decision": decision.verdict,
            "execution_requirements": [
                entry.to_dict("0.2") for entry in decision.outstanding_requirements
            ],
            "control_judgment": decision.id,
            "authorization": decision.to_dict(),
        },
    )
    StateStore(workspace).append(item)
    return {"version": "0.3", "judgments": [decision.to_dict()], "records": [item]}
