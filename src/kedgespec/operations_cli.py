"""Scoped operational inspection and recovery over native local workspaces."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

import yaml

from .execution.admission import LocalRestart
from .execution.aggregate import usage
from .execution.evidence import HmacEvidenceVerifier, timestamp
from .execution.operations import load_operation
from .execution.target import TargetStore
from .language import resolve
from .lifecycle.drift import report
from .lifecycle.plan import verify_plan
from .lifecycle.providers import inspect, load_generation
from .lifecycle.state import StateStore
from .lifecycle.workspace import Workspace
from .reasoning.execution import verify_record
from .serialization import ValidationError, read_document


def arguments(commands) -> None:
    parser = commands.add_parser(
        "operations",
        help="inspect native local deployment and recover original operations",
    )
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    sub = parser.add_subparsers(dest="operations_query", required=True)
    sub.add_parser(
        "deployment",
        help="compare runtime provider adoption with the recorded local deployment",
    )
    for name in ("runtime", "explain", "reconcile"):
        query = sub.add_parser(name)
        for field in ("principal", "workload", "scope"):
            query.add_argument(f"--{field}", required=True)
        query.add_argument("--credential-file", required=True, type=Path)
        if name in {"explain", "reconcile"}:
            query.add_argument("operation")
            query.add_argument(
                "--operation-file",
                type=Path,
                help="exact saved operation for pre-M15 bindings",
            )
        else:
            query.add_argument(
                "--plan",
                type=Path,
                help="compare pending operations with one exact workspace plan",
            )


def deployment(workspace: Workspace) -> dict:
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        observed = inspect(workspace)
        status = report(workspace, state, observed)
        deployed, pending = state["deployed"], state["pending"]
        try:
            source = resolve(workspace.path("source")).document
            declaration = {"revision": source["revision"], "status": "READ"}
        except (OSError, ValidationError):
            declaration = {"revision": None, "status": "UNKNOWN"}
        return {
            "kind": "local_governance_operations",
            "version": "0.1",
            "status": status["status"],
            "workspace": workspace.identity,
            "generation": state["generation"],
            "declared": declaration,
            "active": {
                "desired": deployed["declared"],
                "plan": deployed["pointer"]["plan"],
                "compilation": deployed["pointer"]["compilation"],
                "execution": deployed["manifest"].get("execution"),
            }
            if deployed
            else None,
            "observed": observed,
            "drift": status["findings"],
            "pending_recovery": pending["phase"] if pending else None,
            "qualification": "LOCAL_SINGLE_HOST",
        }


def load_credential(path: Path) -> bytes:
    with path.open("rb") as handle:
        info = stat.S_IMODE(os.fstat(handle.fileno()).st_mode)
        if info & 0o077:
            raise ValidationError("operation credentials require an owner-only file")
        credential = handle.read(4097)
    if not 32 <= len(credential) <= 4096:
        raise ValidationError("invalid operation credential length")
    return credential


@contextmanager
def _readonly(path: Path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


def _scoped_operation(row, scope, actor, saved=None):
    data = json.loads(row["data"])
    raw = data.get("operation_document") or saved
    if not raw:
        return None
    operation = load_operation(raw)
    if (operation.id, operation.digest) != (row["id"], row["digest"]):
        raise ValidationError("stored operation identity differs")
    return operation if raw["actor"] == actor and raw["scope"] == scope else None


def _authenticate(db, actor, credential):
    found = TargetStore.authenticated(db, actor, credential)
    if found is None or not found["enabled"]:
        raise ValidationError("the scoped operation credential is unavailable")
    return found


def _operation_state(row, db, plan):
    data = json.loads(row["data"])
    receipt = json.loads(row["receipt"]) if row["receipt"] else None
    progress_table = db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='invocation_progress'"
    ).fetchone()
    progress = (
        db.execute(
            "SELECT phase FROM invocation_progress WHERE operation_id=?", (row["id"],)
        ).fetchone()
        if progress_table
        else None
    )
    state = (
        "HISTORICAL_RESULT"
        if receipt
        else "OUTCOME_UNKNOWN"
        if row["uncertain"]
        else progress["phase"]
        if progress
        else "PREPARED"
    )
    basis = (
        plan["manifest"].get("execution", {}).get("enforcement_digest")
        if plan
        else None
    )
    return {
        "id": row["id"],
        "digest": row["digest"],
        "phase": state,
        "receipt": receipt["id"] if receipt else None,
        "authority_epoch": data["authority_epoch"],
        "policy_epoch": data["policy_epoch"],
        "mandatory_identity": data["enforcement_digest"],
        "potential_revalidation": (
            "HISTORICAL_EFFECT"
            if receipt
            else "UNDETERMINED"
            if basis is None
            else "CURRENT_MANDATORY_IDENTITY"
            if basis == data["enforcement_digest"]
            else "REVALIDATE_POTENTIALLY_AFFECTED"
        ),
    }


def runtime(workspace, actor, scope, credential, *, plan=None):
    database = workspace.path("state_dir") / "restart.sqlite"
    if plan is not None:
        verify_plan(plan)
        if plan["workspace"] != workspace.identity:
            raise ValidationError("plan is for a different workspace")
    if not database.is_file():
        return {"status": "UNKNOWN", "reason": "TARGET_UNAVAILABLE", "scope": scope}
    store = StateStore(workspace)
    with store.locked(), _readonly(database) as db:
        authority = _authenticate(db, actor, credential)
        current = store.read()
        compiled = None
        if current["deployed"] is not None and current["pending"] is None:
            try:
                pointer = current["deployed"]["pointer"]
                observed = inspect(workspace)
                if (
                    observed["pointer"] == pointer
                    and observed["pointer_evidence"]
                    == current["deployed"]["verified_observed"]["pointer_evidence"]
                    and all(
                        provider["status"] == "LOADED"
                        for provider in observed["providers"]
                    )
                ):
                    candidate = load_generation(workspace, pointer)
                    if candidate.manifest == current["deployed"]["manifest"]:
                        compiled = candidate
            except (OSError, ValidationError):
                pass

        operations, holds, duties = [], [], []
        for row in db.execute("SELECT * FROM operation ORDER BY id"):
            if _scoped_operation(row, scope, actor) is None:
                continue
            operations.append(_operation_state(row, db, plan))
            holds.extend(
                dict(value)
                for value in db.execute(
                    "SELECT id,budget,unit,quantity,state,expires,operation_id FROM capacity_hold WHERE operation_id=? ORDER BY budget",
                    (row["id"],),
                )
            )
            duties.extend(
                dict(value)
                for value in db.execute(
                    """SELECT d.id,d.operation_id,d.receipt,d.deadline,d.state,e.state AS delivery
                   FROM duty d LEFT JOIN escalation e ON e.duty_id=d.id WHERE d.operation_id=? ORDER BY d.id""",
                    (row["id"],),
                )
            )
        return {
            "status": "OBSERVED_LOCAL" if compiled else "UNKNOWN_POLICY",
            "as_of": timestamp(datetime.now(UTC)),
            "scope": scope,
            "authority_epoch": authority["epoch"],
            "operations": operations,
            "reservations": holds,
            "obligations": duties,
            "budgets": [
                usage(db, budget, actor["principal"])
                for budget in compiled.spec.budgets.values()
                if budget.scope == scope and actor["principal"] in budget.ceilings
            ]
            if compiled
            else None,
            "plan": plan["id"] if plan else None,
            "coverage": "Bound operations with persisted scope. Query legacy bindings by exact operation file.",
        }


def original(
    workspace, identifier, actor, scope, credential, *, saved=None, recover=False
):
    database = workspace.path("state_dir") / "restart.sqlite"
    if not database.is_file():
        return {"status": "UNKNOWN", "reason": "TARGET_UNAVAILABLE"}
    with _readonly(database) as db:
        _authenticate(db, actor, credential)
        row = db.execute("SELECT * FROM operation WHERE id=?", (identifier,)).fetchone()
        operation = _scoped_operation(row, scope, actor, saved) if row else None
        if operation is None:
            return {"status": "UNKNOWN", "reason": "NO_SCOPED_ORIGINAL"}
        if not recover:
            events = []
            for native in db.execute(
                "SELECT record FROM journal WHERE operation_id=? ORDER BY sequence",
                (identifier,),
            ):
                item = json.loads(native["record"])
                verify_record(item)
                events.append(
                    {
                        **{
                            field: item[field]
                            for field in (
                                "id",
                                "event",
                                "issuer",
                                "rules",
                                "evidence",
                                "dependencies",
                                "at",
                                "valid_until",
                            )
                        },
                        **(
                            {"code": item["explanation"]["code"]}
                            if "code" in item["explanation"]
                            else {}
                        ),
                    }
                )
            return {
                "status": "OBSERVED_LOCAL",
                "operation": _operation_state(row, db, None),
                "explanation": events,
            }
        binding = row["binding"]
    provider = LocalRestart(workspace, HmacEvidenceVerifier({}))
    reply = provider.reconcile(operation, binding, credential)
    return {
        "status": reply["status"],
        "operation": identifier,
        "receipt": reply["receipt"]["id"] if reply["receipt"] else None,
        "records": [record["id"] for record in reply["records"]],
        "current": provider.inspect_invocation(operation, credential),
    }


def emit_metrics(tracer, report: dict) -> bool:
    """Send operational counts through an application-owned OpenTelemetry tracer."""
    try:
        with tracer.start_as_current_span("kedgespec.operations") as span:
            for category, key in (
                ("reservations", "reservations"),
                ("duties", "obligations"),
            ):
                span.set_attribute(
                    f"kedgespec.{category}.count", len(report.get(key, ()))
                )
            budgets = report.get("budgets") or ()
            span.set_attribute(
                "kedgespec.budget.liability", sum(row["liability"] for row in budgets)
            )
            span.set_attribute(
                "kedgespec.budget.draining",
                sum(row["mode"] == "DRAINING" for row in budgets),
            )
            span.set_attribute(
                "kedgespec.approvals.pending",
                sum(row["state"] == "REQUESTED" for row in report.get("approvals", ())),
            )
            span.set_attribute(
                "kedgespec.outcomes.unresolved",
                sum(
                    row["phase"] in {"DISPATCH_PENDING", "OUTCOME_UNKNOWN"}
                    for row in report.get("operations", ())
                ),
            )
        return True
    except Exception:  # noqa: BLE001 - telemetry does not change the operational result
        return False


def dispatch(args):
    workspace = Workspace.load(args.workspace)
    query = args.operations_query
    if query == "deployment":
        result = deployment(workspace)
    else:
        credential = load_credential(args.credential_file)
        actor = {"principal": args.principal, "workload": args.workload}
        if query == "runtime":
            result = runtime(
                workspace,
                actor,
                args.scope,
                credential,
                plan=read_document(args.plan) if args.plan else None,
            )
        else:
            result = original(
                workspace,
                args.operation,
                actor,
                args.scope,
                credential,
                saved=read_document(args.operation_file)
                if args.operation_file
                else None,
                recover=query == "reconcile",
            )
    if args.format == "text":
        return yaml.safe_dump(result, sort_keys=False), 0
    return result, 0
