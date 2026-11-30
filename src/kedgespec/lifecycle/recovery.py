"""Resolve interrupted local activation without changing the active pointer."""

from ..serialization import ValidationError
from .apply import _failure, _finalize, _result
from .approval import ApprovalVerifier, LocalApproval, verify_approval
from .providers import read_pointer
from .records import record
from .state import StateStore
from .workspace import Workspace


def recover(workspace: Workspace, *, verifier: ApprovalVerifier | None = None) -> dict:
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        pending = state["pending"]
        if pending is None:
            return _result("NO_RECOVERY_NEEDED", state)
        plan, desired = pending["plan"], pending["pointer"]
        try:
            selected = verifier or LocalApproval()
            provenance = pending.get("approval")
            if provenance is None:
                # Older journals pin the approval only through recorded causal dependencies.
                if selected.mechanism != LocalApproval.mechanism:
                    raise ValidationError(
                        "legacy pending approval provenance is unresolved"
                    )
                local = verify_approval(selected, workspace, plan)
                records = {item["id"]: item for item in store.records()}
                seen, todo = set(), [pending["record"]]
                while todo:
                    ref = todo.pop()
                    if ref in seen:
                        continue
                    seen.add(ref)
                    todo.extend(records.get(ref, {}).get("dependencies", ()))
                if local["id"] not in seen:
                    raise ValidationError(
                        "legacy pending operation does not trace to the recorded local approval"
                    )
            else:
                if getattr(selected, "mechanism", None) != provenance["mechanism"]:
                    raise ValidationError(
                        "the original approval verifier must be provided for recovery"
                    )
                verify_approval(
                    selected, workspace, plan, receipt=provenance["receipt"]
                )
        except (ValidationError, OSError) as exc:
            item = record(
                workspace,
                "RECOVERY_REQUIRED",
                state["generation"],
                plan=plan,
                transaction=desired["release"],
                dependencies=(pending["record"],),
                assurance="INCOMPLETE",
                detail={"reason": str(exc), "status": "APPROVAL_UNRESOLVED"},
            )
            store.append(item)
            return _result("RECOVERY_REQUIRED", state, item)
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
