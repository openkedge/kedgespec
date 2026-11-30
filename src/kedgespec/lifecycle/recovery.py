"""Resolve interrupted local activation without changing the active pointer."""

from ..serialization import ValidationError
from .apply import _failure, _finalize, _result
from .approval import LocalApproval
from .providers import read_pointer
from .records import record
from .state import StateStore
from .workspace import Workspace


def recover(workspace: Workspace) -> dict:
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        pending = state["pending"]
        if pending is None:
            return _result("NO_RECOVERY_NEEDED", state)
        plan, desired = pending["plan"], pending["pointer"]
        LocalApproval().verify(workspace, plan)
        status, observed, evidence = read_pointer(workspace)
        prior = plan["expected_observed"]
        if (status, observed, evidence) == (
            prior["pointer_status"],
            prior["pointer"],
            prior["pointer_evidence"],
        ):
            item = record(
                workspace,
                "RECOVERY_RESOLVED",
                state["generation"],
                plan=plan,
                transaction=desired["release"],
                artifacts=(desired["compilation"],),
                dependencies=(pending["record"],),
                detail={"disposition": "ABORTED_NO_POINTER_CHANGE"},
            )
            current = {
                **state,
                "pending": None,
                "last_operation": {
                    "status": "ABORTED",
                    "transaction": desired["release"],
                    "record": item["id"],
                },
            }
            store.save(state, current, item)
            return _result("ABORTED", current, item)
        if observed == desired and pending["phase"] in {
            "ACTIVATING",
            "OUTCOME_UNKNOWN",
            "VERIFY_FAILED",
        }:
            try:
                return _finalize(store, state, pending)
            except (OSError, ValidationError, ValueError) as exc:
                state, item = _failure(
                    store, state, pending, "VERIFY_FAILED", exc, recoverable=True
                )
                return _result("RECOVERY_REQUIRED", state, item)
        state, item = _failure(
            store,
            state,
            pending,
            "OUTCOME_UNKNOWN",
            ValidationError(
                "the pointer matches neither the known prior state nor an intended activation"
            ),
            recoverable=True,
        )
        return _result("RECOVERY_REQUIRED", state, item)
