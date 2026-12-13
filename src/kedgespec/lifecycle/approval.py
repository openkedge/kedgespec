"""Replaceable approval contract and the local exact-plan approval journal."""

from typing import Protocol

from ..serialization import ValidationError
from .plan import ACTIVATIONS, verify_plan
from .records import record, verify_record
from .state import StateStore
from .workspace import Workspace


class ApprovalVerifier(Protocol):
    @property
    def mechanism(self) -> str: ...

    def verify(self, workspace: Workspace, plan: dict) -> dict: ...


class LocalApproval:
    mechanism = "local_explicit"

    def approve(
        self,
        workspace: Workspace,
        plan: dict,
        confirmed: str,
        *,
        operator: str | None = None,
    ) -> dict:
        verify_plan(plan)
        if plan["workspace"] != workspace.identity or confirmed != plan["id"]:
            raise ValidationError(
                "approval must explicitly identify this workspace and exact saved plan"
            )
        if plan["disposition"] not in ACTIVATIONS:
            raise ValidationError(
                f"{plan['disposition']} plans cannot be approved for deployment"
            )
        store = StateStore(workspace)
        with store.locked():
            if store.approval(plan["id"]) is not None:
                return self.verify(workspace, plan)
            state = store.read()
            item = record(
                workspace,
                "PLAN_APPROVED",
                state["generation"],
                plan=plan,
                artifacts=(plan["compilation"],),
                assurance="LOCAL_OPERATOR",
                issuer=operator or workspace.config["owner"],
                detail={"mechanism": "local_explicit"},
            )
            store.approve(item)
            return self.verify(workspace, plan)

    def verify(self, workspace: Workspace, plan: dict) -> dict:
        item = StateStore(workspace).approval(plan["id"])
        if item is None:
            raise ValidationError("exact saved plan has no recorded local approval")
        verify_record(item)
        if (
            item["plan"] != plan["id"]
            or item["workspace"] != workspace.id
            or item["event"] != "PLAN_APPROVED"
            or item["governance"] != plan["declared"]
            or item["artifacts"] != [plan["compilation"]]
        ):
            raise ValidationError(
                "local approval does not bind this plan and compilation"
            )
        return item


def verify_approval(
    verifier: ApprovalVerifier,
    workspace: Workspace,
    plan: dict,
    *,
    receipt: str | None = None,
) -> dict:
    mechanism = getattr(verifier, "mechanism", None)
    if not isinstance(mechanism, str) or not mechanism:
        raise ValidationError(
            "the approval verifier requires a stable mechanism identity"
        )
    result = verifier.verify(workspace, plan)
    verify_record(result)
    if (
        result["plan"] != plan["id"]
        or result["workspace"] != workspace.id
        or result["event"] != "PLAN_APPROVED"
        or result["governance"] != plan["declared"]
        or result["artifacts"] != [plan["compilation"]]
        or result["detail"].get("mechanism") != mechanism
        or (receipt is not None and result["id"] != receipt)
    ):
        raise ValidationError(
            "approval does not establish the exact plan, original mechanism and receipt"
        )
    return result
