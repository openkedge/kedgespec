"""Single-workspace occupancy accounting within the protected target transaction."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from ..compiler.analysis import MandatoryRule
from ..nir import AGGREGATE_VERSION, MAX_QUANTITY, Budget, Governance, Reservation
from ..serialization import canonical_json, digest
from .evidence import timestamp
from .operations import Operation

SCHEMA = """
CREATE TABLE IF NOT EXISTS capacity_hold (
    id TEXT PRIMARY KEY, operation_id TEXT NOT NULL, operation_digest TEXT NOT NULL,
    budget TEXT NOT NULL, scope TEXT NOT NULL, unit TEXT NOT NULL,
    principal TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
    binding TEXT NOT NULL, policy_epoch INTEGER NOT NULL, authority_epoch INTEGER NOT NULL,
    budget_pin TEXT NOT NULL, expires TEXT NOT NULL, state TEXT NOT NULL
       CHECK (state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED','RELEASED','EXPIRED_UNUSED')),
    receipt TEXT, UNIQUE (operation_id, budget)
);
CREATE INDEX IF NOT EXISTS occupancy_scope ON capacity_hold (budget, scope, state);
CREATE TABLE IF NOT EXISTS aggregate_journal (
    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, record TEXT NOT NULL
);
"""
OUTSTANDING = ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN")
LIVE = (*OUTSTANDING, "COMMITTED")


class CapacityError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def judgment(db: sqlite3.Connection, kind: str, now: datetime, **payload) -> dict:
    body = {
        "version": AGGREGATE_VERSION,
        "kind": kind,
        "at": timestamp(now),
        "issuer": "local_sqlite_aggregate",
        "assurance": "OBSERVED_LOCAL_TRANSACTION",
        **payload,
    }
    result = {
        "id": digest({"domain": "kedgespec/aggregate-judgment/v0.6", "body": body}),
        **body,
    }
    db.execute(
        "INSERT OR IGNORE INTO aggregate_journal (id,record) VALUES (?,?)",
        (result["id"], canonical_json(result)),
    )
    return result


def requests(spec: Governance, op: Operation, unhealthy: bool) -> dict[str, int]:
    totals: dict[str, int] = {}
    rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
    for rule in rules:
        if (
            not rule.selector.matches(op.action)
            or rule.when.evaluate(lambda _: unhealthy, op.action) is not True
        ):
            continue
        for requirement in rule.requirements:
            payload = requirement.payload
            if isinstance(payload, Reservation):
                quantity = payload.quantity.operand
                if type(quantity) is not int or not 0 < quantity <= MAX_QUANTITY:
                    raise CapacityError(
                        "INVALID_QUANTITY",
                        "the operation requires exact positive integer units",
                    )
                total = totals.get(payload.budget, 0) + quantity
                if total > MAX_QUANTITY:
                    raise CapacityError(
                        "QUANTITY_OVERFLOW",
                        "the operation exceeds the safe quantity domain",
                    )
                totals[payload.budget] = total
    if not totals:
        raise CapacityError(
            "RESERVATION_REQUIRED",
            "no applicable coordinated reservation was established",
        )
    return totals


def holdings(db: sqlite3.Connection, op: Operation) -> list[sqlite3.Row]:
    return list(
        db.execute(
            "SELECT * FROM capacity_hold WHERE operation_id=? ORDER BY budget", (op.id,)
        )
    )


def expire_unused(db: sqlite3.Connection, now: datetime) -> int:
    expired = [
        row
        for row in db.execute(
            """SELECT h.* FROM capacity_hold h
               LEFT JOIN invocation_progress p ON p.operation_id=h.operation_id
               WHERE h.state='RESERVED' AND COALESCE(p.phase,'')!='DISPATCH_PENDING'"""
        )
        if now >= datetime.fromisoformat(row["expires"])
    ]
    for hold in expired:
        db.execute(
            "UPDATE capacity_hold SET state='EXPIRED_UNUSED' WHERE id=?", (hold["id"],)
        )
        judgment(
            db,
            "RESERVATION_EXPIRED_UNUSED",
            now,
            operation=hold["operation_digest"],
            reservation=hold["id"],
        )
    return len(expired)


def usage(db: sqlite3.Connection, budget: Budget, principal: str | None = None) -> dict:
    rows = db.execute(
        "SELECT state, principal, quantity FROM capacity_hold WHERE budget=? AND scope=?",
        (budget.id, budget.scope),
    )
    committed = reserved = 0
    occupied: dict[str, int] = {}
    for row in rows:
        state = row["state"]
        if state == "COMMITTED":
            committed += row["quantity"]
        elif state in OUTSTANDING:
            reserved += row["quantity"]
        if state in LIVE:
            occupied[row["principal"]] = (
                occupied.get(row["principal"], 0) + row["quantity"]
            )
    available = budget.limit - committed - reserved
    draining = available < 0 or any(
        count > budget.ceilings.get(actor, 0) for actor, count in occupied.items()
    )
    child = occupied.get(principal, 0)
    if principal is not None:
        available = min(available, budget.ceilings.get(principal, 0) - child)
    return {
        "budget": budget.id,
        "scope": budget.scope,
        "unit": budget.unit,
        "limit": budget.limit,
        "committed": committed,
        "reserved": reserved,
        "available": 0 if draining else max(0, available),
        "actor_occupied": child,
        "mode": "DRAINING" if draining else "NORMAL",
        "liability": committed + reserved,
        "overage": max(0, committed + reserved - budget.limit),
    }


def reserve(
    db: sqlite3.Connection,
    spec: Governance,
    op: Operation,
    bound: sqlite3.Row,
    *,
    policy_epoch: int,
    authority_epoch: int,
    amounts: dict[str, int],
    now: datetime,
) -> dict:
    expire_unused(db, now)
    existing = holdings(db, op)
    if existing:
        if {row["budget"]: row["quantity"] for row in existing} != amounts:
            raise CapacityError(
                "RESERVATION_CONFLICT",
                "operation identity is already reserved with different terms",
            )
        if any(row["state"] != "RESERVED" for row in existing):
            raise CapacityError(
                "RESERVATION_TERMINAL", "the original capacity reservation has advanced"
            )
        validate(db, spec, op, bound, policy_epoch, authority_epoch, amounts, now)
        return {
            "status": "RESERVED",
            "reused": True,
            "reservations": [dict(row) for row in existing],
        }
    principal = op.document["actor"]["principal"]
    for budget_id, quantity in amounts.items():
        budget = spec.budgets[budget_id]
        observed = usage(db, budget, principal)
        if quantity > observed["available"]:
            record = judgment(
                db,
                "RESERVATION_REFUSED",
                now,
                operation=op.digest,
                governance={"revision": spec.revision, "digest": spec.digest},
                requested=quantity,
                **observed,
            )
            return {
                "status": "REFUSED",
                "code": "CAPACITY_EXHAUSTED",
                "judgment": record,
                "requested": quantity,
                **observed,
            }
    held = []
    for budget_id, quantity in sorted(amounts.items()):
        budget = spec.budgets[budget_id]
        terms = {
            "budget": budget.id,
            "scope": budget.scope,
            "unit": budget.unit,
            "quantity": quantity,
            "operation_digest": op.digest,
            "actor": op.document["actor"],
            "resource": op.document["resource"],
            "action": op.document["action"],
            "parameters_digest": op.document["parameters_digest"],
            "policy_epoch": policy_epoch,
            "authority_epoch": authority_epoch,
            "budget_pin": budget.digest,
            "binding": bound["binding"],
            "enforcement": json.loads(bound["data"])["enforcement_digest"],
            "expires": timestamp(now + timedelta(seconds=budget.ttl_seconds)),
            "issuer": "local_sqlite_aggregate",
        }
        identifier = digest({"domain": "kedgespec/reservation/v0.6", "terms": terms})
        db.execute(
            """INSERT INTO capacity_hold
          (id,operation_id,operation_digest,budget,scope,unit,principal,quantity,binding,
           policy_epoch,authority_epoch,budget_pin,expires,state)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'RESERVED')""",
            (
                identifier,
                op.id,
                op.digest,
                budget.id,
                budget.scope,
                budget.unit,
                principal,
                quantity,
                bound["binding"],
                policy_epoch,
                authority_epoch,
                budget.digest,
                terms["expires"],
            ),
        )
        held.append(
            judgment(
                db,
                "CAPACITY_RESERVED",
                now,
                reservation=identifier,
                terms=terms,
                governance={"revision": spec.revision, "digest": spec.digest},
            )
        )
    return {
        "status": "RESERVED",
        "reused": False,
        "reservations": [dict(row) for row in holdings(db, op)],
        "judgments": held,
    }


def validate(
    db: sqlite3.Connection,
    spec: Governance,
    op: Operation,
    bound: sqlite3.Row,
    policy_epoch: int,
    authority_epoch: int,
    amounts: dict[str, int],
    now: datetime,
) -> None:
    rows = holdings(db, op)
    if {row["budget"]: row["quantity"] for row in rows} != amounts:
        raise CapacityError(
            "RESERVATION_REQUIRED",
            "active requirements need exact matching reservations",
        )
    for row in rows:
        budget = spec.budgets[row["budget"]]
        if (
            row["operation_digest"] != op.digest
            or row["binding"] != bound["binding"]
            or row["principal"] != op.document["actor"]["principal"]
            or row["budget_pin"] != budget.digest
            or row["policy_epoch"] != policy_epoch
            or row["authority_epoch"] != authority_epoch
        ):
            raise CapacityError(
                "STALE_RESERVATION",
                "reservation scope or authority is no longer current",
            )
        if row["state"] not in {
            "RESERVED",
            "EFFECT_PENDING",
        } or now >= datetime.fromisoformat(row["expires"]):
            raise CapacityError(
                "RESERVATION_UNAVAILABLE", "the reservation has advanced or expired"
            )


def advance(
    db: sqlite3.Connection,
    op: Operation,
    before: str,
    after: str,
    now: datetime,
    receipt: str | None = None,
) -> None:
    if (before, after) not in {
        ("RESERVED", "EFFECT_PENDING"),
        ("RESERVED", "OUTCOME_UNKNOWN"),
        ("EFFECT_PENDING", "COMMITTED"),
        ("OUTCOME_UNKNOWN", "RELEASED"),
        ("RESERVED", "RELEASED"),
        ("COMMITTED", "RELEASED"),
    }:
        raise ValueError("invalid capacity transition")
    for row in holdings(db, op):
        if row["state"] != before:
            continue
        db.execute(
            "UPDATE capacity_hold SET state=?,receipt=COALESCE(?,receipt) WHERE id=?",
            (after, receipt, row["id"]),
        )
        judgment(
            db,
            f"CAPACITY_{after}",
            now,
            operation=op.digest,
            reservation=row["id"],
            budget=row["budget"],
            receipt=receipt or row["receipt"],
        )


def plan_impacts(
    path: Path, spec: Governance, *, contraction: str = "reject"
) -> list[dict]:
    """Observe outstanding liabilities without expiring leases or creating a target."""
    if not path.is_file():
        return []
    from contextlib import closing

    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='capacity_hold'"
            ).fetchone()
            is None
        ):
            return []
        live = list(
            db.execute(
                "SELECT * FROM capacity_hold WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
            )
        )
    impacts = []
    identities = sorted({(row["budget"], row["scope"], row["unit"]) for row in live})
    for budget_id, scope, unit in identities:
        rows = [
            row
            for row in live
            if (row["budget"], row["scope"], row["unit"]) == (budget_id, scope, unit)
        ]
        desired = spec.budgets.get(budget_id)
        committed = sum(row["quantity"] for row in rows if row["state"] == "COMMITTED")
        reserved = sum(row["quantity"] for row in rows if row["state"] in OUTSTANDING)
        principals = {
            p: sum(row["quantity"] for row in rows if row["principal"] == p)
            for p in sorted({row["principal"] for row in rows})
        }
        compatible = (
            desired is not None
            and desired.scope == scope
            and desired.unit == unit
            and desired.accounting == "concurrent_occupancy"
            and principals.keys() <= desired.ceilings.keys()
        )
        overcommitted = compatible and (
            committed + reserved > desired.limit
            or any(qty > desired.ceilings[p] for p, qty in principals.items())
        )
        blocked = not compatible or (overcommitted and contraction == "reject")
        impacts.append(
            {
                "budget": budget_id,
                "scope": scope,
                "unit": unit,
                "committed": committed,
                "reserved": reserved,
                "actor_occupied": principals,
                "desired_limit": desired.limit if desired else None,
                "blocked": blocked,
                **(
                    {"capacity_mode": "DRAINING" if overcommitted else "NORMAL"}
                    if contraction == "drain" and compatible
                    else {}
                ),
            }
        )
    return impacts
