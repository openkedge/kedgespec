"""Typed, append-only reasoning indexes with bounded alternative supports."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from ..serialization import ValidationError, canonical_json, digest, validate_structure

VERSION = "0.7"
CATEGORY = {
    claim: category
    for category, claims in {
        "epistemic": "observation evidence_authenticated evidence_rejected assumption fact_established fact_contradicted evidence_expired evidence_superseded",
        "discretionary": "alternative_considered preference preference_defeated tenet_deviation candidate_selected alternative_not_considered",
        "mandatory": "feasibility authorization requirement_outstanding requirement_satisfied",
        "execution": "reservation operation_binding authority_grant authority_revoked admission effect_outcome duty",
        "lifecycle": "governance_plan approval adoption governance_verification drift supersession revalidation",
    }.items()
    for claim in claims.split()
}
CONSEQUENCES = {
    "tenet": "RECONSIDER_PREFERENCE",
    "mandate": "REVALIDATE_AUTHORITY",
    "hard_policy": "REEVALUATE_MANDATORY",
    "evidence": "REFRESH_EVIDENCE",
    "reservation": "REACQUIRE_RESERVATION",
    "authority_epoch": "REVALIDATE_AUTHORITY",
    "resource_version": "RECHECK_TARGET",
    "effect_receipt": "RECONCILE_OUTCOME",
    "obligation": "REEVALUATE_DUTY",
    "policy": "REEVALUATE_MANDATORY",
    "approval": "REVALIDATE_APPROVAL",
    "judgment": "REVALIDATE_SUPPORT",
}
CAUSAL = frozenset(
    {"SUPPORTED_BY", "DERIVED_FROM", "AUTHORIZED_BY", "RESERVED_UNDER", "TRIGGERS"}
)
RELATIONS = CAUSAL | {
    "EVALUATED_UNDER",
    "PREFERRED_OVER",
    "DEFEATED_BY",
    "REQUIRES",
    "BOUND_TO",
    "COMMITTED_AS",
    "SUPERSEDES",
    "INVALIDATES",
    "RECONCILES",
}
ROLE_ASSURANCE = {
    "agent": {"AGENT_REPORTED", "UNVERIFIED_ASSUMPTION", "UNRESOLVED"},
    "reference": {"FORMAL_REFERENCE", "UNRESOLVED", "HYPOTHETICAL"},
    "operator": {"HISTORICAL_RECORD", "UNRESOLVED", "ATTRIBUTED_OBSERVATION"},
    "provider": {
        "AUTHENTICATED_EVIDENCE",
        "NATIVE_PROVIDER",
        "QUALIFIED_EFFECT_RECEIPT",
        "OBSERVED_LOCAL_TRANSACTION",
        "HISTORICAL_RECORD",
        "UNRESOLVED",
    },
    "verifier": {
        "VERIFIED_DERIVATION",
        "QUALIFIED_EFFECT_RECEIPT",
        "HISTORICAL_RECORD",
        "UNRESOLVED",
    },
}
WHY_NOT = {
    "EXPLICIT_PROHIBITION": "PROHIBITED",
    "MISSING_MANDATE": "MISSING_DELEGATED_AUTHORITY",
    "INVALID_EVIDENCE": "INVALID_EVIDENCE",
    "MISSING_EVIDENCE": "MISSING_EVIDENCE",
    "CAPACITY_EXHAUSTED": "BUDGET_UNAVAILABLE",
    "REQUIRES_APPROVAL": "APPROVAL_OUTSTANDING",
    "TARGET_VERSION_CHANGED": "TARGET_PRECONDITION_FAILED",
    "TARGET_HEALTH_PRECONDITION": "TARGET_PRECONDITION_FAILED",
    "LOWER_PREFERENCE": "LESS_PREFERRED",
    "OMITTED": "CANDIDATE_OMITTED",
    "UNSUPPORTED": "UNSUPPORTED_EVALUATION",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS judgment (
    sequence INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, tenant TEXT NOT NULL,
    operation TEXT, operation_id TEXT, claim TEXT NOT NULL, native_domain TEXT, native_id TEXT,
    record TEXT NOT NULL, UNIQUE(tenant,native_domain,native_id)
);
CREATE INDEX IF NOT EXISTS judgments_by_operation ON judgment(tenant,operation);
CREATE INDEX IF NOT EXISTS judgments_by_operation_id ON judgment(tenant,operation_id);
CREATE TABLE IF NOT EXISTS relation (
    source TEXT NOT NULL, destination TEXT NOT NULL, kind TEXT NOT NULL,
    causal INTEGER NOT NULL, PRIMARY KEY(source,destination,kind)
);
CREATE INDEX IF NOT EXISTS relations_by_destination ON relation(destination,source);
CREATE TABLE IF NOT EXISTS dependency (
    judgment TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL,
    PRIMARY KEY(judgment,kind,key)
);
CREATE INDEX IF NOT EXISTS dependencies_by_key ON dependency(key,kind,judgment);
"""


class ViewLevel(StrEnum):
    FULL = "FULL"
    REDACTED = "REDACTED"
    HIDDEN = "HIDDEN"


@dataclass(frozen=True)
class View:
    tenant: str
    principal: str
    scopes: frozenset[str]
    privileged: bool = False


@dataclass(frozen=True)
class Writer:
    """Role assigned by the authenticator of the host process."""

    tenant: str
    issuer: str
    role: str


@dataclass(frozen=True)
class Present:
    pin: str
    # A matching pin can still be contradicted, withdrawn, or superseded.
    status: str = "CURRENT"


@dataclass(frozen=True)
class Context:
    now: datetime
    subject: Mapping[str, str | None]
    governance: str
    trusted_issuers: frozenset[str]
    pins: Mapping[tuple[str, str], Present] = field(default_factory=dict)


def support(kind: str, key: str, pin: str, expires_at: str | None = None) -> dict:
    return {"type": kind, "key": key, "pin": pin, "expires_at": expires_at}


def identity(body: dict) -> str:
    return digest({"domain": f"kedgespec/reasoning-record/v{VERSION}", "body": body})


def make_record(
    *,
    claim: str,
    verdict: str,
    issuer: str,
    tenant: str,
    subject: dict,
    governance: dict,
    at: str,
    owner: str,
    plane: str,
    assurance: str,
    summary: str,
    disclosure: str = "RESTRICTED",
    coverage: str = "PARTIAL",
    support_sets: tuple = (),
    reason: str | None = None,
    rules: tuple[str, ...] = (),
    evidence: tuple[str, ...] = (),
    requirements: tuple[str, ...] = (),
    source: dict | None = None,
    valid_until: str | None = None,
    provider: str | None = None,
    contract: str | None = None,
    reservation: str | None = None,
) -> dict:
    body = {
        "version": VERSION,
        "claim": claim,
        "verdict": verdict,
        "issuer": issuer,
        "tenant": tenant,
        "subject": subject,
        "plane": plane,
        "assurance": assurance,
        "governance": governance,
        "at": at,
        "valid_until": valid_until,
        "owner": owner,
        "disclosure": disclosure,
        "summary": summary,
        "reason": reason,
        "rules": list(dict.fromkeys(rules)),
        "evidence": list(dict.fromkeys(evidence)),
        "requirements": list(dict.fromkeys(requirements)),
        "coverage": coverage,
        "support_sets": [list(items) for items in support_sets],
        "source": source,
        "contract": contract,
        "reservation": reservation,
        "provider": provider,
    }
    result = {"id": identity(body), **body}
    verify_record(result)
    return result


def verify_record(record: dict) -> None:
    validate_structure("reasoning-record", record, VERSION)
    if record["id"] != identity(
        {key: value for key, value in record.items() if key != "id"}
    ):
        raise ValidationError("reasoning record identity differs from its contents")
    if record["valid_until"] and datetime.fromisoformat(
        record["valid_until"]
    ) <= datetime.fromisoformat(record["at"]):
        raise ValidationError("judgment validity must end after issue time")


def _level(record: dict, view: View) -> ViewLevel:
    if record["tenant"] != view.tenant or record["subject"]["scope"] not in view.scopes:
        return ViewLevel.HIDDEN
    if (
        view.privileged
        or record["owner"] == view.principal
        or record["disclosure"] == "SHARED"
    ):
        return ViewLevel.FULL
    return ViewLevel.HIDDEN if record["disclosure"] == "PRIVATE" else ViewLevel.REDACTED


def _visible(record: dict, view: View) -> dict | None:
    level = _level(record, view)
    if level == ViewLevel.FULL:
        return record
    if level == ViewLevel.REDACTED:
        return {
            "id": record["id"],
            "claim": record["claim"],
            "verdict": record["verdict"],
            "assurance": record["assurance"],
            "disclosure": "EXPLANATION_RESTRICTED",
        }
    return None


def modality_error(source: dict, target: dict) -> str | None:
    src, dest = CATEGORY[source["claim"]], target["claim"]
    if src == "discretionary" and dest in {
        "authorization",
        "admission",
        "authority_grant",
    }:
        return "PREFERENCE_AS_AUTHORITY"
    if source["claim"] == "feasibility" and dest == "admission":
        return "SNAPSHOT_AS_ADMISSION"
    if source["claim"] == "evidence_authenticated" and dest == "fact_established":
        return "AUTHENTICATION_AS_FACTUAL_TRUTH"
    if (
        source["claim"] == "reservation"
        and dest == "admission"
        and (
            not source["subject"].get("operation")
            or source["subject"].get("operation") != target["subject"].get("operation")
        )
    ):
        return "RESERVATION_FOR_OTHER_OPERATION"
    if (
        source["claim"] == "authority_grant"
        and dest == "effect_outcome"
        and target["verdict"] == "COMMITTED"
    ):
        return "GRANT_AS_EFFECT"
    if (
        source["claim"] == dest == "duty"
        and source["verdict"] == "PENDING"
        and target["verdict"] == "SATISFIED"
    ):
        return "PENDING_DUTY_AS_FULFILLMENT"
    return None


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        with self._connection() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _get(db: sqlite3.Connection, key: str) -> dict | None:
        row = db.execute("SELECT record FROM judgment WHERE id=?", (key,)).fetchone()
        if row is None:
            return None
        record = json.loads(row["record"])
        verify_record(record)
        if record["id"] != key:
            raise ValidationError("stored judgment differs from its index")
        return record

    def append(self, record: dict, writer: Writer) -> bool:
        verify_record(record)
        if (
            (
                record["claim"] == "effect_outcome"
                and record["verdict"] == "COMMITTED"
                and (
                    record["assurance"] != "QUALIFIED_EFFECT_RECEIPT"
                    or not record["source"]
                )
            )
            or record["tenant"] != writer.tenant
            or record["issuer"] != writer.issuer
            or record["assurance"] not in ROLE_ASSURANCE.get(writer.role, set())
            or (
                writer.role == "agent"
                and CATEGORY[record["claim"]] not in {"epistemic", "discretionary"}
            )
            or (record["coverage"] == "COMPLETE" and writer.role == "agent")
        ):
            raise ValidationError(
                "the enrolled writer cannot issue this judgment or assurance"
            )
        native = record["source"] or {}
        subject = record["subject"]
        with self._connection(write=True) as db:
            row = self._get(db, record["id"])
            if row is not None:
                if row != record:
                    raise ValidationError("reasoning identity conflict")
                return False
            try:
                db.execute(
                    """INSERT INTO judgment(id,tenant,operation,operation_id,claim,native_domain,native_id,record)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        record["id"],
                        record["tenant"],
                        subject.get("operation"),
                        subject.get("operation_id"),
                        record["claim"],
                        native.get("domain"),
                        native.get("id"),
                        canonical_json(record),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValidationError(
                    "provider-native record is already indexed with different content"
                ) from exc
            for group in record["support_sets"]:
                for member in group:
                    db.execute(
                        "INSERT OR IGNORE INTO dependency VALUES(?,?,?)",
                        (record["id"], member["type"], member["key"]),
                    )
                    if member["type"] == "judgment":
                        self._link(db, record["id"], member["key"], "SUPPORTED_BY")
            incoming = list(
                db.execute(
                    "SELECT source,kind FROM relation WHERE destination=?",
                    (record["id"],),
                )
            )
            for relation in incoming:
                self._check_relation(
                    db, relation["source"], record["id"], relation["kind"]
                )
            return True

    def _check_relation(
        self, db: sqlite3.Connection, source: str, destination: str, kind: str
    ) -> None:
        parent, child = self._get(db, source), self._get(db, destination)
        if parent and child and parent["tenant"] != child["tenant"]:
            raise ValidationError("judgment relationships cannot cross tenants")
        if (
            kind == "SUPPORTED_BY"
            and parent
            and child
            and modality_error(child, parent)
        ):
            raise ValidationError(
                modality_error(child, parent) or "invalid normative support"
            )

    def _link(
        self, db: sqlite3.Connection, source: str, destination: str, kind: str
    ) -> None:
        if kind not in RELATIONS:
            raise ValidationError("unsupported reasoning relationship")
        self._check_relation(db, source, destination, kind)
        causal = kind in CAUSAL
        cycle = (
            causal
            and db.execute(
                """
          WITH RECURSIVE reachable(id) AS (
            SELECT ? UNION SELECT r.destination FROM relation r JOIN reachable q ON r.source=q.id WHERE r.causal=1
          ) SELECT 1 FROM reachable WHERE id=?
        """,
                (destination, source),
            ).fetchone()
        )
        if cycle:
            raise ValidationError("circular causal justification")
        db.execute(
            "INSERT OR IGNORE INTO relation VALUES(?,?,?,?)",
            (source, destination, kind, int(causal)),
        )

    def link(self, source: str, destination: str, kind: str, view: View) -> None:
        if kind == "SUPPORTED_BY" or not view.privileged:
            raise ValidationError(
                "support edges are declared by the originating writer"
            )
        with self._connection(write=True) as db:
            first, second = self._get(db, source), self._get(db, destination)
            if any(
                row is None or _level(row, view) != ViewLevel.FULL
                for row in (first, second)
            ):
                raise ValidationError(
                    "reasoning relationship endpoints are not accessible"
                )
            self._link(db, source, destination, kind)

    def why(self, key: str, view: View) -> dict:
        with self._connection() as db:
            record = self._get(db, key)
            if record is None or _level(record, view) == ViewLevel.HIDDEN:
                return {"status": "UNKNOWN"}
            visible = _visible(record, view)
            if _level(record, view) == ViewLevel.REDACTED:
                return {"status": "EXPLANATION_RESTRICTED", "judgment": visible}
            links = []
            for row in db.execute(
                "SELECT destination,kind FROM relation WHERE source=? ORDER BY kind,destination",
                (key,),
            ):
                target = self._get(db, row["destination"])
                links.append(
                    {
                        "kind": row["kind"],
                        "judgment": _visible(target, view) if target else None,
                    }
                )
            hidden = any(
                link["judgment"] is None or "summary" not in link["judgment"]
                for link in links
            )
            if hidden and visible:
                visible = {**visible, "support_sets": None, "rules": (), "evidence": ()}
            return {
                "status": "PARTIALLY_RESOLVED"
                if hidden or record["coverage"] != "COMPLETE"
                else "RECORDED",
                "judgment": visible,
                "relationships": links,
            }

    def trace(self, operation: str, view: View) -> list[dict]:
        with self._connection() as db:
            return self._views(
                db,
                db.execute(
                    "SELECT id FROM judgment WHERE tenant=? AND (operation=? OR operation_id=?) ORDER BY sequence",
                    (view.tenant, operation, operation),
                ),
                view,
            )

    def dependents(self, reference: str, view: View) -> list[dict]:
        with self._connection() as db:
            return self._views(
                db,
                db.execute(
                    """
                SELECT DISTINCT j.id,j.sequence FROM judgment j
                LEFT JOIN dependency d ON d.judgment=j.id LEFT JOIN relation r ON r.source=j.id
                WHERE j.tenant=? AND (d.key=? OR r.destination=?) ORDER BY j.sequence
            """,
                    (view.tenant, reference, reference),
                ),
                view,
            )

    def _views(self, db: sqlite3.Connection, rows, view: View) -> list[dict]:
        return [
            item
            for row in rows
            if (record := self._get(db, row["id"])) is not None
            if (item := _visible(record, view)) is not None
        ]

    def requirements(self, operation: str, view: View) -> list[dict]:
        return [
            row
            for row in self.trace(operation, view)
            if row["claim"]
            in {
                "requirement_outstanding",
                "requirement_satisfied",
                "reservation",
                "admission",
                "duty",
            }
        ]

    def why_not(
        self, operation: str, view: View, context: Context | None = None
    ) -> dict:
        rows = self.trace(operation, view)
        if not rows:
            return {"status": "NOT_CONSIDERED"}
        grounds = []
        for row in rows:
            if row.get("disclosure") == "EXPLANATION_RESTRICTED":
                grounds.append(
                    {
                        "judgment": row["id"],
                        "reason": "EXPLANATION_RESTRICTED",
                        "verdict": row["verdict"],
                    }
                )
                continue
            reason = WHY_NOT.get(row.get("reason") or "")
            if reason:
                grounds.append(
                    {"judgment": row["id"], "reason": reason, "verdict": row["verdict"]}
                )
            if context and self.revalidate(row["id"], context, view)["status"] in {
                "STALE",
                "SUPERSEDED",
                "CONTRADICTED",
            }:
                grounds.append({"judgment": row["id"], "reason": "STALE_JUDGMENT"})
        return {"status": "EXPLAINED" if grounds else "UNKNOWN", "grounds": grounds}

    def revalidate(self, key: str, context: Context, view: View) -> dict:
        with self._connection() as db:
            record = self._get(db, key)
            if record is None or _level(record, view) != ViewLevel.FULL:
                return {"status": "NOT_DISCLOSABLE"}
            return self._assess(db, record, context, view, {}, depth=0)

    def _assess(
        self,
        db: sqlite3.Connection,
        record: dict,
        context: Context,
        view: View,
        cache: dict[str, dict],
        *,
        depth: int,
    ) -> dict:
        key = record["id"]
        if key in cache:
            return cache[key]
        if depth >= 64 or _level(record, view) != ViewLevel.FULL:
            return {"status": "UNDETERMINED"}
        if record["issuer"] not in context.trusted_issuers:
            return {"status": "INSUFFICIENT_ASSURANCE"}
        if (
            record["claim"] == "effect_outcome"
            and record["verdict"] == "COMMITTED"
            and record["assurance"] == "QUALIFIED_EFFECT_RECEIPT"
        ):
            return {"status": "HISTORICAL", "effect_preserved": True}
        if context.now < datetime.fromisoformat(record["at"]):
            return {"status": "UNDETERMINED"}
        expiry = record["valid_until"]
        if expiry and context.now >= datetime.fromisoformat(expiry):
            return {"status": "STALE", "consequence": "EXPIRED_JUDGMENT"}
        alternatives = []
        for group in record["support_sets"]:
            issues = []
            for member in group:
                cause = self._member_issue(db, member, context, view, cache, depth)
                if cause:
                    referenced = (
                        self._get(db, member["key"])
                        if member["type"] == "judgment"
                        else None
                    )
                    disclose = (
                        referenced is None or _level(referenced, view) == ViewLevel.FULL
                    )
                    issues.append(
                        {
                            "status": cause,
                            "type": member["type"],
                            "key": member["key"] if disclose else None,
                            "consequence": CONSEQUENCES[member["type"]],
                        }
                    )
            if not issues:
                state = "SUPPORTED"
            elif any(
                row["status"] in {"STALE", "SUPERSEDED", "CONTRADICTED"}
                for row in issues
            ):
                state = next(
                    value
                    for value in ("CONTRADICTED", "SUPERSEDED", "STALE")
                    if any(row["status"] == value for row in issues)
                )
            else:
                state = "UNDETERMINED"
            alternatives.append({"status": state, "issues": issues})
        statuses = {item["status"] for item in alternatives}
        if record["coverage"] != "COMPLETE" or not statuses:
            result = "UNDETERMINED"
        else:
            result = next(
                iter(
                    status
                    for status in (
                        "SUPPORTED",
                        "UNDETERMINED",
                        "CONTRADICTED",
                        "SUPERSEDED",
                        "STALE",
                    )
                    if status in statuses
                )
            )
        assessment = {"status": result, "support_sets": alternatives}
        cache[key] = assessment
        return assessment

    def _member_issue(
        self,
        db,
        member: dict,
        context: Context,
        view: View,
        cache: dict[str, dict],
        depth: int,
    ) -> str | None:
        expiry = member["expires_at"]
        if expiry and context.now >= datetime.fromisoformat(expiry):
            return "STALE"
        kind, key, pin = member["type"], member["key"], member["pin"]
        if kind == "judgment":
            related = self._get(db, key)
            if (
                related is None
                or related["id"] != pin
                or _level(related, view) != ViewLevel.FULL
            ):
                return "UNDETERMINED"
            result = self._assess(db, related, context, view, cache, depth=depth + 1)[
                "status"
            ]
            return None if result in {"SUPPORTED", "HISTORICAL"} else result
        current = context.pins.get((kind, key))
        if current is None or current.status not in {
            "CURRENT",
            "CONTRADICTED",
            "SUPERSEDED",
        }:
            return "UNDETERMINED"
        if current.status != "CURRENT":
            return current.status
        return None if current.pin == pin else "STALE"

    def reuse(self, key: str, claim: str, context: Context, view: View) -> dict:
        with self._connection() as db:
            original = self._get(db, key)
            if original is None or _level(original, view) != ViewLevel.FULL:
                return {"status": "NOT_DISCLOSABLE"}
            source = original["subject"]
            epistemic = CATEGORY[original["claim"]] == "epistemic"
            keys = (
                ("scope", "resource", "action")
                if epistemic
                else (
                    "scope",
                    "resource",
                    "action",
                    "operation",
                    "parameters",
                    "principal",
                    "workload",
                    "authority",
                )
                if original["claim"]
                in {"authorization", "admission", "authority_grant", "reservation"}
                else tuple(source)
            )
            if original["claim"] != claim or any(
                not source.get(field) or source.get(field) != context.subject.get(field)
                for field in keys
            ):
                return {"status": "INCOMPATIBLE_CONTEXT"}
            if original["assurance"] in {
                "AGENT_REPORTED",
                "UNVERIFIED_ASSUMPTION",
                "UNRESOLVED",
                "HYPOTHETICAL",
            }:
                return {"status": "INSUFFICIENT_ASSURANCE"}
            if not epistemic and original["governance"]["digest"] != context.governance:
                return {"status": "REQUIRES_REVALIDATION"}
            assessment = self._assess(db, original, context, view, {}, depth=0)
        status = assessment["status"]
        if status == "SUPPORTED":
            return {"status": "REUSABLE", "judgment": key, "use": "EXPLANATORY_SUPPORT"}
        if status in {"UNDETERMINED", "INSUFFICIENT_ASSURANCE"}:
            return {"status": status}
        return {"status": "REQUIRES_REVALIDATION", "assessment": assessment}

    def record_revalidation(
        self, original: str, context: Context, writer: Writer, view: View
    ) -> dict:
        prior = self.why(original, view).get("judgment")
        if not prior or "summary" not in prior or writer.role != "reference":
            raise ValidationError(
                "reference revalidation requires access to the original judgment"
            )
        result = self.revalidate(original, context, view)
        record = make_record(
            claim="revalidation",
            verdict=result["status"],
            issuer=writer.issuer,
            tenant=view.tenant,
            subject=prior["subject"],
            governance=prior["governance"],
            at=context.now.isoformat(),
            owner=prior["owner"],
            plane="reference",
            assurance="FORMAL_REFERENCE",
            summary="Current applicability assessed against explicit reported dependencies.",
            disclosure=prior["disclosure"],
            rules=tuple(prior["rules"]),
            evidence=tuple(prior["evidence"]),
        )
        self.append(record, writer)
        if view.privileged:
            self.link(record["id"], original, "RECONCILES", view)
        return record

    def compare(self, left: str, right: str, view: View) -> dict:
        with self._connection() as db:
            first, second = self._get(db, left), self._get(db, right)
            if (
                first is None
                or second is None
                or any(_level(row, view) != ViewLevel.FULL for row in (first, second))
            ):
                return {"status": "INCOMPLETE_INFORMATION"}
            if CATEGORY[first["claim"]] != CATEGORY[second["claim"]]:
                return {
                    "status": "DIFFERENT_MODALITIES",
                    "verdicts": [first["verdict"], second["verdict"]],
                }
            if first["claim"] != second["claim"]:
                return {"status": "DIFFERENT_QUERY"}
            if first["claim"] == "preference":
                edges = {
                    (row["source"], row["destination"])
                    for row in db.execute(
                        "SELECT source,destination FROM relation WHERE kind='PREFERRED_OVER' AND source IN (?,?) AND destination IN (?,?)",
                        (left, right, left, right),
                    )
                }
                if {(left, right), (right, left)} <= edges:
                    return {"status": "PREFERENCE_CONFLICT"}
            differences = [
                label
                for label, lhs, rhs in (
                    (
                        "GOVERNANCE",
                        first["governance"]["digest"],
                        second["governance"]["digest"],
                    ),
                    (
                        "AUTHORITY",
                        first["subject"].get("authority"),
                        second["subject"].get("authority"),
                    ),
                    ("SUBJECT", first["subject"], second["subject"]),
                    ("EVIDENCE", first["evidence"], second["evidence"]),
                    ("TIME", first["at"], second["at"]),
                    ("ASSURANCE", first["assurance"], second["assurance"]),
                )
                if lhs != rhs
            ]
            if differences:
                return {"status": "DIFFERENT_CONTEXT", "differences": differences}
            if first["coverage"] != "COMPLETE" or second["coverage"] != "COMPLETE":
                return {"status": "INCOMPLETE_INFORMATION"}
            equivalents = {
                "CEDAR_AUTHORIZED": "AUTHORIZED",
                "AUTHORIZED_AT_SNAPSHOT": "AUTHORIZED",
                "CEDAR_DENIED": "DENIED",
                "NOT_AUTHORIZED": "DENIED",
            }
            a, b = (
                equivalents.get(row["verdict"], row["verdict"])
                for row in (first, second)
            )
            return {
                "status": "AGREES" if a == b else "ALIGNED_VERDICT_DIVERGENCE",
                "verdicts": [a, b],
            }


def what_if(
    document: dict, case_document: dict, *, usage: Mapping[str, dict] | None = None
) -> dict:
    from ..case import load_case
    from ..compiler.analysis import MandatoryRule
    from ..evaluation import evaluate
    from ..evidence import inspect_snapshot
    from ..nir import MAX_QUANTITY, Reservation, load_governance

    spec = load_governance(document)
    case = load_case(case_document)
    decisions = evaluate(spec, case)
    assessments = []
    if case.proposal is not None and usage is not None:
        action = case.proposal.action
        snapshot = inspect_snapshot(spec, case.proposal.snapshot, action)
        amounts: dict[str, int] = {}
        rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
        for rule in rules:
            if (
                not rule.selector.matches(action)
                or rule.when.evaluate(
                    lambda name: snapshot.lookup(name, snapshot.grounds), action
                )
                is not True
            ):
                continue
            for item in rule.requirements:
                if isinstance(item.payload, Reservation):
                    qty = item.payload.quantity.operand
                    if item.payload.quantity.op == "literal" and type(qty) is int:
                        amounts[item.payload.budget] = (
                            amounts.get(item.payload.budget, 0) + qty
                        )
        for budget in spec.budgets.values():
            if budget.scope != action["scope"]:
                continue
            qty = amounts.get(budget.id)
            observation = usage.get(budget.id, {})
            total, actor = (
                observation.get("occupied"),
                observation.get("actor_occupied"),
            )
            state = "UNDETERMINED"
            if budget.accounting == "concurrent_occupancy" and all(
                type(value) is int and 0 <= value <= MAX_QUANTITY
                for value in (total, actor, qty)
            ):
                assert (
                    isinstance(total, int)
                    and isinstance(actor, int)
                    and isinstance(qty, int)
                )
                if actor <= total and qty > 0:
                    state = (
                        "CAPACITY_POSSIBLE"
                        if (
                            total + qty <= budget.limit
                            and actor + qty
                            <= budget.ceilings.get(action["principal"], 0)
                        )
                        else "CAPACITY_UNAVAILABLE"
                    )
            assessments.append({"budget": budget.id, "quantity": qty, "status": state})
    return {
        "assurance": "HYPOTHETICAL",
        "governance": {"revision": spec.revision, "digest": spec.digest},
        "judgments": [
            {
                "claim": item.type,
                "verdict": item.verdict,
                "rules": list(item.rule_references),
                "requirements": [req.id for req in item.outstanding_requirements],
            }
            for item in decisions
        ],
        "budget_assessments": assessments,
    }


def emit(tracer, record: dict) -> bool:
    """Emit only correlation fields to an optional application-managed OTel tracer."""
    try:
        subject = record["subject"]
        attributes = {
            "judgment.id": record["id"],
            "judgment.claim": record["claim"],
            "governance.revision": record["governance"]["revision"],
            "governance.digest": record["governance"]["digest"],
            "operation.id": subject.get("operation"),
            "agent.workload": subject.get("workload"),
            "provider.id": record["provider"],
            "contract.id": record["contract"],
            "reservation.id": record["reservation"],
            "evidence.ids": record["evidence"],
        }
        with tracer.start_as_current_span("kedgespec.reasoning") as span:
            for key, value in attributes.items():
                if value is not None:
                    span.set_attribute(f"kedgespec.{key}", value)
    except (RuntimeError, OSError, ValueError, TypeError, AttributeError):
        return False
    return True
