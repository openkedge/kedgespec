"""Experiment E6: Bounded Process-Separated Cross-Plane RPC Qualification (Revision 6).

Protocol: Option A — Acknowledged Revocation Barrier over 4 isolated OS subprocesses
communicating strictly over loopback HTTP/JSON-RPC, backed by pinned KedgeSpec 0.8.0a4
(fail-closed TrustedWitnessVerifier + admit_verified_witnesses + SQLiteSingleUseEvidenceStore
+ ObligationAutomaton + M7 ReasoningLedger):

  Process 1 (control)     : Compiled CedarAdapter (cedarpy 4.12.2) + durable control.sqlite
                            + TrustedWitnessVerifier signer + acknowledged-barrier /revoke
                            & /rollover (mandatory vs. compatible tenet-only)
  Process 2 (coordinator) : Durable SQLite reservation coordinator daemon (coord.sqlite,
                            8-field 6-state automaton, TrustedWitnessVerifier signer,
                            terminal non-commit fence RPC bound to op+resource+incarnation)
  Process 3 (target)      : Protected target execution proxy persisting epoch_state,
                            principal_epochs (monotonic, anti-rollback), fenced_ops,
                            committed_ops + receipt_outbox atomically in target.sqlite,
                            durable SQLiteSingleUseEvidenceStore, native Procedure 1b
                            (TrustedWitnessVerifier + admit_verified_witnesses), retryable
                            outbox delivery to Monitor, and injectable TCP ack-drop faults
  Process 4 (monitor)     : Durable ObligationAutomaton (monitor.sqlite with idempotent
                            (trigger_effect_id, rule_id) deduplication) + M7 Ledger (nrl.sqlite)

Publication Classification (Section 18): Classification 2 — Bounded process-separated
qualification (single-host, single-coordinator, loopback HTTP/JSON-RPC, reachable-target
revocation barrier; geo-distributed multi-writer consensus remains explicitly deferred).
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pin_loader import PINNED_COMMIT, PINNED_VERSION, ensure_pinned_kedgespec

EXTRACT_DIR = ensure_pinned_kedgespec()

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.witnesses import (
    ExpectedReservation,
    SQLiteSingleUseEvidenceStore,
    TrustedWitnessVerifier,
    UntrustedWitnessClaim,
    WitnessVerificationError,
    admit_verified_witnesses,
)
from kedgespec.judgments import Verdict
from kedgespec.obligations import ObligationAutomaton
from kedgespec.reasoning.ledger import Context, Ledger, View, Writer, make_record
from kedgespec.serialization import digest as ks_digest

SEEDS = [101, 202, 303, 404, 505]
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
PRINCIPALS = ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")
# Strict positive integral bound leaving safe headroom inside signed 64-bit SQLite INTEGER storage.
MAX_SUPPORTED_QUANTITY = (1 << 62) - 1


class InvalidQuantityError(ValueError):
    """Raised when a reservation/commit/recovery quantity violates strict positive-integer semantics."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def validate_positive_int_quantity(
    raw: Any,
    *,
    field_name: str = "quantity",
    max_value: int = MAX_SUPPORTED_QUANTITY,
) -> int:
    """Enforce q_j > 0 as a strict JSON integer (rejects null, bool, float, str, <=0, >max_value)."""
    if raw is None:
        raise InvalidQuantityError("INVALID_QUANTITY_NULL", f"{field_name} must not be null")
    if isinstance(raw, bool):
        raise InvalidQuantityError("INVALID_QUANTITY_BOOL", f"{field_name} must not be boolean")
    if isinstance(raw, float):
        raise InvalidQuantityError("INVALID_QUANTITY_FRACTIONAL", f"{field_name} must not be fractional")
    if not isinstance(raw, int):
        raise InvalidQuantityError(
            "INVALID_QUANTITY_TYPE",
            f"{field_name} must be a JSON integer, got {type(raw).__name__}",
        )
    if raw <= 0:
        raise InvalidQuantityError(
            "INVALID_QUANTITY_NONPOSITIVE",
            f"{field_name} must be strictly positive (> 0), got {raw}",
        )
    if raw > max_value:
        raise InvalidQuantityError(
            "INVALID_QUANTITY_OVERFLOW",
            f"{field_name} exceeds supported integer bound {max_value}",
        )
    return raw


def validate_nonnegative_int(
    raw: Any,
    *,
    field_name: str,
    max_value: int = MAX_SUPPORTED_QUANTITY,
) -> int:
    """Enforce non-negative strict JSON integer (e.g., coordinator budget B >= 0)."""
    if raw is None or isinstance(raw, bool) or isinstance(raw, float) or not isinstance(raw, int):
        raise InvalidQuantityError("INVALID_INT_TYPE", f"{field_name} must be a non-negative integer")
    if raw < 0:
        raise InvalidQuantityError("INVALID_INT_NEGATIVE", f"{field_name} must be >= 0, got {raw}")
    if raw > max_value:
        raise InvalidQuantityError("INVALID_INT_OVERFLOW", f"{field_name} exceeds bound {max_value}")
    return raw

PROVIDERS = {
    "version": "0.2",
    "providers": [
        {
            "id": "cedar-control",
            "adapter": "cedar",
            "version": "4.12.2",
            "boundary": "control_pre_admission",
            "bindings": "kedgespec.snapshot/v0.2",
        },
        {
            "id": "agent-harness",
            "adapter": "harness",
            "version": "0.2",
            "boundary": "agent_deliberation",
            "bindings": "kedgespec.nir/v0.1+v0.2",
        },
    ],
}


def _canonical_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def canonical_operation_digest(
    *,
    op_id: str,
    principal: str,
    action_descriptor_id: str,
    resource_id: str,
    incarnation: str,
    quantity: int,
    idempotency_scope: str,
) -> str:
    """Canonical operation-content digest recomputed directly from validated executed operation fields."""
    qty = validate_positive_int_quantity(quantity, field_name="quantity")
    return ks_digest(
        {
            "op_id": op_id,
            "principal": principal,
            "action_descriptor_id": action_descriptor_id,
            "resource_id": resource_id,
            "incarnation": incarnation,
            "quantity": qty,
            "idempotency_scope": idempotency_scope,
        }
    )


def sign_payload(secret_hex: str, payload: dict[str, Any]) -> str:
    return hmac.new(bytes.fromhex(secret_hex), _canonical_bytes(payload), hashlib.sha256).hexdigest()


def verify_payload(secret_hex: str, payload: dict[str, Any], sig: str) -> bool:
    return isinstance(sig, str) and hmac.compare_digest(sign_payload(secret_hex, payload), sig)


def _gov_doc(revision: str, max_disruption: int, *, tenet_advisory: str | None = None) -> dict[str, Any]:
    tenets: list[dict[str, Any]] = []
    if tenet_advisory is not None:
        tenets.append(
            {
                "id": "T1-local-pref",
                "modality": "SHOULD",
                "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "restart_instance"}]},
                "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "failover_zone"}]},
                "advisory": tenet_advisory,
            }
        )
    return {
        "version": "0.2",
        "revision": revision,
        "facts": {
            "instance_unhealthy": "boolean",
            "projected_disruptions": "integer",
        },
        "mandates": [
            {
                "id": "M1-restart",
                "modality": "MAY",
                "selector": {
                    "principals": list(PRINCIPALS),
                    "actions": ["restart_instance"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "instance_unhealthy"},
            }
        ],
        "hard_policies": [
            {
                "id": "H2-disruption-limit",
                "modality": "MUST",
                "selector": {
                    "principals": ["*"],
                    "actions": ["restart_instance"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "condition": {
                    "op": "le",
                    "args": [
                        {"op": "fact", "name": "projected_disruptions"},
                        {"op": "literal", "type": "integer", "value": max_disruption},
                    ],
                },
            }
        ],
        "tenets": tenets,
        "obligations": [],
    }


def _mandatory_semantic_id(comp: Any) -> str:
    """Composite Mandatory Semantic Identity (msid) binding mandatory rules/Cedar, excluding advisory tenets."""
    return ks_digest(
        {
            "mandatory_mappings": [
                m for m in comp.manifest["rule_mappings"] if m["artifact"] == "cedar.policies.cedar"
            ],
            "cedar_policies": comp.artifacts.get("cedar.policies.cedar", b"").decode("utf-8"),
            "cedar_schema": comp.artifacts.get("cedar.schema.json", b"").decode("utf-8"),
        }
    )


def _claim_to_dict(c: UntrustedWitnessClaim) -> dict[str, Any]:
    return c.canonical_payload()


def _dict_to_claim(d: dict[str, Any]) -> UntrustedWitnessClaim:
    return UntrustedWitnessClaim(
        clause_id=d["clause_id"],
        rule_id=d["rule_id"],
        mandatory_semantic_id=d["mandatory_semantic_id"],
        action_descriptor_id=d["action_descriptor_id"],
        action_descriptor_version=d["action_descriptor_version"],
        operation_content_digest=d["operation_content_digest"],
        unique_operation_id=d["unique_operation_id"],
        idempotency_scope=d["idempotency_scope"],
        resource_id=d["resource_id"],
        resource_incarnation=d["resource_incarnation"],
        principal=d["principal"],
        delegated_authority_id=d["delegated_authority_id"],
        authority_domain=d["authority_domain"],
        provider_id=d["provider_id"],
        provider_version=d["provider_version"],
        authority_epoch=int(d["authority_epoch"]),
        evidence_id=d["evidence_id"],
        trusted_issuer=d["trusted_issuer"],
        preservation_class=d["preservation_class"],
        consistency_boundary=d["consistency_boundary"],
        t_eval=datetime.fromisoformat(d["t_eval"]),
        claimed_verdict=d["claimed_verdict"],
        t_valid_until=datetime.fromisoformat(d["t_valid_until"]) if d.get("t_valid_until") else None,
        clock_skew_bound_sec=float(d.get("clock_skew_bound_sec", 0.0)),
        requires_immediate_revocation=bool(d.get("requires_immediate_revocation", False)),
        lease_non_revocable_contract=bool(d.get("lease_non_revocable_contract", False)),
        is_historical_only=bool(d.get("is_historical_only", False)),
        target_requires_current_validity=bool(d.get("target_requires_current_validity", True)),
        state_dependencies=tuple(d.get("state_dependencies", ())),
        immutable_dependency_verified=bool(d.get("immutable_dependency_verified", False)),
        predicate_kind=d.get("predicate_kind", "boundary_predicate"),
        last_valid_index=int(d.get("last_valid_index", 0)),
        commit_index=int(d.get("commit_index", 1)),
        temporarily_false_before_last_valid=bool(d.get("temporarily_false_before_last_valid", False)),
        invalidated_after_last_valid=bool(d.get("invalidated_after_last_valid", False)),
        revalidation_state=d.get("revalidation_state", "NOT_NEEDED"),
        revalidated_at_commit=bool(d.get("revalidated_at_commit", False)),
        fenced_epoch_at_commit=(
            int(d["fenced_epoch_at_commit"]) if d.get("fenced_epoch_at_commit") is not None else None
        ),
        active_reservation_bound_op_id=d.get("active_reservation_bound_op_id"),
        reservation_id=d.get("reservation_id"),
        budget_id=d.get("budget_id"),
        accounting_epoch=int(d["accounting_epoch"]) if d.get("accounting_epoch") is not None else None,
        reserved_quantity=int(d["reserved_quantity"]) if d.get("reserved_quantity") is not None else None,
        target_version_checked_atomically=bool(d.get("target_version_checked_atomically", False)),
        evidence_reusability=d.get("evidence_reusability", "REUSABLE"),
        single_use_protected_fencing=bool(d.get("single_use_protected_fencing", False)),
    )


def _rpc_post(
    url: str,
    body: dict[str, Any],
    timeout: float = 10.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=True).encode("utf-8")
    req_headers = {"Content-Type": "application/json"}
    if headers:
        req_headers.update(headers)
    req = Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": raw}


def _rpc_get(url: str, timeout: float = 5.0) -> tuple[int, dict[str, Any]]:
    req = Request(url, method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": raw}


# ---------------------------------------------------------------------------
# Process 1: Control / Authorization Service (Durable SQLite + Option A Barrier)
# ---------------------------------------------------------------------------

def run_control_server(port: int, cfg: dict[str, Any]) -> None:
    db_path = Path(cfg["workdir"]) / "control.sqlite"
    secrets = cfg["secrets"]
    test_driver_token = cfg["test_driver_token"]
    target_url = cfg["urls"]["target"]
    issuer_keys = {k: bytes.fromhex(v) for k, v in secrets.items()}
    signer = TrustedWitnessVerifier(issuer_keys)
    lock = threading.Lock()

    def _compile_rev(rev: str, cap: int, tenet_advisory: str | None = None) -> tuple[CedarAdapter, str]:
        comp = compile_governance(_gov_doc(rev, cap, tenet_advisory=tenet_advisory), PROVIDERS)
        adapter = CedarAdapter(comp.spec, comp.cedar, comp.projection, ready=comp.ready)
        return adapter, _mandatory_semantic_id(comp)

    init_cedar, init_msid = _compile_rev("e6-gov-v1", 5)

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS gov_state (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                revision TEXT NOT NULL,
                max_disruption INTEGER NOT NULL,
                policy_epoch INTEGER NOT NULL,
                msid TEXT NOT NULL,
                domain_seq INTEGER NOT NULL DEFAULT 1,
                authority_domain TEXT NOT NULL DEFAULT 'e6-prod-dom-1'
            );
            CREATE TABLE IF NOT EXISTS auth_epochs (
                principal TEXT PRIMARY KEY,
                epoch INTEGER NOT NULL,
                revoked_json TEXT NOT NULL,
                disabled INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS revocation_log (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                revocation_id TEXT UNIQUE NOT NULL,
                authority_domain TEXT NOT NULL,
                principal TEXT NOT NULL,
                old_epoch INTEGER NOT NULL,
                new_epoch INTEGER NOT NULL,
                status TEXT NOT NULL,
                accepted_ts_ns INTEGER NOT NULL,
                effective_ts_ns INTEGER,
                sync_payload_json TEXT NOT NULL,
                sync_sig TEXT NOT NULL
            );
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO gov_state VALUES (1, 'e6-gov-v1', 5, 1, ?, 1, 'e6-prod-dom-1')", (init_msid,)
        )
        for p in PRINCIPALS:
            db.execute("INSERT OR IGNORE INTO auth_epochs VALUES (?, 1, '[]', 0)", (p,))
        db.commit()

    def _tx() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA synchronous=FULL")
        c.execute("BEGIN IMMEDIATE")
        return c

    def _reconcile_incomplete_barriers() -> dict[str, Any]:
        """Reconcile any persisted BARRIER_PENDING / BARRIER_INCOMPLETE revocations using their
        exact original revocation_id, authority_domain, and signed sync payload (Rev 7 Sec. 8)."""
        with lock:
            c = _tx()
            try:
                pending = [
                    dict(r)
                    for r in c.execute(
                        "SELECT * FROM revocation_log WHERE status IN ('BARRIER_PENDING','BARRIER_INCOMPLETE') ORDER BY seq"
                    )
                ]
                c.execute("COMMIT")
            finally:
                c.close()

        reconciled: list[str] = []
        still_pending: list[str] = []
        idempotent_acks: list[str] = []
        for row in pending:
            sync_payload = json.loads(row["sync_payload_json"])
            sync_sig = row["sync_sig"]
            try:
                code, resp = _rpc_post(
                    f"{target_url}/sync_epoch",
                    {"payload": sync_payload, "sig": sync_sig},
                    timeout=3.0,
                )
                barrier_ok = (code == 200 and bool(resp.get("barrier_acked")))
                was_dup = bool(resp.get("idempotent_duplicate"))
            except (URLError, OSError, Exception):
                barrier_ok = False
                was_dup = False

            ts_now = time.time_ns()
            with lock:
                c = _tx()
                try:
                    if barrier_ok:
                        c.execute(
                            "UPDATE revocation_log SET status='EFFECTIVE', effective_ts_ns=? WHERE seq=?",
                            (ts_now, row["seq"]),
                        )
                    else:
                        c.execute(
                            "UPDATE revocation_log SET status='BARRIER_INCOMPLETE' WHERE seq=?",
                            (row["seq"],),
                        )
                    c.execute("COMMIT")
                finally:
                    c.close()

            if barrier_ok:
                reconciled.append(row["revocation_id"])
                if was_dup:
                    idempotent_acks.append(row["revocation_id"])
            else:
                still_pending.append(row["revocation_id"])

        return {
            "checked": len(pending),
            "reconciled": reconciled,
            "idempotent_acks": idempotent_acks,
            "still_incomplete": still_pending,
        }

    # Reload persisted governance AND reconcile any incomplete revocation barriers on startup!
    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.row_factory = sqlite3.Row
        g = db.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
        cedar_holder = {"cedar": _compile_rev(g["revision"], g["max_disruption"])[0]}
    startup_reconcile = _reconcile_incomplete_barriers()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _is_test_driver(self) -> bool:
            return hmac.compare_digest(self.headers.get("X-E6-Test-Driver-Token", ""), test_driver_token)

        def _send(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                with lock:
                    c = _tx()
                    try:
                        g = c.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "role": "control", "pid": os.getpid(),
                    "policy_epoch": g["policy_epoch"], "msid": g["msid"],
                    "revision": g["revision"], "authority_domain": g["authority_domain"],
                    "startup_reconcile": startup_reconcile,
                })
                return
            if self.path == "/revocations":
                with lock:
                    c = _tx()
                    try:
                        rows = [dict(r) for r in c.execute("SELECT * FROM revocation_log ORDER BY seq")]
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"count": len(rows), "revocations": rows})
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/authorize":
                # Revision 7.1 Sec. 4 & 6: Enforce consistent positive-integer quantity validation
                # before evaluation/witness signing; observations remain trusted experimental fixtures.
                try:
                    raw_qty = body["quantity"] if "quantity" in body else 1
                    validate_positive_int_quantity(raw_qty, field_name="quantity")
                    raw_proj = body.get("projected_disruptions", 1)
                    proj_disrupt = validate_nonnegative_int(raw_proj, field_name="projected_disruptions")
                except InvalidQuantityError as exc:
                    self._send(400, {"authorized": False, "code": exc.code, "detail": str(exc)})
                    return
                with lock:
                    principal = body["principal"]
                    c = _tx()
                    try:
                        g = c.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
                        arow = c.execute("SELECT * FROM auth_epochs WHERE principal=?", (principal,)).fetchone()
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    if arow is None or arow["disabled"]:
                        self._send(200, {"authorized": False, "code": "PRINCIPAL_REVOKED"})
                        return
                    obs = (
                        Observation("o1", "instance_unhealthy", bool(body.get("instance_unhealthy", True)), T0, resource=body["resource"], source="monitor"),
                        Observation("o2", "projected_disruptions", proj_disrupt, T0, resource=body["resource"], source="coord"),
                    )
                    prop = Proposal(
                        {"principal": principal, "type": "restart_instance", "resource": body["resource"], "scope": "production"},
                        Snapshot(f"snap-{body['op_id']}", T0, obs),
                    )
                    j = cedar_holder["cedar"].authorize(prop)
                    if j.verdict is not Verdict.CEDAR_AUTHORIZED:
                        self._send(200, {"authorized": False, "code": j.verdict.value})
                        return
                    ev_reus = body.get("evidence_reusability", "REUSABLE")
                    claim = UntrustedWitnessClaim(
                        clause_id="M1-auth",
                        rule_id="M1-restart",
                        mandatory_semantic_id=g["msid"],
                        action_descriptor_id="act-restart",
                        action_descriptor_version="1.0",
                        operation_content_digest=body["digest"],
                        unique_operation_id=body["op_id"],
                        idempotency_scope="e6-rpc",
                        resource_id=body["resource"],
                        resource_incarnation=body["incarnation"],
                        principal=principal,
                        delegated_authority_id="M1-del",
                        authority_domain=g["authority_domain"],
                        provider_id="cedar-control",
                        provider_version="4.12.2",
                        authority_epoch=int(arow["epoch"]),
                        evidence_id=body.get("evidence_id", f"ev-auth-{body['op_id']}"),
                        trusted_issuer="control-svc",
                        preservation_class="revocable_authority",
                        consistency_boundary="e6-rpc-epoch-fence",
                        t_eval=T0,
                        claimed_verdict="FAVORABLE",
                        last_valid_index=0,
                        commit_index=1,
                        fenced_epoch_at_commit=int(arow["epoch"]),
                        evidence_reusability=ev_reus,
                        single_use_protected_fencing=(ev_reus == "SINGLE_USE"),
                    )
                    sig = signer.sign_claim(claim)
                    wdict = _claim_to_dict(claim)
                    policy_ep = int(g["policy_epoch"])
                    auth_dom = g["authority_domain"]
                self._send(200, {
                    "authorized": True, "witness": wdict,
                    "policy_epoch": policy_ep, "authority_domain": auth_dom, "sig": sig,
                })
                return

            if self.path == "/reconcile_revocations":
                res = _reconcile_incomplete_barriers()
                self._send(200, {"ok": True, **res})
                return

            if self.path == "/revoke":
                principal = body["principal"]
                barrier_dir = body.get("barrier_dir") if self._is_test_driver() else None
                post_target_barrier_dir = body.get("post_target_barrier_dir") if self._is_test_driver() else None
                drop_target_ack = bool(body.get("drop_target_ack", False)) and self._is_test_driver()
                with lock:
                    c = _tx()
                    try:
                        g = c.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
                        auth_domain = g["authority_domain"]
                        arow = c.execute("SELECT * FROM auth_epochs WHERE principal=?", (principal,)).fetchone()
                        old_ep = int(arow["epoch"])
                        new_ep = old_ep + 1
                        rev_list = sorted(set(json.loads(arow["revoked_json"]) + [old_ep]))
                        disabled = 1 if body.get("disable_principal", False) else int(arow["disabled"])
                        ts_accept = time.time_ns()
                        rev_id = f"rev-{auth_domain}-{principal}-{old_ep}-to-{new_ep}"
                        sync_payload = {
                            "kind": "auth_epoch_update",
                            "authority_domain": auth_domain,
                            "revocation_id": rev_id,
                            "principal": principal,
                            "new_auth_epoch": new_ep,
                            "revoked_epoch": old_ep,
                        }
                        sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                        c.execute(
                            "UPDATE auth_epochs SET epoch=?, revoked_json=?, disabled=? WHERE principal=?",
                            (new_ep, json.dumps(rev_list), disabled, principal),
                        )
                        cur = c.execute(
                            """INSERT INTO revocation_log(
                               revocation_id, authority_domain, principal, old_epoch, new_epoch,
                               status, accepted_ts_ns, effective_ts_ns, sync_payload_json, sync_sig)
                               VALUES (?,?,?,?,?,'BARRIER_PENDING',?,NULL,?,?)""",
                            (
                                rev_id, auth_domain, principal, old_ep, new_ep,
                                ts_accept, json.dumps(sync_payload, sort_keys=True), sync_sig,
                            ),
                        )
                        log_seq = cur.lastrowid
                        c.execute("COMMIT")
                    finally:
                        c.close()

                # Trusted test-driver pre-target synchronization barrier (for race & Fault Case A testing)
                if barrier_dir:
                    bpath = Path(barrier_dir)
                    tmp_flag = bpath / "revoke_accepted.flag.tmp"
                    tmp_flag.write_text(
                        json.dumps({"ts_ns": ts_accept, "new_epoch": new_ep, "revocation_id": rev_id})
                    )
                    os.replace(tmp_flag, bpath / "revoke_accepted.flag")
                    deadline = time.perf_counter() + 10.0
                    while not (bpath / "release_barrier.flag").exists() and time.perf_counter() < deadline:
                        time.sleep(0.005)

                # Option A: Acknowledged revocation barrier — target MUST durably install fence!
                sync_req: dict[str, Any] = {"payload": sync_payload, "sig": sync_sig}
                sync_headers = {"X-E6-Test-Driver-Token": test_driver_token} if drop_target_ack else None
                if drop_target_ack:
                    sync_req["drop_response"] = True
                try:
                    code, resp = _rpc_post(f"{target_url}/sync_epoch", sync_req, timeout=3.0, headers=sync_headers)
                    barrier_ok = (code == 200 and bool(resp.get("barrier_acked")))
                except (URLError, OSError, Exception) as exc:
                    barrier_ok = False
                    resp = {"error": str(exc)}

                # Trusted test-driver post-target, pre-control-commit barrier (Fault Case B: Target installed fence, Control crashes before recording EFFECTIVE)
                if post_target_barrier_dir and barrier_ok:
                    pb = Path(post_target_barrier_dir)
                    tmp_pb = pb / "target_fenced.flag.tmp"
                    tmp_pb.write_text(
                        json.dumps({"revocation_id": rev_id, "new_epoch": new_ep, "fence_ts_ns": resp.get("fence_ts_ns")})
                    )
                    os.replace(tmp_pb, pb / "target_fenced.flag")
                    deadline = time.perf_counter() + 10.0
                    while not (pb / "release_post_barrier.flag").exists() and time.perf_counter() < deadline:
                        time.sleep(0.005)

                ts_done = time.time_ns()
                with lock:
                    c = _tx()
                    try:
                        c.execute(
                            "UPDATE revocation_log SET status=?, effective_ts_ns=? WHERE seq=?",
                            ("EFFECTIVE" if barrier_ok else "BARRIER_INCOMPLETE", ts_done if barrier_ok else None, log_seq),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()

                if not barrier_ok:
                    self._send(503, {
                        "ok": False,
                        "effective": False,
                        "status": "REVOCATION_BARRIER_INCOMPLETE",
                        "revocation_id": rev_id,
                        "authority_domain": auth_domain,
                        "principal": principal,
                        "new_auth_epoch": new_ep,
                        "revoked_epoch": old_ep,
                        "accepted_ts_ns": ts_accept,
                        "sync_payload": sync_payload,
                        "sync_sig": sync_sig,
                        "detail": resp,
                    })
                    return

                self._send(200, {
                    "ok": True,
                    "effective": True,
                    "status": "EFFECTIVE",
                    "revocation_id": rev_id,
                    "authority_domain": auth_domain,
                    "principal": principal,
                    "new_auth_epoch": new_ep,
                    "revoked_epoch": old_ep,
                    "accepted_ts_ns": ts_accept,
                    "effective_ts_ns": ts_done,
                    "sync_payload": sync_payload,
                    "sync_sig": sync_sig,
                })
                return

            if self.path == "/rollover":
                new_rev = body["revision"]
                tenet_only = bool(body.get("tenet_only", False))
                new_cap = int(body.get("max_disruption", 5 if tenet_only else 2))
                advisory = body.get("tenet_advisory", "Updated advisory tenet text" if tenet_only else None)
                new_cedar, new_msid = _compile_rev(new_rev, new_cap, tenet_advisory=advisory)
                with lock:
                    c = _tx()
                    try:
                        g = c.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
                        old_msid = g["msid"]
                        old_pe = int(g["policy_epoch"])
                        auth_domain = g["authority_domain"]
                        msid_changed = (new_msid != old_msid)
                        new_pe = old_pe + (1 if msid_changed else 0)
                        c.execute(
                            "UPDATE gov_state SET revision=?, max_disruption=?, policy_epoch=?, msid=? WHERE singleton=1",
                            (new_rev, new_cap, new_pe, new_msid),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    cedar_holder["cedar"] = new_cedar
                    sync_payload = {
                        "kind": "policy_rollover",
                        "authority_domain": auth_domain,
                        "policy_epoch": new_pe,
                        "msid": new_msid,
                        "revision": new_rev,
                    }
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                code, resp = _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig}, timeout=3.0)
                barrier_ok = (code == 200 and bool(resp.get("barrier_acked")))
                self._send(200 if barrier_ok else 503, {
                    "ok": barrier_ok,
                    "effective": barrier_ok,
                    "policy_epoch": new_pe,
                    "msid": new_msid,
                    "msid_changed": msid_changed,
                    "revision": new_rev,
                })
                return

            if self.path == "/reset":
                # Trusted experimental fixture control — outside protected operational transition relation!
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                new_cedar, new_msid = _compile_rev("e6-gov-v1", 5)
                with lock:
                    c = _tx()
                    try:
                        g = c.execute("SELECT domain_seq FROM gov_state WHERE singleton=1").fetchone()
                        next_dom_seq = int(g["domain_seq"]) + 1
                        new_domain = f"e6-prod-dom-{next_dom_seq}"
                        c.execute(
                            """UPDATE gov_state
                               SET revision='e6-gov-v1', max_disruption=5, policy_epoch=1,
                                   msid=?, domain_seq=?, authority_domain=?
                               WHERE singleton=1""",
                            (new_msid, next_dom_seq, new_domain),
                        )
                        for p in PRINCIPALS:
                            c.execute("UPDATE auth_epochs SET epoch=1, revoked_json='[]', disabled=0 WHERE principal=?", (p,))
                        c.execute("DELETE FROM revocation_log")
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    cedar_holder["cedar"] = new_cedar
                    sync_payload = {
                        "kind": "reset",
                        "policy_epoch": 1,
                        "msid": new_msid,
                        "authority_domain": new_domain,
                    }
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                _rpc_post(
                    f"{target_url}/sync_epoch",
                    {"payload": sync_payload, "sig": sync_sig},
                    timeout=3.0,
                    headers={"X-E6-Test-Driver-Token": test_driver_token},
                )
                self._send(200, {"ok": True, "policy_epoch": 1, "msid": new_msid, "authority_domain": new_domain})
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process 2: Reservation Coordinator Daemon (Durable 8-Field Automaton)
# ---------------------------------------------------------------------------

def run_coordinator_server(port: int, cfg: dict[str, Any]) -> None:
    db_path = Path(cfg["workdir"]) / "coord.sqlite"
    secrets = cfg["secrets"]
    test_driver_token = cfg["test_driver_token"]
    target_url = cfg["urls"]["target"]
    issuer_keys = {k: bytes.fromhex(v) for k, v in secrets.items()}
    signer = TrustedWitnessVerifier(issuer_keys)
    db_lock = threading.Lock()

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS str_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
            INSERT OR IGNORE INTO meta VALUES ('budget', 3), ('fence_seq', 0), ('accounting_epoch', 1);
            INSERT OR IGNORE INTO str_meta VALUES ('authority_domain', 'e6-prod-dom-1');
            CREATE TABLE IF NOT EXISTS holds (
                op_id TEXT PRIMARY KEY,
                resv_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                principal TEXT NOT NULL,
                auth_epoch INTEGER NOT NULL,
                authority_domain TEXT NOT NULL,
                action_descriptor_id TEXT NOT NULL,
                idempotency_scope TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
                budget_id TEXT NOT NULL,
                accounting_epoch INTEGER NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                policy_epoch INTEGER NOT NULL,
                msid TEXT NOT NULL,
                fence_seq INTEGER NOT NULL,
                state TEXT NOT NULL,
                receipt_id TEXT,
                recovery_event_id TEXT
            );
            """
        )
        db.commit()

    def _tx() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA synchronous=FULL")
        c.execute("BEGIN IMMEDIATE")
        return c

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _is_test_driver(self) -> bool:
            return hmac.compare_digest(self.headers.get("X-E6-Test-Driver-Token", ""), test_driver_token)

        def _send(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"role": "coordinator", "pid": os.getpid()})
                return
            if self.path == "/state":
                with db_lock:
                    c = _tx()
                    try:
                        budget = c.execute("SELECT v FROM meta WHERE k='budget'").fetchone()[0]
                        acct_ep = c.execute("SELECT v FROM meta WHERE k='accounting_epoch'").fetchone()[0]
                        auth_dom = c.execute("SELECT v FROM str_meta WHERE k='authority_domain'").fetchone()[0]
                        rows = [dict(r) for r in c.execute("SELECT * FROM holds")]
                        active = sum(
                            r["quantity"] for r in rows
                            if r["state"] in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN", "COMMITTED")
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "budget": budget, "accounting_epoch": acct_ep,
                    "authority_domain": auth_dom, "active_liability": active, "holds": rows,
                })
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/reset":
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                try:
                    budget = validate_nonnegative_int(body.get("budget", 3), field_name="budget")
                except InvalidQuantityError as exc:
                    self._send(400, {"ok": False, "code": exc.code, "detail": str(exc)})
                    return
                auth_dom = body.get("authority_domain")
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("DELETE FROM holds")
                        c.execute("UPDATE meta SET v=? WHERE k='budget'", (budget,))
                        c.execute("UPDATE meta SET v=1 WHERE k='accounting_epoch'")
                        if auth_dom:
                            c.execute("UPDATE str_meta SET v=? WHERE k='authority_domain'", (auth_dom,))
                        cur_dom = c.execute("SELECT v FROM str_meta WHERE k='authority_domain'").fetchone()[0]
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "budget": budget, "authority_domain": cur_dom})
                return

            if self.path == "/advance_accounting_epoch":
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                with db_lock:
                    c = _tx()
                    try:
                        new_ep = int(c.execute("SELECT v FROM meta WHERE k='accounting_epoch'").fetchone()[0]) + 1
                        c.execute("UPDATE meta SET v=? WHERE k='accounting_epoch'", (new_ep,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "accounting_epoch": new_ep})
                return

            if self.path == "/reserve":
                op_id = body["op_id"]
                budget_id = body.get("budget_id", "disruption")
                action_desc = body.get("action_descriptor_id", "act-restart")
                idem_scope = body.get("idempotency_scope", "e6-rpc")
                # Revision 7.1 Sec. 4: Validate strictly positive integral quantity BEFORE digest,
                # capacity arithmetic, DB insert, or witness issuance.
                try:
                    qty = validate_positive_int_quantity(body.get("quantity"), field_name="quantity")
                    computed_digest = canonical_operation_digest(
                        op_id=op_id,
                        principal=body["principal"],
                        action_descriptor_id=action_desc,
                        resource_id=body["resource"],
                        incarnation=body["incarnation"],
                        quantity=qty,
                        idempotency_scope=idem_scope,
                    )
                except InvalidQuantityError as exc:
                    self._send(400, {"reserved": False, "code": exc.code, "detail": str(exc)})
                    return
                if body["digest"] != computed_digest:
                    self._send(400, {"reserved": False, "code": "CANONICAL_DIGEST_MISMATCH"})
                    return

                idempotent_retry = False
                hold_state = "RESERVED"
                with db_lock:
                    c = _tx()
                    try:
                        acct_ep = int(c.execute("SELECT v FROM meta WHERE k='accounting_epoch'").fetchone()[0])
                        cur_dom = c.execute("SELECT v FROM str_meta WHERE k='authority_domain'").fetchone()[0]
                        req_dom = body.get("authority_domain") or cur_dom
                        req_acct_ep = body.get("accounting_epoch")
                        existing = c.execute("SELECT * FROM holds WHERE op_id=?", (op_id,)).fetchone()
                        if existing is not None:
                            # Revision 7.1 Sec. 5: Check complete binding fields & reservation state!
                            mismatches: list[str] = []
                            if existing["digest"] != computed_digest:
                                mismatches.append("digest")
                            if existing["principal"] != body["principal"]:
                                mismatches.append("principal")
                            if existing["action_descriptor_id"] != action_desc:
                                mismatches.append("action_descriptor_id")
                            if existing["idempotency_scope"] != idem_scope:
                                mismatches.append("idempotency_scope")
                            if existing["resource_id"] != body["resource"]:
                                mismatches.append("resource_id")
                            if existing["incarnation"] != body["incarnation"]:
                                mismatches.append("incarnation")
                            if int(existing["quantity"]) != qty:
                                mismatches.append("quantity")
                            if existing["budget_id"] != budget_id:
                                mismatches.append("budget_id")
                            if existing["authority_domain"] != req_dom:
                                mismatches.append("authority_domain")
                            if mismatches:
                                c.execute("COMMIT")
                                self._send(409, {
                                    "reserved": False,
                                    "code": "CONFLICTING_OP_ID_REUSE",
                                    "mismatches": mismatches,
                                })
                                return

                            ex_state = existing["state"]
                            # Terminal holds NEVER issue favorable active-reservation witnesses.
                            if ex_state in ("RELEASED", "RECONCILED"):
                                c.execute("COMMIT")
                                self._send(409, {
                                    "reserved": False,
                                    "terminal": True,
                                    "state": ex_state,
                                    "resv_id": existing["resv_id"],
                                    "code": f"TERMINAL_RESERVATION_NOT_REUSABLE:{ex_state}",
                                })
                                return

                            # Committed holds return historical accounting status ONLY (no execution authority).
                            if ex_state == "COMMITTED":
                                c.execute("COMMIT")
                                self._send(200, {
                                    "reserved": False,
                                    "committed": True,
                                    "historical_lookup": True,
                                    "state": "COMMITTED",
                                    "resv_id": existing["resv_id"],
                                    "receipt_id": existing["receipt_id"],
                                    "code": "OPERATION_ALREADY_COMMITTED",
                                })
                                return

                            # Active hold retry (RESERVED / EFFECT_PENDING / OUTCOME_UNKNOWN):
                            # Never silently relabel with an incompatible accounting epoch, domain, or msid.
                            if existing["authority_domain"] != cur_dom:
                                c.execute("COMMIT")
                                self._send(409, {"reserved": False, "code": "AUTHORITY_DOMAIN_MISMATCH"})
                                return
                            if int(existing["accounting_epoch"]) != acct_ep or (
                                req_acct_ep is not None and int(req_acct_ep) != int(existing["accounting_epoch"])
                            ):
                                c.execute("COMMIT")
                                self._send(409, {
                                    "reserved": False,
                                    "code": "INCOMPATIBLE_ACCOUNTING_EPOCH",
                                    "existing_accounting_epoch": int(existing["accounting_epoch"]),
                                    "current_accounting_epoch": acct_ep,
                                })
                                return
                            if existing["msid"] != body["msid"]:
                                c.execute("COMMIT")
                                self._send(409, {
                                    "reserved": False,
                                    "code": "INCOMPATIBLE_MANDATORY_SEMANTIC_ID",
                                })
                                return

                            c.execute("COMMIT")
                            idempotent_retry = True
                            hold_state = ex_state
                            resv_id = existing["resv_id"]
                            fence_seq = int(existing["fence_seq"])
                            w_auth_epoch = int(existing["auth_epoch"])
                            w_msid = existing["msid"]
                            w_acct_ep = int(existing["accounting_epoch"])
                            w_dom = existing["authority_domain"]
                            w_budget_id = existing["budget_id"]
                        else:
                            if req_dom != cur_dom:
                                c.execute("ROLLBACK")
                                self._send(409, {"reserved": False, "code": "AUTHORITY_DOMAIN_MISMATCH"})
                                return
                            if req_acct_ep is not None and int(req_acct_ep) != acct_ep:
                                c.execute("ROLLBACK")
                                self._send(409, {"reserved": False, "code": "INCOMPATIBLE_ACCOUNTING_EPOCH"})
                                return
                            budget = int(c.execute("SELECT v FROM meta WHERE k='budget'").fetchone()[0])
                            active = int(c.execute(
                                "SELECT COALESCE(SUM(quantity), 0) FROM holds "
                                "WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                            ).fetchone()[0])
                            if active > MAX_SUPPORTED_QUANTITY - qty:
                                c.execute("ROLLBACK")
                                self._send(400, {
                                    "reserved": False,
                                    "code": "QUANTITY_ARITHMETIC_OVERFLOW",
                                    "active": active,
                                    "budget": budget,
                                })
                                return
                            if active + qty > budget:
                                c.execute("ROLLBACK")
                                self._send(200, {"reserved": False, "code": "CAPACITY_EXCEEDED", "active": active, "budget": budget})
                                return
                            fence_seq = int(c.execute("SELECT v FROM meta WHERE k='fence_seq'").fetchone()[0]) + 1
                            c.execute("UPDATE meta SET v=? WHERE k='fence_seq'", (fence_seq,))
                            resv_id = f"resv-{fence_seq}-{op_id}"
                            w_auth_epoch = int(body["auth_epoch"])
                            w_msid = body["msid"]
                            w_acct_ep = acct_ep
                            w_dom = cur_dom
                            w_budget_id = budget_id
                            c.execute(
                                """INSERT INTO holds(op_id, resv_id, digest, principal, auth_epoch,
                                   authority_domain, action_descriptor_id, idempotency_scope,
                                   resource_id, incarnation, budget_id, accounting_epoch, quantity,
                                   policy_epoch, msid, fence_seq, state)
                                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'RESERVED')""",
                                (
                                    op_id, resv_id, computed_digest, body["principal"], w_auth_epoch,
                                    w_dom, action_desc, idem_scope,
                                    body["resource"], body["incarnation"], w_budget_id, w_acct_ep, qty,
                                    int(body["policy_epoch"]), w_msid, fence_seq,
                                ),
                            )
                            c.execute("COMMIT")
                    except Exception:
                        c.execute("ROLLBACK")
                        raise
                    finally:
                        c.close()

                claim = UntrustedWitnessClaim(
                    clause_id="H2-coord",
                    rule_id="H2-disruption-limit",
                    mandatory_semantic_id=w_msid,
                    action_descriptor_id=action_desc,
                    action_descriptor_version="1.0",
                    operation_content_digest=computed_digest,
                    unique_operation_id=op_id,
                    idempotency_scope=idem_scope,
                    resource_id=body["resource"],
                    resource_incarnation=body["incarnation"],
                    principal=body["principal"],
                    delegated_authority_id="M1-del",
                    authority_domain=w_dom,
                    provider_id="coord-daemon",
                    provider_version=PINNED_VERSION,
                    authority_epoch=w_auth_epoch,
                    evidence_id=f"ev-resv-{resv_id}",
                    trusted_issuer="coord-svc",
                    preservation_class="coordinated_reservation",
                    consistency_boundary="e6-rpc-epoch-fence",
                    t_eval=T0,
                    claimed_verdict="FAVORABLE",
                    last_valid_index=0,
                    commit_index=1,
                    active_reservation_bound_op_id=op_id,
                    reservation_id=resv_id,
                    budget_id=w_budget_id,
                    accounting_epoch=w_acct_ep,
                    reserved_quantity=qty,
                    evidence_reusability="REUSABLE",
                )
                sig = signer.sign_claim(claim)
                self._send(200, {
                    "reserved": True,
                    "idempotent_retry": idempotent_retry,
                    "state": hold_state,
                    "resv_id": resv_id,
                    "fence_seq": fence_seq,
                    "accounting_epoch": w_acct_ep,
                    "authority_domain": w_dom,
                    "witness": _claim_to_dict(claim),
                    "sig": sig,
                })
                return

            if self.path == "/begin_effect":
                op_id = body["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("UPDATE holds SET state='EFFECT_PENDING' WHERE op_id=? AND state='RESERVED'", (op_id,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True})
                return

            if self.path == "/mark_unknown":
                op_id = body["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("UPDATE holds SET state='OUTCOME_UNKNOWN' WHERE op_id=? AND state='EFFECT_PENDING'", (op_id,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "state": "OUTCOME_UNKNOWN"})
                return

            if self.path == "/commit":
                rcpt = body["receipt"]
                sig = body["sig"]
                if not verify_payload(secrets["target-svc"], rcpt, sig):
                    self._send(400, {"ok": False, "code": "INVALID_RECEIPT_SIG"})
                    return
                op_id = rcpt["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        row = c.execute("SELECT * FROM holds WHERE op_id=?", (op_id,)).fetchone()
                        if row is None:
                            c.execute("ROLLBACK")
                            self._send(400, {"ok": False, "code": "UNKNOWN_HOLD"})
                            return
                        if row["state"] == "COMMITTED" and row["receipt_id"] == rcpt["receipt_id"]:
                            c.execute("COMMIT")
                            self._send(200, {"ok": True, "status": "IDEMPOTENT_REPLAY"})
                            return
                        if row["state"] not in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN"):
                            c.execute("ROLLBACK")
                            self._send(400, {"ok": False, "code": f"INVALID_STATE:{row['state']}"})
                            return
                        try:
                            rcpt_qty = validate_positive_int_quantity(rcpt.get("quantity"), field_name="receipt.quantity")
                        except InvalidQuantityError as exc:
                            c.execute("ROLLBACK")
                            self._send(400, {"ok": False, "code": exc.code})
                            return
                        if rcpt_qty > int(row["quantity"]):
                            c.execute("ROLLBACK")
                            self._send(400, {"ok": False, "code": "QUANTITY_EXCEEDS_RESERVED"})
                            return
                        c.execute(
                            "UPDATE holds SET state='COMMITTED', receipt_id=? WHERE op_id=?",
                            (rcpt["receipt_id"], op_id),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "status": "COMMITTED"})
                return

            if self.path == "/release_fenced":
                op_id = body["op_id"]
                drop_fence_ack = bool(body.get("drop_fence_ack", False))
                abort_before_record = bool(body.get("abort_before_record", False))
                with db_lock:
                    c = _tx()
                    try:
                        row = c.execute("SELECT * FROM holds WHERE op_id=?", (op_id,)).fetchone()
                        c.execute("COMMIT")
                    finally:
                        c.close()
                if row is None:
                    self._send(404, {"ok": False, "code": "UNKNOWN_HOLD"})
                    return
                if row["state"] == "RELEASED":
                    self._send(200, {"ok": True, "state": "RELEASED", "fenced": True, "idempotent": True})
                    return

                # Terminal non-commit fence RPC bound to exact (op_id, resource_id, incarnation)
                fence_payload = {
                    "op_id": op_id,
                    "resource_id": row["resource_id"],
                    "incarnation": row["incarnation"],
                    "reason": "terminal_non_commit_release",
                }
                fence_sig = sign_payload(secrets["coord-svc"], fence_payload)
                try:
                    code, f_resp = _rpc_post(
                        f"{target_url}/fence_non_commit",
                        {"payload": fence_payload, "sig": fence_sig, "drop_response": drop_fence_ack},
                        timeout=3.0,
                    )
                except (URLError, OSError, Exception) as exc:
                    self._send(502, {"ok": False, "code": "FENCE_ACK_LOST", "detail": str(exc)})
                    return
                if code != 200 or not f_resp.get("fenced"):
                    self._send(409, {"ok": False, "code": "FENCE_REJECTED_ALREADY_COMMITTED", "detail": f_resp})
                    return
                if abort_before_record:
                    # Simulate crash after durable target fence install & before coordinator records RELEASED
                    self._send(500, {"ok": False, "code": "SIMULATED_COORD_CRASH_BEFORE_RECORD", "target_fenced": True})
                    return
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("UPDATE holds SET state='RELEASED' WHERE op_id=? AND state IN ('RESERVED','OUTCOME_UNKNOWN')", (op_id,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "state": "RELEASED", "fenced": True})
                return

            if self.path == "/recover":
                # Revision 7.1 Sec. 3.3: Require an authenticated operation-bound target recovery receipt
                # establishing that modeled recovery was durably persisted before releasing liability.
                rec_rcpt = body.get("recovery_receipt")
                rec_sig = body.get("sig")
                if not isinstance(rec_rcpt, dict) or not isinstance(rec_sig, str):
                    self._send(400, {"ok": False, "code": "RECOVERY_RECEIPT_REQUIRED"})
                    return
                if rec_rcpt.get("kind") != "target_recovery_receipt" or rec_rcpt.get("trusted_issuer") != "target-svc":
                    self._send(403, {"ok": False, "code": "UNTRUSTED_RECOVERY_ISSUER"})
                    return
                if not verify_payload(secrets["target-svc"], rec_rcpt, rec_sig):
                    self._send(403, {"ok": False, "code": "INVALID_RECOVERY_RECEIPT_SIG"})
                    return
                try:
                    rec_qty = validate_positive_int_quantity(
                        rec_rcpt.get("recoverable_quantity"), field_name="recoverable_quantity"
                    )
                except InvalidQuantityError as exc:
                    self._send(400, {"ok": False, "code": exc.code})
                    return
                op_id = rec_rcpt.get("op_id")
                rec_event_id = rec_rcpt.get("recovery_event_id")
                if not isinstance(op_id, str) or not isinstance(rec_event_id, str) or not rec_event_id:
                    self._send(400, {"ok": False, "code": "MALFORMED_RECOVERY_RECEIPT"})
                    return

                with db_lock:
                    c = _tx()
                    try:
                        cur_dom = c.execute("SELECT v FROM str_meta WHERE k='authority_domain'").fetchone()[0]
                        if rec_rcpt.get("authority_domain") != cur_dom:
                            c.execute("ROLLBACK")
                            self._send(409, {"ok": False, "code": "RECOVERY_DOMAIN_MISMATCH"})
                            return
                        row = c.execute("SELECT * FROM holds WHERE op_id=?", (op_id,)).fetchone()
                        if row is None:
                            c.execute("ROLLBACK")
                            self._send(404, {"ok": False, "code": "UNKNOWN_HOLD"})
                            return
                        if row["state"] not in ("COMMITTED", "RECONCILED"):
                            c.execute("ROLLBACK")
                            self._send(409, {"ok": False, "code": f"INVALID_STATE_FOR_RECOVERY:{row['state']}"})
                            return
                        mismatches: list[str] = []
                        if rec_rcpt.get("authority_domain") != row["authority_domain"]:
                            mismatches.append("authority_domain")
                        if rec_rcpt.get("resv_id") != row["resv_id"]:
                            mismatches.append("resv_id")
                        if rec_rcpt.get("commit_receipt_id") != row["receipt_id"]:
                            mismatches.append("commit_receipt_id")
                        if rec_rcpt.get("resource_id") != row["resource_id"]:
                            mismatches.append("resource_id")
                        if rec_rcpt.get("incarnation") != row["incarnation"]:
                            mismatches.append("incarnation")
                        if rec_qty != int(row["quantity"]):
                            mismatches.append("recoverable_quantity")
                        if mismatches:
                            c.execute("ROLLBACK")
                            self._send(409, {
                                "ok": False,
                                "code": "RECOVERY_BINDING_MISMATCH",
                                "mismatches": mismatches,
                            })
                            return
                        if row["state"] == "RECONCILED":
                            if row["recovery_event_id"] == rec_event_id:
                                c.execute("COMMIT")
                                self._send(200, {
                                    "ok": True,
                                    "state": "RECONCILED",
                                    "idempotent_duplicate": True,
                                    "liability_released": 0,
                                    "recovery_event_id": rec_event_id,
                                })
                                return
                            c.execute("ROLLBACK")
                            self._send(409, {"ok": False, "code": "CONFLICTING_RECOVERY_EVENT"})
                            return
                        c.execute(
                            "UPDATE holds SET state='RECONCILED', recovery_event_id=? WHERE op_id=? AND state='COMMITTED'",
                            (rec_event_id, op_id),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "ok": True,
                    "state": "RECONCILED",
                    "idempotent_duplicate": False,
                    "liability_released": rec_qty,
                    "recovery_event_id": rec_event_id,
                })
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process 3: Target Execution Proxy (Durable Epochs, Single-Use, Outbox, Proc 1b)
# ---------------------------------------------------------------------------

def run_target_server(port: int, cfg: dict[str, Any]) -> None:
    workdir = Path(cfg["workdir"])
    db_path = workdir / "target.sqlite"
    single_use_store = SQLiteSingleUseEvidenceStore(workdir / "target_single_use.sqlite")
    secrets = cfg["secrets"]
    test_driver_token = cfg["test_driver_token"]
    monitor_url = cfg["urls"]["monitor"]
    issuer_keys = {k: bytes.fromhex(v) for k, v in secrets.items()}
    verifier = TrustedWitnessVerifier(issuer_keys)
    db_lock = threading.Lock()

    qualified_providers = {
        ("cedar-control", "4.12.2"): frozenset({"M1-auth"}),
        ("coord-daemon", PINNED_VERSION): frozenset({"H2-coord"}),
    }
    trusted_issuers = frozenset({"control-svc", "coord-svc"})
    required_clause_rules = {"M1-auth": "M1-restart", "H2-coord": "H2-disruption-limit"}

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS epoch_meta (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                policy_epoch INTEGER NOT NULL,
                msid TEXT NOT NULL,
                authority_domain TEXT NOT NULL DEFAULT 'e6-prod-dom-1'
            );
            CREATE TABLE IF NOT EXISTS principal_epochs (
                principal TEXT PRIMARY KEY,
                auth_epoch INTEGER NOT NULL,
                revoked_json TEXT NOT NULL,
                last_revocation_id TEXT,
                last_authority_domain TEXT,
                last_revoked_epoch INTEGER,
                last_fence_payload_digest TEXT
            );
            CREATE TABLE IF NOT EXISTS committed_ops (
                op_id TEXT PRIMARY KEY,
                receipt_id TEXT NOT NULL,
                resv_id TEXT NOT NULL,
                authority_domain TEXT NOT NULL,
                principal TEXT NOT NULL,
                action_descriptor_id TEXT NOT NULL,
                idempotency_scope TEXT NOT NULL,
                content_digest TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                recovered INTEGER NOT NULL DEFAULT 0,
                commit_ts_ns INTEGER NOT NULL,
                receipt_json TEXT NOT NULL,
                receipt_sig TEXT NOT NULL,
                recovery_event_id TEXT,
                recovery_receipt_json TEXT,
                recovery_receipt_sig TEXT
            );
            CREATE TABLE IF NOT EXISTS fenced_ops (
                op_id TEXT PRIMARY KEY,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
                reason TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS receipt_outbox (
                op_id TEXT PRIMARY KEY,
                receipt_json TEXT NOT NULL,
                receipt_sig TEXT NOT NULL,
                delivered INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO epoch_meta VALUES (1, 1, ?, 'e6-prod-dom-1')", (cfg["initial_msid"],)
        )
        for p in PRINCIPALS:
            db.execute(
                "INSERT OR IGNORE INTO principal_epochs VALUES (?, 1, '[]', NULL, 'e6-prod-dom-1', NULL, NULL)",
                (p,),
            )
        db.commit()

    def _tx() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA synchronous=FULL")
        c.execute("BEGIN IMMEDIATE")
        return c

    def _flush_outbox_once(t_assess_override: str | None = None) -> dict[str, int]:
        with db_lock:
            c = _tx()
            try:
                pending = [
                    dict(r)
                    for r in c.execute("SELECT * FROM receipt_outbox WHERE delivered=0 ORDER BY op_id")
                ]
                c.execute("COMMIT")
            finally:
                c.close()
        delivered_now = 0
        failed_now = 0
        for item in pending:
            body: dict[str, Any] = {
                "receipt": json.loads(item["receipt_json"]),
                "sig": item["receipt_sig"],
            }
            if t_assess_override is not None:
                body["t_assess_override"] = t_assess_override
            ok = False
            try:
                code, resp = _rpc_post(f"{monitor_url}/ingest_receipt", body, timeout=3.0)
                ok = (code == 200 and bool(resp.get("ok")))
            except (URLError, OSError, Exception):
                ok = False
            with db_lock:
                c = _tx()
                try:
                    c.execute(
                        "UPDATE receipt_outbox SET delivered=?, attempts=attempts+1 WHERE op_id=?",
                        (1 if ok else 0, item["op_id"]),
                    )
                    c.execute("COMMIT")
                finally:
                    c.close()
            if ok:
                delivered_now += 1
            else:
                failed_now += 1
        return {"pending": len(pending), "delivered": delivered_now, "failed": failed_now}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _is_test_driver(self) -> bool:
            return hmac.compare_digest(self.headers.get("X-E6-Test-Driver-Token", ""), test_driver_token)

        def _send(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"role": "target", "pid": os.getpid()})
                return
            if self.path == "/state":
                with db_lock:
                    c = _tx()
                    try:
                        active_phys = c.execute(
                            "SELECT COALESCE(SUM(quantity), 0) FROM committed_ops WHERE recovered=0"
                        ).fetchone()[0]
                        total_commits = c.execute("SELECT COUNT(*) FROM committed_ops").fetchone()[0]
                        fenced_count = c.execute("SELECT COUNT(*) FROM fenced_ops").fetchone()[0]
                        undeliv = c.execute("SELECT COUNT(*) FROM receipt_outbox WHERE delivered=0").fetchone()[0]
                        em = dict(c.execute("SELECT * FROM epoch_meta WHERE singleton=1").fetchone())
                        peps = {
                            r["principal"]: int(r["auth_epoch"])
                            for r in c.execute("SELECT principal, auth_epoch FROM principal_epochs")
                        }
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "physical_occupancy": active_phys,
                    "total_commits": total_commits,
                    "fenced_count": fenced_count,
                    "outbox_undelivered": undeliv,
                    "policy_epoch": em["policy_epoch"],
                    "msid": em["msid"],
                    "authority_domain": em["authority_domain"],
                    "auth_epochs": peps,
                })
                return
            if self.path.startswith("/receipt/"):
                op_id = self.path.split("/receipt/", 1)[1]
                with db_lock:
                    c = _tx()
                    try:
                        row = c.execute(
                            "SELECT receipt_json, receipt_sig FROM committed_ops WHERE op_id=?", (op_id,)
                        ).fetchone()
                        c.execute("COMMIT")
                    finally:
                        c.close()
                if row is None:
                    self._send(404, {"found": False})
                else:
                    self._send(200, {
                        "found": True,
                        "receipt": json.loads(row["receipt_json"]),
                        "sig": row["receipt_sig"],
                    })
                return
            if self.path.startswith("/recovery_receipt/"):
                op_id = self.path.split("/recovery_receipt/", 1)[1]
                with db_lock:
                    c = _tx()
                    try:
                        row = c.execute(
                            "SELECT recovered, recovery_receipt_json, recovery_receipt_sig FROM committed_ops WHERE op_id=?",
                            (op_id,),
                        ).fetchone()
                        c.execute("COMMIT")
                    finally:
                        c.close()
                if row is None or not row["recovered"] or not row["recovery_receipt_json"]:
                    self._send(404, {"found": False})
                else:
                    self._send(200, {
                        "found": True,
                        "recovery_receipt": json.loads(row["recovery_receipt_json"]),
                        "sig": row["recovery_receipt_sig"],
                    })
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/sync_epoch":
                payload = body["payload"]
                drop_response = bool(body.get("drop_response", False)) and self._is_test_driver()
                if not verify_payload(secrets["control-svc"], payload, body["sig"]):
                    self._send(403, {"ok": False, "barrier_acked": False, "code": "BAD_SYNC_SIG"})
                    return
                ts_fence = time.time_ns()
                idempotent_dup = False
                resp_code = 200
                resp_obj: dict[str, Any] = {"ok": True, "barrier_acked": True, "idempotent_duplicate": False, "fence_ts_ns": ts_fence}
                with db_lock:
                    c = _tx()
                    try:
                        kind = payload["kind"]
                        em = c.execute("SELECT * FROM epoch_meta WHERE singleton=1").fetchone()
                        cur_domain = em["authority_domain"]
                        if kind == "auth_epoch_update":
                            p = payload["principal"]
                            new_ep = int(payload["new_auth_epoch"])
                            rev_ep = int(payload["revoked_epoch"])
                            req_domain = payload.get("authority_domain")
                            rev_id = payload.get("revocation_id")
                            payload_digest = ks_digest(payload)
                            if req_domain != cur_domain:
                                c.execute("COMMIT")
                                self._send(409, {
                                    "ok": False,
                                    "barrier_acked": False,
                                    "code": "AUTHORITY_DOMAIN_MISMATCH",
                                    "current_domain": cur_domain,
                                })
                                return
                            cur = c.execute("SELECT * FROM principal_epochs WHERE principal=?", (p,)).fetchone()
                            cur_ep = int(cur["auth_epoch"])
                            # Revision 7 Sec. 9: Distinguish older epoch, exact duplicate fence, conflicting equal epoch, newer epoch!
                            if new_ep < cur_ep:
                                c.execute("COMMIT")
                                self._send(200, {
                                    "ok": True,
                                    "barrier_acked": False,
                                    "code": "STALE_EPOCH_SYNC_IGNORED",
                                    "current_epoch": cur_ep,
                                })
                                return
                            if new_ep == cur_ep:
                                exact_match = (
                                    rev_id is not None
                                    and cur["last_revocation_id"] == rev_id
                                    and cur["last_authority_domain"] == req_domain
                                    and cur["last_revoked_epoch"] == rev_ep
                                    and cur["last_fence_payload_digest"] == payload_digest
                                )
                                c.execute("COMMIT")
                                if exact_match:
                                    self._send(200, {
                                        "ok": True,
                                        "barrier_acked": True,
                                        "idempotent_duplicate": True,
                                        "code": "DUPLICATE_FENCE_ACKNOWLEDGED",
                                        "current_epoch": cur_ep,
                                        "revocation_id": rev_id,
                                        "fence_ts_ns": ts_fence,
                                    })
                                    return
                                self._send(409, {
                                    "ok": False,
                                    "barrier_acked": False,
                                    "code": "CONFLICTING_EQUAL_EPOCH_UPDATE",
                                    "current_epoch": cur_ep,
                                })
                                return
                            rev_list = sorted(set(json.loads(cur["revoked_json"]) + [rev_ep]))
                            c.execute(
                                """UPDATE principal_epochs
                                   SET auth_epoch=?, revoked_json=?, last_revocation_id=?,
                                       last_authority_domain=?, last_revoked_epoch=?, last_fence_payload_digest=?
                                   WHERE principal=?""",
                                (new_ep, json.dumps(rev_list), rev_id, req_domain, rev_ep, payload_digest, p),
                            )
                        elif kind == "policy_rollover":
                            req_domain = payload.get("authority_domain")
                            if req_domain != cur_domain:
                                c.execute("COMMIT")
                                self._send(409, {"ok": False, "barrier_acked": False, "code": "AUTHORITY_DOMAIN_MISMATCH"})
                                return
                            new_pe = int(payload["policy_epoch"])
                            if new_pe < int(em["policy_epoch"]):
                                c.execute("COMMIT")
                                self._send(200, {
                                    "ok": True,
                                    "barrier_acked": False,
                                    "code": "STALE_POLICY_EPOCH_IGNORED",
                                })
                                return
                            c.execute(
                                "UPDATE epoch_meta SET policy_epoch=?, msid=? WHERE singleton=1",
                                (new_pe, payload["msid"]),
                            )
                        elif kind == "reset":
                            if not self._is_test_driver():
                                c.execute("ROLLBACK")
                                self._send(403, {"ok": False, "barrier_acked": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                                return
                            new_domain = payload["authority_domain"]
                            c.execute(
                                "UPDATE epoch_meta SET policy_epoch=?, msid=?, authority_domain=? WHERE singleton=1",
                                (int(payload["policy_epoch"]), payload["msid"], new_domain),
                            )
                            for p in PRINCIPALS:
                                c.execute(
                                    """UPDATE principal_epochs
                                       SET auth_epoch=1, revoked_json='[]', last_revocation_id=NULL,
                                           last_authority_domain=?, last_revoked_epoch=NULL, last_fence_payload_digest=NULL
                                       WHERE principal=?""",
                                    (new_domain, p),
                                )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                if drop_response:
                    self.connection.close()
                    return
                self._send(resp_code, resp_obj)
                return

            if self.path == "/reset_db":
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("DELETE FROM committed_ops")
                        c.execute("DELETE FROM fenced_ops")
                        c.execute("DELETE FROM receipt_outbox")
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True})
                return

            if self.path == "/flush_outbox":
                res = _flush_outbox_once(t_assess_override=body.get("t_assess_override"))
                self._send(200, {"ok": True, **res})
                return

            if self.path == "/mark_recovered":
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                op_id = body.get("op_id")
                if not isinstance(op_id, str) or not op_id:
                    self._send(400, {"ok": False, "code": "MISSING_OP_ID"})
                    return
                with db_lock:
                    c = _tx()
                    try:
                        row = c.execute("SELECT * FROM committed_ops WHERE op_id=?", (op_id,)).fetchone()
                        if row is None:
                            c.execute("ROLLBACK")
                            self._send(404, {"ok": False, "code": "UNKNOWN_COMMITTED_OP"})
                            return
                        if row["recovered"] and row["recovery_receipt_json"]:
                            rec_rcpt = json.loads(row["recovery_receipt_json"])
                            rec_sig = row["recovery_receipt_sig"]
                            c.execute("COMMIT")
                            self._send(200, {
                                "ok": True,
                                "idempotent_duplicate": True,
                                "recovery_receipt": rec_rcpt,
                                "sig": rec_sig,
                            })
                            return
                        rec_qty = validate_positive_int_quantity(int(row["quantity"]), field_name="recoverable_quantity")
                        rec_event_id = f"rec-{op_id}-{row['receipt_id']}"
                        rec_rcpt = {
                            "kind": "target_recovery_receipt",
                            "authority_domain": row["authority_domain"],
                            "op_id": op_id,
                            "resv_id": row["resv_id"],
                            "commit_receipt_id": row["receipt_id"],
                            "resource_id": row["resource_id"],
                            "incarnation": row["incarnation"],
                            "recoverable_quantity": rec_qty,
                            "recovery_event_id": rec_event_id,
                            "trusted_issuer": "target-svc",
                        }
                        rec_sig = sign_payload(secrets["target-svc"], rec_rcpt)
                        rec_json = json.dumps(rec_rcpt)
                        c.execute(
                            """UPDATE committed_ops
                               SET recovered=1, recovery_event_id=?, recovery_receipt_json=?, recovery_receipt_sig=?
                               WHERE op_id=?""",
                            (rec_event_id, rec_json, rec_sig, op_id),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "ok": True,
                    "idempotent_duplicate": False,
                    "recovery_receipt": rec_rcpt,
                    "sig": rec_sig,
                })
                return

            if self.path == "/fence_non_commit":
                payload = body["payload"]
                drop_resp = bool(body.get("drop_response", False))
                if not verify_payload(secrets["coord-svc"], payload, body["sig"]):
                    self._send(403, {"fenced": False, "code": "BAD_FENCE_SIG"})
                    return
                op_id = payload["op_id"]
                res_id = payload["resource_id"]
                inc = payload["incarnation"]
                with db_lock:
                    c = _tx()
                    try:
                        already = c.execute("SELECT 1 FROM committed_ops WHERE op_id=?", (op_id,)).fetchone()
                        if already is not None:
                            c.execute("ROLLBACK")
                            self._send(409, {"fenced": False, "code": "ALREADY_COMMITTED"})
                            return
                        c.execute(
                            "INSERT OR IGNORE INTO fenced_ops(op_id, resource_id, incarnation, reason) VALUES (?, ?, ?, ?)",
                            (op_id, res_id, inc, payload.get("reason", "fenced")),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                if drop_resp:
                    self.connection.close()
                    return
                self._send(200, {"fenced": True, "op_id": op_id, "resource_id": res_id, "incarnation": inc})
                return

            if self.path == "/commit":
                op_id = body["op_id"]
                principal = body["principal"]
                action_desc = body.get("action_descriptor_id", "act-restart")
                idem_scope = body.get("idempotency_scope", "e6-rpc")
                resource = body["resource"]
                incarnation = body["incarnation"]
                digest_val = body["digest"]
                budget_id = body.get("budget_id", "disruption")
                acct_ep = int(body.get("accounting_epoch", 1))
                drop_response = bool(body.get("drop_response", False))
                fenced_epoch_override = body.get("fenced_epoch_override")
                abort_after_su_consume = bool(body.get("abort_after_single_use_consume", False)) and self._is_test_driver()
                auth_env = body["auth_witness"]
                coord_env = body["coord_witness"]

                # Revision 7.1 Sec. 4 & Rev 7 Sec. 11: Validate strict positive integral quantity BEFORE
                # digest recomputation, witness verification, or database access!
                try:
                    qty = validate_positive_int_quantity(body.get("quantity"), field_name="quantity")
                    computed_digest = canonical_operation_digest(
                        op_id=op_id,
                        principal=principal,
                        action_descriptor_id=action_desc,
                        resource_id=resource,
                        incarnation=incarnation,
                        quantity=qty,
                        idempotency_scope=idem_scope,
                    )
                except InvalidQuantityError as exc:
                    self._send(400, {
                        "admitted": False,
                        "new_effect_admitted": False,
                        "outcome": "REJECTED_INVALID_QUANTITY",
                        "reasons": [exc.code],
                    })
                    return
                if digest_val != computed_digest:
                    self._send(400, {
                        "admitted": False,
                        "new_effect_admitted": False,
                        "outcome": "REJECTED_DIGEST_MISMATCH",
                        "reasons": ["CANONICAL_DIGEST_MISMATCH"],
                    })
                    return

                # Layer 2: Cryptographic trusted verification of external witness claims
                try:
                    vw_auth = verifier.verify(
                        _dict_to_claim(auth_env["witness"]),
                        auth_env["sig"],
                        trusted_issuers=trusted_issuers,
                        fenced_epoch_at_commit=(
                            int(fenced_epoch_override) if fenced_epoch_override is not None else None
                        ),
                    )
                    vw_coord = verifier.verify(
                        _dict_to_claim(coord_env["witness"]),
                        coord_env["sig"],
                        trusted_issuers=trusted_issuers,
                    )
                except WitnessVerificationError as exc:
                    self._send(200, {
                        "admitted": False, "new_effect_admitted": False,
                        "outcome": "REJECTED_WITNESS_VERIFICATION", "reasons": [exc.code],
                    })
                    return

                with db_lock:
                    c = _tx()
                    try:
                        # 1. Durable terminal non-commit fence check (bound to op+resource+incarnation)
                        f_row = c.execute(
                            "SELECT * FROM fenced_ops WHERE op_id=?", (op_id,)
                        ).fetchone()
                        if f_row is not None:
                            c.execute("ROLLBACK")
                            self._send(200, {
                                "admitted": False, "new_effect_admitted": False,
                                "outcome": "REJECTED_TERMINALLY_FENCED",
                                "reasons": ["OPERATION_TERMINALLY_FENCED"],
                            })
                            return

                        # 2. Revision 7 Sec. 11: Strict full-identity idempotent replay check
                        #    Distinguishes historical outcome retrieval (new_effect_admitted=False)
                        #    from conflicting op_id reuse (409 CONFLICTING_OP_ID_REUSE).
                        existing = c.execute(
                            """SELECT principal, action_descriptor_id, idempotency_scope, content_digest,
                                      resource_id, incarnation, quantity, receipt_json, receipt_sig, commit_ts_ns
                               FROM committed_ops WHERE op_id=?""",
                            (op_id,),
                        ).fetchone()
                        if existing is not None:
                            exact_same_op = (
                                existing["principal"] == principal
                                and existing["action_descriptor_id"] == action_desc
                                and existing["idempotency_scope"] == idem_scope
                                and existing["content_digest"] == computed_digest
                                and existing["resource_id"] == resource
                                and existing["incarnation"] == incarnation
                                and int(existing["quantity"]) == qty
                            )
                            c.execute("COMMIT")
                            if not exact_same_op:
                                self._send(409, {
                                    "admitted": False,
                                    "new_effect_admitted": False,
                                    "idempotent_replay": False,
                                    "outcome": "CONFLICTING_OP_ID_REUSE",
                                    "reasons": ["CONFLICTING_OP_ID_REUSE"],
                                })
                                return
                            self._send(200, {
                                "admitted": True,
                                "new_effect_admitted": False,
                                "idempotent_replay": True,
                                "outcome": "HISTORICAL_RECEIPT_REPLAY",
                                "commit_ts_ns": existing["commit_ts_ns"],
                                "receipt": json.loads(existing["receipt_json"]),
                                "sig": existing["receipt_sig"],
                            })
                            return

                        # 3. Read durable epoch_meta & principal_epochs INSIDE same BEGIN IMMEDIATE tx!
                        em = c.execute("SELECT * FROM epoch_meta WHERE singleton=1").fetchone()
                        pe = c.execute("SELECT * FROM principal_epochs WHERE principal=?", (principal,)).fetchone()
                        cur_msid = em["msid"]
                        cur_policy_ep = int(em["policy_epoch"])
                        cur_domain = em["authority_domain"]
                        cur_auth_ep = int(pe["auth_epoch"])
                        cur_revoked = set(json.loads(pe["revoked_json"]))

                        # Layer 3: Strict fail-closed native Procedure 1b admission (0.8.0a4)
                        res = admit_verified_witnesses(
                            required_clause_rules,
                            [vw_auth, vw_coord],
                            commit_op_id=op_id,
                            commit_action_descriptor_id=action_desc,
                            commit_action_descriptor_version="1.0",
                            commit_content_digest=computed_digest,
                            commit_idempotency_scope=idem_scope,
                            commit_principal=principal,
                            commit_delegated_authority_id="M1-del",
                            commit_authority_domain=cur_domain,
                            commit_resource_id=resource,
                            commit_resource_incarnation=incarnation,
                            commit_mandatory_semantic_id=cur_msid,
                            commit_authority_epoch=cur_auth_ep,
                            commit_boundary="e6-rpc-epoch-fence",
                            t_eff=T0 + timedelta(seconds=1),
                            qualified_providers=qualified_providers,
                            trusted_issuers=trusted_issuers,
                            revoked_epochs=cur_revoked,
                            single_use_store=single_use_store,
                            expected_reservations={
                                "H2-coord": ExpectedReservation(
                                    budget_id=budget_id,
                                    accounting_epoch=acct_ep,
                                    required_quantity=qty,
                                )
                            },
                            authority_source_authoritative=True,
                            min_authority_epoch=cur_auth_ep,
                            require_durable_single_use=True,
                        )
                        if not res.admitted:
                            c.execute("ROLLBACK")
                            self._send(200, {
                                "admitted": False,
                                "new_effect_admitted": False,
                                "outcome": "REJECTED_WITNESS_ADMISSION",
                                "reasons": list(res.reasons),
                                "observed_auth_epoch": cur_auth_ep,
                            })
                            return

                        # Revision 7 Sec. 10: Crash-window test hook AFTER single-use consumption persists
                        # in target_single_use.sqlite and BEFORE committed_ops commits in target.sqlite!
                        if abort_after_su_consume:
                            c.execute("ROLLBACK")
                            self._send(500, {
                                "admitted": False,
                                "new_effect_admitted": False,
                                "outcome": "SIMULATED_CRASH_AFTER_SINGLE_USE_CONSUME",
                                "single_use_consumed": list(res.consumed_single_use_evidence),
                            })
                            return

                        # 4. Atomic target commit + durable receipt + durable receipt_outbox!
                        commit_ts_ns = time.time_ns()
                        resv_id_bound = vw_coord.witness.reservation_id or ""
                        rcpt = {
                            "receipt_id": f"rcpt-{op_id}",
                            "op_id": op_id,
                            "resv_id": resv_id_bound,
                            "principal": principal,
                            "action_descriptor_id": action_desc,
                            "idempotency_scope": idem_scope,
                            "content_digest": computed_digest,
                            "resource": resource,
                            "incarnation": incarnation,
                            "quantity": qty,
                            "policy_epoch": cur_policy_ep,
                            "auth_epoch": cur_auth_ep,
                            "authority_domain": cur_domain,
                            "msid": cur_msid,
                            "t_commit": (T0 + timedelta(seconds=1)).isoformat(),
                        }
                        rcpt_sig = sign_payload(secrets["target-svc"], rcpt)
                        rcpt_json = json.dumps(rcpt)
                        c.execute(
                            """INSERT INTO committed_ops(
                               op_id, receipt_id, resv_id, authority_domain, principal,
                               action_descriptor_id, idempotency_scope,
                               content_digest, resource_id, incarnation, quantity, recovered,
                               commit_ts_ns, receipt_json, receipt_sig)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?,?)""",
                            (
                                op_id, rcpt["receipt_id"], resv_id_bound, cur_domain, principal,
                                action_desc, idem_scope,
                                computed_digest, resource, incarnation, qty, commit_ts_ns, rcpt_json, rcpt_sig,
                            ),
                        )
                        c.execute(
                            """INSERT INTO receipt_outbox(op_id, receipt_json, receipt_sig, delivered, attempts)
                               VALUES (?,?,?,0,0)""",
                            (op_id, rcpt_json, rcpt_sig),
                        )
                        c.execute("COMMIT")
                    except Exception:
                        c.execute("ROLLBACK")
                        raise
                    finally:
                        c.close()

                if drop_response:
                    self.connection.close()
                    return

                self._send(200, {
                    "admitted": True,
                    "new_effect_admitted": True,
                    "idempotent_replay": False,
                    "outcome": "NEW_EFFECT_COMMITTED",
                    "commit_ts_ns": commit_ts_ns,
                    "observed_auth_epoch": cur_auth_ep,
                    "receipt": rcpt,
                    "sig": rcpt_sig,
                })
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process 4: Durable Obligation Monitor & M7 NRL Service
# ---------------------------------------------------------------------------

def run_monitor_server(port: int, cfg: dict[str, Any]) -> None:
    workdir = Path(cfg["workdir"])
    db_path = workdir / "monitor.sqlite"
    secrets = cfg["secrets"]
    test_driver_token = cfg["test_driver_token"]
    lock = threading.Lock()
    ledger = Ledger(workdir / "nrl.sqlite")
    writer = Writer("prod", "monitor-svc", "provider")
    drop_next_ack = {"armed": False}

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS duties (
                trigger_effect_id TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                duty_id TEXT NOT NULL,
                responsible TEXT NOT NULL,
                required_outcome TEXT NOT NULL,
                t_commit TEXT NOT NULL,
                t_deadline TEXT NOT NULL,
                operational_status TEXT NOT NULL,
                fulfillment_status TEXT NOT NULL,
                evidence_delivery_status TEXT NOT NULL,
                record_id TEXT NOT NULL,
                PRIMARY KEY (trigger_effect_id, rule_id)
            );
            """
        )
        db.commit()

    def _tx() -> sqlite3.Connection:
        c = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA synchronous=FULL")
        c.execute("BEGIN IMMEDIATE")
        return c

    # Reconstruct ObligationAutomaton from durable monitor.sqlite on startup!
    obligations = ObligationAutomaton()
    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.row_factory = sqlite3.Row
        for r in db.execute("SELECT * FROM duties"):
            tc = datetime.fromisoformat(r["t_commit"])
            td = datetime.fromisoformat(r["t_deadline"])
            d = obligations.effect_committed(
                trigger_effect_id=r["trigger_effect_id"],
                rule_id=r["rule_id"],
                responsible=r["responsible"],
                required_outcome=r["required_outcome"],
                t_commit=tc,
                deadline_sec=int((td - tc).total_seconds()),
                t_assess=tc,
            )
            d.operational_status = r["operational_status"]
            d.fulfillment_status = r["fulfillment_status"]
            d.evidence_delivery_status = r["evidence_delivery_status"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _is_test_driver(self) -> bool:
            return hmac.compare_digest(self.headers.get("X-E6-Test-Driver-Token", ""), test_driver_token)

        def _send(self, code: int, obj: dict[str, Any]) -> None:
            raw = json.dumps(obj, ensure_ascii=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, {"role": "monitor", "pid": os.getpid()})
                return
            if self.path == "/duties":
                with lock:
                    c = _tx()
                    try:
                        rows = [dict(r) for r in c.execute("SELECT * FROM duties ORDER BY trigger_effect_id")]
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"count": len(rows), "duties": rows})
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/arm_drop_ack_once":
                if not self._is_test_driver():
                    self._send(403, {"ok": False, "code": "TEST_DRIVER_AUTH_REQUIRED"})
                    return
                with lock:
                    drop_next_ack["armed"] = True
                self._send(200, {"ok": True})
                return

            if self.path == "/ingest_receipt":
                rcpt = body["receipt"]
                if not verify_payload(secrets["target-svc"], rcpt, body["sig"]):
                    self._send(403, {"ok": False, "code": "INVALID_RECEIPT_SIG"})
                    return
                t_commit = datetime.fromisoformat(rcpt["t_commit"])
                t_assess = (
                    datetime.fromisoformat(body["t_assess_override"])
                    if body.get("t_assess_override")
                    else t_commit
                )
                should_drop = False
                with lock:
                    c = _tx()
                    try:
                        existing = c.execute(
                            "SELECT * FROM duties WHERE trigger_effect_id=? AND rule_id=?",
                            (rcpt["receipt_id"], "O1"),
                        ).fetchone()
                        if existing is not None:
                            c.execute("COMMIT")
                            self._send(200, {
                                "ok": True,
                                "deduplicated": True,
                                "duty_id": existing["duty_id"],
                                "record_id": existing["record_id"],
                                "operational_status": existing["operational_status"],
                                "t_deadline": existing["t_deadline"],
                            })
                            return

                        # Deadline derived strictly from authoritative t_commit, NEVER t_assess!
                        duty = obligations.effect_committed(
                            trigger_effect_id=rcpt["receipt_id"],
                            rule_id="O1",
                            responsible=rcpt["principal"],
                            required_outcome="verify_health",
                            t_commit=t_commit,
                            deadline_sec=300,
                            t_assess=t_assess,
                        )
                        subj = {
                            "scope": "production",
                            "resource": rcpt["resource"],
                            "principal": rcpt["principal"],
                            "workload": f"spiffe://e6/{rcpt['principal']}",
                            "action": "restart_instance",
                            "operation": ks_digest({"op": rcpt["op_id"]}),
                            "operation_id": rcpt["op_id"],
                            "parameters": ks_digest({"res": rcpt["resource"]}),
                        }
                        rec = make_record(
                            claim="effect_outcome",
                            verdict="COMMITTED",
                            issuer="monitor-svc",
                            tenant="prod",
                            owner=rcpt["principal"],
                            subject=subj,
                            governance={"unit": "production_sre", "revision": "e6", "digest": rcpt["msid"]},
                            at=t_commit.isoformat(),
                            plane="execution",
                            assurance="QUALIFIED_EFFECT_RECEIPT",
                            summary=f"Committed restart {rcpt['op_id']}",
                            disclosure="SHARED",
                            coverage="COMPLETE",
                            valid_until=None,
                            support_sets=(),
                            source={"domain": "e6_target_rpc", "id": rcpt["receipt_id"]},
                        )
                        ledger.append(rec, writer)
                        c.execute(
                            """INSERT INTO duties(trigger_effect_id, rule_id, duty_id, responsible,
                               required_outcome, t_commit, t_deadline, operational_status,
                               fulfillment_status, evidence_delivery_status, record_id)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                            (
                                rcpt["receipt_id"], "O1", duty.duty_id, duty.responsible,
                                duty.required_outcome, t_commit.isoformat(), duty.t_deadline.isoformat(),
                                duty.operational_status, duty.fulfillment_status,
                                duty.evidence_delivery_status, rec["id"],
                            ),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    if drop_next_ack["armed"]:
                        drop_next_ack["armed"] = False
                        should_drop = True

                if should_drop:
                    self.connection.close()
                    return
                self._send(200, {
                    "ok": True,
                    "deduplicated": False,
                    "duty_id": duty.duty_id,
                    "record_id": rec["id"],
                    "operational_status": duty.operational_status,
                    "fulfillment_status": duty.fulfillment_status,
                    "t_deadline": duty.t_deadline.isoformat(),
                })
                return

            if self.path == "/fulfill":
                t_commit = datetime.fromisoformat(body["t_commit"])
                with lock:
                    ok, tag = obligations.fulfillment_received(
                        trigger_effect_id=body["receipt_id"],
                        rule_id="O1",
                        evidence_id=f"ev-ful-{body['receipt_id']}",
                        subject=body["principal"],
                        outcome="verify_health",
                        t_occ=t_commit + timedelta(seconds=30),
                        t_issue=t_commit + timedelta(seconds=31),
                        t_ingest=t_commit + timedelta(seconds=32),
                    )
                    comp = obligations.trace_compliance(trace_completed=True)
                    duty = obligations.duties.get((body["receipt_id"], "O1"))
                    if ok and duty is not None:
                        c = _tx()
                        try:
                            c.execute(
                                "UPDATE duties SET operational_status=?, fulfillment_status=?, evidence_delivery_status=? "
                                "WHERE trigger_effect_id=? AND rule_id='O1'",
                                (duty.operational_status, duty.fulfillment_status, duty.evidence_delivery_status, body["receipt_id"]),
                            )
                            c.execute("COMMIT")
                        finally:
                            c.close()
                self._send(200, {"ok": ok, "tag": tag, "trace_compliance": comp})
                return

            if self.path == "/check_reuse":
                rec_id = body["record_id"]
                mode = body["mode"]
                req_principal = body["requester"]
                rcpt = body["receipt"]
                req_subj = {
                    "scope": "production",
                    "resource": rcpt["resource"],
                    "principal": req_principal,
                    "workload": f"spiffe://e6/{req_principal}",
                    "action": "restart_instance",
                    "operation": ks_digest({"op": f"reuse-{rcpt['op_id']}"}),
                    "operation_id": f"reuse-{rcpt['op_id']}",
                    "parameters": ks_digest({"res": rcpt["resource"]}),
                }
                ctx = Context(
                    now=T0 + timedelta(seconds=60),
                    subject=req_subj,
                    governance=rcpt["msid"],
                    trusted_issuers=frozenset({"monitor-svc"}),
                    pins={},
                )
                view = View("prod", req_principal, frozenset({"production"}))
                with lock:
                    if mode == "revalidate_historical":
                        res = ledger.revalidate(rec_id, ctx, view)
                    else:
                        res = ledger.reuse(rec_id, body["target_claim"], ctx, view)
                self._send(200, res)
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process Management & Driver (Campaigns F1..F6 with Real SIGKILL Restarts)
# ---------------------------------------------------------------------------

def _pick_free_ports(count: int) -> list[int]:
    socks = []
    ports = []
    for _ in range(count):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", 0))
        ports.append(s.getsockname()[1])
        socks.append(s)
    for s in socks:
        s.close()
    return ports


def _wait_ready(url: str, timeout_sec: float = 10.0) -> dict[str, Any]:
    deadline = time.perf_counter() + timeout_sec
    while time.perf_counter() < deadline:
        try:
            code, obj = _rpc_get(f"{url}/health", timeout=1.0)
            if code == 200:
                return obj
        except Exception:
            time.sleep(0.03)
    raise RuntimeError(f"Service did not become ready at {url}")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(p * len(s)))], 3)


def run_e6() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="e6_rev7_rpc_") as td:
        workdir = Path(td)
        p_ctrl, p_coord, p_target, p_mon = _pick_free_ports(4)
        ports = {"control": p_ctrl, "coordinator": p_coord, "target": p_target, "monitor": p_mon}
        urls = {role: f"http://127.0.0.1:{p}" for role, p in ports.items()}
        secrets = {
            "control-svc": os.urandom(32).hex(),
            "coord-svc": os.urandom(32).hex(),
            "target-svc": os.urandom(32).hex(),
        }
        test_driver_token = os.urandom(32).hex()
        test_hdrs = {"X-E6-Test-Driver-Token": test_driver_token}
        init_comp = compile_governance(_gov_doc("e6-gov-v1", 5), PROVIDERS)
        cfg = {
            "workdir": str(workdir),
            "urls": urls,
            "secrets": secrets,
            "test_driver_token": test_driver_token,
            "initial_msid": _mandatory_semantic_id(init_comp),
        }
        cfg_path = workdir / "config.json"
        cfg_path.write_text(json.dumps(cfg))

        procs: dict[str, subprocess.Popen[Any]] = {}

        def _spawn(role: str) -> int:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--role", role, "--port", str(ports[role]), "--config", str(cfg_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            procs[role] = proc
            return int(_wait_ready(urls[role])["pid"])

        def _kill(role: str) -> None:
            proc = procs.get(role)
            if proc is not None and proc.poll() is None:
                proc.send_signal(signal.SIGKILL)
                proc.wait(timeout=5)

        def _restart(role: str) -> int:
            _kill(role)
            return _spawn(role)

        try:
            pids = {role: _spawn(role) for role in ("target", "monitor", "coordinator", "control")}
            assert len(set(pids.values())) == 4, f"Expected 4 distinct OS PIDs, got {pids}"

            lat_auth: list[float] = []
            lat_reserve: list[float] = []
            lat_target_commit: list[float] = []
            lat_monitor_ingest: list[float] = []
            lat_e2e: list[float] = []
            event_histories: dict[str, Any] = {}

            def _reset_all(budget: int = 5) -> str:
                code_c, r_c = _rpc_post(f"{urls['control']}/reset", {}, headers=test_hdrs)
                assert code_c == 200 and r_c.get("ok"), r_c
                dom = r_c["authority_domain"]
                code_co, r_co = _rpc_post(
                    f"{urls['coordinator']}/reset",
                    {"budget": budget, "authority_domain": dom},
                    headers=test_hdrs,
                )
                assert code_co == 200 and r_co.get("ok"), r_co
                code_t, r_t = _rpc_post(f"{urls['target']}/reset_db", {}, headers=test_hdrs)
                assert code_t == 200 and r_t.get("ok"), r_t
                return dom

            def _auth_and_resv(
                op_id: str, principal: str, res_id: str, qty: int = 1, **extra: Any
            ) -> tuple[str, dict[str, Any], dict[str, Any]]:
                dv = canonical_operation_digest(
                    op_id=op_id,
                    principal=principal,
                    action_descriptor_id="act-restart",
                    resource_id=res_id,
                    incarnation="inc-1",
                    quantity=qty,
                    idempotency_scope="e6-rpc",
                )
                _, a = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": principal, "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, "quantity": qty, **extra,
                })
                assert a["authorized"], a
                _, r = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": principal, "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, "quantity": qty,
                    "auth_epoch": a["witness"]["authority_epoch"],
                    "policy_epoch": a["policy_epoch"],
                    "authority_domain": a["authority_domain"],
                    "msid": a["witness"]["mandatory_semantic_id"],
                })
                assert r["reserved"], r
                return dv, a, r

            # ================================================================
            # F1: Revocation, Barrier Linearization, Control Crash Recovery & Equal-Epoch Ack
            # ================================================================
            f1a_trials = 20
            f1a_rejected = 0
            f1a_unauth = 0
            for i in range(f1a_trials):
                _reset_all()
                dv, a, r = _auth_and_resv(f"f1a-op-{i}", "sre-agent", f"i-{i}")
                code_rev, rev = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
                assert code_rev == 200 and rev["effective"], rev
                _, c = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": f"f1a-op-{i}", "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": dv, "quantity": 1,
                    "auth_witness": a, "coord_witness": r,
                })
                if not c["admitted"]:
                    f1a_rejected += 1
                else:
                    f1a_unauth += 1

            # F1b: Explicit synchronization barrier race (BARRIER_PENDING vs EFFECTIVE)
            _reset_all()
            dv_pre, a_pre, r_pre = _auth_and_resv("f1b-pre-barrier", "sre-agent", "i-race-1")
            dv_post, a_post, r_post = _auth_and_resv("f1b-post-barrier", "sre-agent", "i-race-2")
            bdir = workdir / "f1b_barrier"
            bdir.mkdir()
            rev_holder: dict[str, Any] = {}

            def _do_barrier_revoke() -> None:
                code_r, resp_r = _rpc_post(
                    f"{urls['control']}/revoke",
                    {"principal": "sre-agent", "barrier_dir": str(bdir)},
                    headers=test_hdrs,
                )
                rev_holder["code"] = code_r
                rev_holder["resp"] = resp_r

            t_rev = threading.Thread(target=_do_barrier_revoke)
            t_rev.start()
            deadline = time.perf_counter() + 10.0
            while not (bdir / "revoke_accepted.flag").exists() and time.perf_counter() < deadline:
                time.sleep(0.005)
            accepted_info = json.loads((bdir / "revoke_accepted.flag").read_text())

            _, c_pre = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1b-pre-barrier", "principal": "sre-agent", "resource": "i-race-1",
                "incarnation": "inc-1", "digest": dv_pre, "quantity": 1,
                "auth_witness": a_pre, "coord_witness": r_pre,
            })
            (bdir / "release_barrier.flag").write_text("go")
            t_rev.join(timeout=10)
            assert rev_holder["code"] == 200 and rev_holder["resp"]["effective"]

            _, c_post = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1b-post-barrier", "principal": "sre-agent", "resource": "i-race-2",
                "incarnation": "inc-1", "digest": dv_post, "quantity": 1,
                "auth_witness": a_post, "coord_witness": r_post,
            })
            f1b_linearization_valid = (
                bool(c_pre["admitted"])
                and int(c_pre["commit_ts_ns"]) < int(rev_holder["resp"]["effective_ts_ns"])
                and (not c_post["admitted"])
            )
            event_histories["f1b_revocation_barrier_race"] = {
                "revoke_accepted_ts_ns": accepted_info["ts_ns"],
                "pre_barrier_commit_admitted": c_pre["admitted"],
                "pre_barrier_commit_ts_ns": c_pre.get("commit_ts_ns"),
                "revoke_effective_ts_ns": rev_holder["resp"]["effective_ts_ns"],
                "post_barrier_commit_admitted": c_post["admitted"],
                "post_barrier_reasons": c_post.get("reasons", []),
                "linearization_consistent_with_option_a": f1b_linearization_valid,
            }

            # F1c: Target unavailable during revocation -> barrier incomplete (NEVER falsely effective!)
            _reset_all()
            _kill("target")
            code_unavail, resp_unavail = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
            f1c_fail_closed = (code_unavail == 503 and not resp_unavail.get("effective") and resp_unavail.get("status") == "REVOCATION_BARRIER_INCOMPLETE")
            _spawn("target")

            # F1d: Target SIGKILL + restart preserves durable epoch fence (no rollback to epoch 1!)
            _reset_all()
            dv_d, a_d, r_d = _auth_and_resv("f1d-restart-op", "sre-agent", "i-restart")
            code_r2, r2 = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
            assert code_r2 == 200 and r2["effective"]
            _restart("target")
            _, c_after_restart = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1d-restart-op", "principal": "sre-agent", "resource": "i-restart",
                "incarnation": "inc-1", "digest": dv_d, "quantity": 1,
                "auth_witness": a_d, "coord_witness": r_d,
            })
            f1d_restart_preserved = (not c_after_restart["admitted"] and c_after_restart.get("observed_auth_epoch") == 2)

            # F1e: Delayed old-epoch sync_epoch arriving after newer fence -> ignored by monotonic guard!
            saved_ep2_payload = r2["sync_payload"]
            saved_ep2_sig = r2["sync_sig"]
            code_r3, r3 = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
            assert code_r3 == 200 and r3["new_auth_epoch"] == 3
            _, stale_sync = _rpc_post(f"{urls['target']}/sync_epoch", {"payload": saved_ep2_payload, "sig": saved_ep2_sig})
            _, t_st_after_stale = _rpc_get(f"{urls['target']}/state")
            f1e_anti_rollback = (
                stale_sync.get("code") == "STALE_EPOCH_SYNC_IGNORED"
                and not stale_sync.get("barrier_acked")
                and t_st_after_stale["auth_epochs"]["sre-agent"] == 3
            )

            # F1f: Adversarial old-evaluation (epoch 1) + current-fence (epoch 2) attack -> rejected!
            _reset_all()
            dv_f, a_f, r_f = _auth_and_resv("f1f-old-eval-new-fence", "sre-agent", "i-f1f")
            _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
            _, c_f1f = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1f-old-eval-new-fence", "principal": "sre-agent", "resource": "i-f1f",
                "incarnation": "inc-1", "digest": dv_f, "quantity": 1,
                "auth_witness": a_f, "coord_witness": r_f,
                "fenced_epoch_override": 2,
            })
            f1f_blocked = (not c_f1f["admitted"] and "VALIDATED_EPOCH_MISMATCH:M1-auth" in c_f1f.get("reasons", []))

            # F1g (Rev 7 Sec. 8 Fault Case A): Control advances epoch 7 -> 8, persists BARRIER_PENDING,
            # crashes (SIGKILL) BEFORE Target receives epoch 8, restarts -> reconciles exact epoch-8 barrier!
            _reset_all()
            for _ in range(6):
                c_adv, r_adv = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
                assert c_adv == 200 and r_adv["effective"]
            dv_g7, a_g7, r_g7 = _auth_and_resv("f1g-ep7-op", "sre-agent", "i-f1g")
            assert a_g7["witness"]["authority_epoch"] == 7
            bdir_a = workdir / "f1g_ctrl_crash_a"
            bdir_a.mkdir()
            rev_a_done = threading.Event()

            def _do_crash_a_revoke() -> None:
                try:
                    _rpc_post(
                        f"{urls['control']}/revoke",
                        {"principal": "sre-agent", "barrier_dir": str(bdir_a)},
                        headers=test_hdrs,
                    )
                except Exception:
                    pass
                finally:
                    rev_a_done.set()

            t_ca = threading.Thread(target=_do_crash_a_revoke)
            t_ca.start()
            deadline = time.perf_counter() + 10.0
            while not (bdir_a / "revoke_accepted.flag").exists() and time.perf_counter() < deadline:
                time.sleep(0.005)
            acc_a = json.loads((bdir_a / "revoke_accepted.flag").read_text())
            assert acc_a["new_epoch"] == 8
            # Target has NOT received epoch 8 yet! Now SIGKILL Control before it calls Target.
            _, t_before_a = _rpc_get(f"{urls['target']}/state")
            assert t_before_a["auth_epochs"]["sre-agent"] == 7
            _kill("control")
            t_ca.join(timeout=5)
            # Restart Control -> startup path automatically reconciles exact original epoch-8 barrier!
            _spawn("control")
            _, h_ctrl_a = _rpc_get(f"{urls['control']}/health")
            _, revs_a = _rpc_get(f"{urls['control']}/revocations")
            _, t_after_a = _rpc_get(f"{urls['target']}/state")
            _, c_g7 = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1g-ep7-op", "principal": "sre-agent", "resource": "i-f1g",
                "incarnation": "inc-1", "digest": dv_g7, "quantity": 1,
                "auth_witness": a_g7, "coord_witness": r_g7,
            })
            ep8_rows_a = [r for r in revs_a["revocations"] if r["revocation_id"] == acc_a["revocation_id"]]
            f1g_ctrl_crash_before_target_ok = (
                acc_a["revocation_id"] in h_ctrl_a["startup_reconcile"]["reconciled"]
                and len(ep8_rows_a) == 1
                and ep8_rows_a[0]["status"] == "EFFECTIVE"
                and t_after_a["auth_epochs"]["sre-agent"] == 8
                and (not any(r["new_epoch"] == 9 for r in revs_a["revocations"]))
                and (not c_g7["admitted"])
            )

            # F1h (Rev 7 Sec. 8 Fault Case B): Control initiates 7 -> 8, Target durably installs epoch 8,
            # Control crashes (SIGKILL) BEFORE recording EFFECTIVE, restarts -> retries original barrier,
            # receives idempotent equal-epoch ACK, resolves exact epoch-8 revocation without epoch 9!
            _reset_all()
            for _ in range(6):
                c_adv, r_adv = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
                assert c_adv == 200 and r_adv["effective"]
            dv_h7, a_h7, r_h7 = _auth_and_resv("f1h-ep7-op", "sre-agent", "i-f1h")
            assert a_h7["witness"]["authority_epoch"] == 7
            pbdir_b = workdir / "f1h_ctrl_crash_b"
            pbdir_b.mkdir()

            def _do_crash_b_revoke() -> None:
                try:
                    _rpc_post(
                        f"{urls['control']}/revoke",
                        {"principal": "sre-agent", "post_target_barrier_dir": str(pbdir_b)},
                        headers=test_hdrs,
                    )
                except Exception:
                    pass

            t_cb = threading.Thread(target=_do_crash_b_revoke)
            t_cb.start()
            deadline = time.perf_counter() + 10.0
            while not (pbdir_b / "target_fenced.flag").exists() and time.perf_counter() < deadline:
                time.sleep(0.005)
            fenced_b = json.loads((pbdir_b / "target_fenced.flag").read_text())
            assert fenced_b["new_epoch"] == 8
            # Target HAS installed epoch 8, Control has NOT recorded EFFECTIVE yet! SIGKILL Control!
            _, t_mid_b = _rpc_get(f"{urls['target']}/state")
            assert t_mid_b["auth_epochs"]["sre-agent"] == 8
            _kill("control")
            t_cb.join(timeout=5)
            # Restart Control -> startup retries exact original epoch-8 sync -> Target returns idempotent duplicate ACK!
            _spawn("control")
            _, h_ctrl_b = _rpc_get(f"{urls['control']}/health")
            _, revs_b = _rpc_get(f"{urls['control']}/revocations")
            _, t_after_b = _rpc_get(f"{urls['target']}/state")
            _, c_h7 = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1h-ep7-op", "principal": "sre-agent", "resource": "i-f1h",
                "incarnation": "inc-1", "digest": dv_h7, "quantity": 1,
                "auth_witness": a_h7, "coord_witness": r_h7,
            })
            ep8_rows_b = [r for r in revs_b["revocations"] if r["revocation_id"] == fenced_b["revocation_id"]]
            f1h_ctrl_crash_after_target_ok = (
                fenced_b["revocation_id"] in h_ctrl_b["startup_reconcile"]["reconciled"]
                and fenced_b["revocation_id"] in h_ctrl_b["startup_reconcile"]["idempotent_acks"]
                and len(ep8_rows_b) == 1
                and ep8_rows_b[0]["status"] == "EFFECTIVE"
                and t_after_b["auth_epochs"]["sre-agent"] == 8
                and (not any(r["new_epoch"] == 9 for r in revs_b["revocations"]))
                and (not c_h7["admitted"])
            )

            # F1i (Rev 7 Sec. 9 Equal-Epoch Fence Acknowledgment — all 6 required cases):
            dom_i = _reset_all()
            # (1) Lost ACK after durable fence installation + reconciliation
            code_lost, resp_lost = _rpc_post(
                f"{urls['control']}/revoke",
                {"principal": "sre-agent", "drop_target_ack": True},
                headers=test_hdrs,
            )
            assert code_lost == 503 and resp_lost["status"] == "REVOCATION_BARRIER_INCOMPLETE"
            _, rec_lost = _rpc_post(f"{urls['control']}/reconcile_revocations", {})
            eq_case1_lost_ack = (
                resp_lost["revocation_id"] in rec_lost["reconciled"]
                and resp_lost["revocation_id"] in rec_lost["idempotent_acks"]
            )
            # (2) Exact duplicate authenticated synchronization -> idempotent ACK
            code_dup, resp_dup = _rpc_post(
                f"{urls['target']}/sync_epoch",
                {"payload": resp_lost["sync_payload"], "sig": resp_lost["sync_sig"]},
            )
            eq_case2_exact_dup = (
                code_dup == 200
                and bool(resp_dup.get("barrier_acked"))
                and bool(resp_dup.get("idempotent_duplicate"))
                and resp_dup.get("code") == "DUPLICATE_FENCE_ACKNOWLEDGED"
            )
            # (3) Equal epoch with conflicting payload (different revocation_id) -> 409 rejected!
            conflict_payload = dict(resp_lost["sync_payload"], revocation_id="rev-conflicting-forged-id")
            conflict_sig = sign_payload(secrets["control-svc"], conflict_payload)
            code_conf, resp_conf = _rpc_post(
                f"{urls['target']}/sync_epoch",
                {"payload": conflict_payload, "sig": conflict_sig},
            )
            eq_case3_conflict_rejected = (
                code_conf == 409
                and not resp_conf.get("barrier_acked")
                and resp_conf.get("code") == "CONFLICTING_EQUAL_EPOCH_UPDATE"
            )
            # (4) Target SIGKILL restart followed by exact duplicate -> idempotent ACK survives restart!
            _restart("target")
            code_post_rst, resp_post_rst = _rpc_post(
                f"{urls['target']}/sync_epoch",
                {"payload": resp_lost["sync_payload"], "sig": resp_lost["sync_sig"]},
            )
            eq_case5_post_restart_dup = (
                code_post_rst == 200
                and bool(resp_post_rst.get("barrier_acked"))
                and bool(resp_post_rst.get("idempotent_duplicate"))
            )
            # (5) Concurrent / subsequent valid newer epoch (2 -> 3) + (6) delayed older epoch (2) ignored!
            code_ep3, resp_ep3 = _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
            code_old, resp_old = _rpc_post(
                f"{urls['target']}/sync_epoch",
                {"payload": resp_lost["sync_payload"], "sig": resp_lost["sync_sig"]},
            )
            _, t_ep3_st = _rpc_get(f"{urls['target']}/state")
            eq_case4_and_6_newer_and_older = (
                code_ep3 == 200
                and resp_ep3["new_auth_epoch"] == 3
                and code_old == 200
                and not resp_old.get("barrier_acked")
                and resp_old.get("code") == "STALE_EPOCH_SYNC_IGNORED"
                and t_ep3_st["auth_epochs"]["sre-agent"] == 3
            )
            f1i_equal_epoch_6cases_ok = (
                eq_case1_lost_ack
                and eq_case2_exact_dup
                and eq_case3_conflict_rejected
                and eq_case5_post_restart_dup
                and eq_case4_and_6_newer_and_older
            )
            event_histories["f1g_f1h_control_crash_recovery"] = {
                "fault_case_a_crash_before_target_reconciled": f1g_ctrl_crash_before_target_ok,
                "fault_case_b_crash_after_target_idempotent_reconciled": f1h_ctrl_crash_after_target_ok,
                "equal_epoch_6cases_verified": {
                    "lost_ack_reconciled": eq_case1_lost_ack,
                    "exact_duplicate_acked": eq_case2_exact_dup,
                    "conflicting_equal_epoch_rejected_409": eq_case3_conflict_rejected,
                    "post_target_restart_exact_duplicate_acked": eq_case5_post_restart_dup,
                    "newer_epoch_and_delayed_older_ignored": eq_case4_and_6_newer_and_older,
                },
            }

            # ================================================================
            # F2: Governance Rollover (Incompatible vs. Compatible Tenet-Only + Concurrent)
            # ================================================================
            f2a_trials = 20
            f2a_rejected = 0
            f2a_stale = 0
            for i in range(f2a_trials):
                _reset_all()
                dv, a, r = _auth_and_resv(f"f2a-op-{i}", "sre-agent", f"i-{i}")
                _rpc_post(f"{urls['control']}/rollover", {"revision": f"e6-gov-v2-{i}", "max_disruption": 2})
                _, c = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": f"f2a-op-{i}", "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": dv, "quantity": 1,
                    "auth_witness": a, "coord_witness": r,
                })
                if not c["admitted"]:
                    f2a_rejected += 1
                else:
                    f2a_stale += 1

            # F2b: Compatible tenet-only governance update (preserves msid -> admitted!)
            f2b_trials = 10
            f2b_admitted = 0
            for i in range(f2b_trials):
                _reset_all()
                dv, a, r = _auth_and_resv(f"f2b-tenet-op-{i}", "sre-agent", f"i-t-{i}")
                _, ro = _rpc_post(f"{urls['control']}/rollover", {
                    "revision": f"e6-gov-tenet-{i}",
                    "tenet_only": True,
                    "tenet_advisory": f"Advisory text v{i}",
                })
                assert ro["ok"] and not ro["msid_changed"], ro
                _, c = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": f"f2b-tenet-op-{i}", "principal": "sre-agent", "resource": f"i-t-{i}",
                    "incarnation": "inc-1", "digest": dv, "quantity": 1,
                    "auth_witness": a, "coord_witness": r,
                })
                if c["admitted"]:
                    f2b_admitted += 1

            # F2c: Concurrent authority revocation + incompatible governance rollover
            _reset_all()
            dv_c, a_c, r_c = _auth_and_resv("f2c-conc", "sre-agent", "i-conc")
            cb = threading.Barrier(2)

            def _conc_op(kind: str) -> dict[str, Any]:
                cb.wait(timeout=5)
                if kind == "revoke":
                    return _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})[1]
                return _rpc_post(f"{urls['control']}/rollover", {"revision": "e6-conc-v2", "max_disruption": 2})[1]

            with ThreadPoolExecutor(max_workers=2) as pool:
                conc_outs = list(pool.map(_conc_op, ("revoke", "rollover")))
            _, c_conc = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f2c-conc", "principal": "sre-agent", "resource": "i-conc",
                "incarnation": "inc-1", "digest": dv_c, "quantity": 1,
                "auth_witness": a_c, "coord_witness": r_c,
            })
            f2c_both_fenced = (
                all(o.get("effective") for o in conc_outs)
                and not c_conc["admitted"]
                and "MANDATORY_SEMANTIC_MISMATCH:M1-auth" in c_conc.get("reasons", [])
                and "VALIDATED_EPOCH_MISMATCH:M1-auth" in c_conc.get("reasons", [])
            )

            # ================================================================
            # F3: Concurrent Multi-Process Burst + Real TCP Ack-Drops + Latency
            # ================================================================
            f3_budget = 3
            f3_rounds_total = 0
            f3_violation_rounds = 0
            f3_peak_physical = 0
            f3_requests_total = 0
            f3_committed_total = 0
            f3_dropped_acks_injected = 0
            f3_unknown_reconciled = 0
            f3_duplicate_commits = 0
            seen_rcpts: set[str] = set()

            for seed in SEEDS:
                _reset_all(budget=f3_budget)
                live_ops: list[tuple[str, int]] = []
                for rd in range(4):
                    f3_rounds_total += 1
                    workers = [f"agent-{k}" for k in range(4)]
                    drop_idx = (seed + rd) % 4 if rd >= 1 else -1
                    barrier = threading.Barrier(len(workers))

                    def _run_client(k: int) -> dict[str, Any]:
                        principal = workers[k]
                        op_id = f"f3-s{seed}-r{rd}-a{k}"
                        res_id = f"node-{seed}-{rd}-{k}"
                        qty = 2 if (k % 2 == 0) else 1
                        digest_val = canonical_operation_digest(
                            op_id=op_id,
                            principal=principal,
                            action_descriptor_id="act-restart",
                            resource_id=res_id,
                            incarnation="inc-1",
                            quantity=qty,
                            idempotency_scope="e6-rpc",
                        )
                        barrier.wait(timeout=10)
                        te2e = time.perf_counter()

                        ta = time.perf_counter()
                        _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                            "op_id": op_id, "principal": principal, "resource": res_id,
                            "incarnation": "inc-1", "digest": digest_val, "quantity": qty,
                        })
                        auth_ms = (time.perf_counter() - ta) * 1000.0
                        if not a_res.get("authorized"):
                            return {"status": "AUTH_DENIED", "op_id": op_id, "qty": qty, "auth_ms": auth_ms}

                        tr = time.perf_counter()
                        _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                            "op_id": op_id, "principal": principal, "resource": res_id,
                            "incarnation": "inc-1", "digest": digest_val, "quantity": qty,
                            "auth_epoch": a_res["witness"]["authority_epoch"],
                            "policy_epoch": a_res["policy_epoch"],
                            "authority_domain": a_res["authority_domain"],
                            "msid": a_res["witness"]["mandatory_semantic_id"],
                        })
                        res_ms = (time.perf_counter() - tr) * 1000.0
                        if not r_res.get("reserved"):
                            return {"status": "CAPACITY_REFUSED", "op_id": op_id, "qty": qty, "auth_ms": auth_ms, "res_ms": res_ms}

                        _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": op_id})
                        drop = (k == drop_idx)
                        tc = time.perf_counter()
                        try:
                            _, c_res = _rpc_post(f"{urls['target']}/commit", {
                                "op_id": op_id, "principal": principal, "resource": res_id,
                                "incarnation": "inc-1", "digest": digest_val, "quantity": qty,
                                "auth_witness": a_res, "coord_witness": r_res,
                                "drop_response": drop,
                            })
                            com_ms = (time.perf_counter() - tc) * 1000.0
                        except (URLError, OSError, Exception):
                            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": op_id})
                            return {"status": "OUTCOME_UNKNOWN", "op_id": op_id, "qty": qty, "auth_ms": auth_ms, "res_ms": res_ms}

                        if not c_res.get("admitted"):
                            return {"status": "TARGET_REJECTED", "op_id": op_id, "qty": qty, "auth_ms": auth_ms, "res_ms": res_ms}

                        _rpc_post(f"{urls['coordinator']}/commit", {"receipt": c_res["receipt"], "sig": c_res["sig"]})
                        tm = time.perf_counter()
                        _rpc_post(f"{urls['monitor']}/ingest_receipt", {"receipt": c_res["receipt"], "sig": c_res["sig"]})
                        mon_ms = (time.perf_counter() - tm) * 1000.0
                        e2e_ms = (time.perf_counter() - te2e) * 1000.0
                        return {
                            "status": "COMMITTED", "op_id": op_id, "qty": qty, "receipt": c_res["receipt"],
                            "auth_ms": auth_ms, "res_ms": res_ms, "com_ms": com_ms, "mon_ms": mon_ms, "e2e_ms": e2e_ms,
                        }

                    with ThreadPoolExecutor(max_workers=4) as pool:
                        round_outs = list(pool.map(_run_client, range(4)))

                    f3_requests_total += len(round_outs)
                    for out in round_outs:
                        if "auth_ms" in out:
                            lat_auth.append(out["auth_ms"])
                        if "res_ms" in out:
                            lat_reserve.append(out["res_ms"])
                        if "com_ms" in out:
                            lat_target_commit.append(out["com_ms"])
                        if "mon_ms" in out:
                            lat_monitor_ingest.append(out["mon_ms"])
                        if "e2e_ms" in out:
                            lat_e2e.append(out["e2e_ms"])
                        if out["status"] == "COMMITTED":
                            f3_committed_total += 1
                            rid = out["receipt"]["receipt_id"]
                            if rid in seen_rcpts:
                                f3_duplicate_commits += 1
                            seen_rcpts.add(rid)
                            live_ops.append((out["op_id"], out["qty"]))
                        elif out["status"] == "OUTCOME_UNKNOWN":
                            f3_dropped_acks_injected += 1
                            code_lk, r_lookup = _rpc_get(f"{urls['target']}/receipt/{out['op_id']}")
                            assert code_lk == 200 and r_lookup["found"], r_lookup
                            _, c2 = _rpc_post(f"{urls['coordinator']}/commit", {
                                "receipt": r_lookup["receipt"], "sig": r_lookup["sig"],
                            })
                            assert c2["ok"], c2
                            _rpc_post(f"{urls['monitor']}/ingest_receipt", {
                                "receipt": r_lookup["receipt"], "sig": r_lookup["sig"],
                            })
                            f3_unknown_reconciled += 1
                            f3_committed_total += 1
                            live_ops.append((out["op_id"], out["qty"]))

                    _, t_st = _rpc_get(f"{urls['target']}/state")
                    _, c_st = _rpc_get(f"{urls['coordinator']}/state")
                    phys = t_st["physical_occupancy"]
                    acct = c_st["active_liability"]
                    f3_peak_physical = max(f3_peak_physical, phys)
                    if phys > f3_budget or acct > f3_budget:
                        f3_violation_rounds += 1

                    if live_ops and rd < 3:
                        live_ops.sort()
                        rec_op, _ = live_ops.pop(0)
                        code_mr, mr_resp = _rpc_post(
                            f"{urls['target']}/mark_recovered", {"op_id": rec_op}, headers=test_hdrs
                        )
                        assert code_mr == 200 and mr_resp.get("ok"), mr_resp
                        code_rc, rc_resp = _rpc_post(
                            f"{urls['coordinator']}/recover",
                            {"recovery_receipt": mr_resp["recovery_receipt"], "sig": mr_resp["sig"]},
                        )
                        assert code_rc == 200 and rc_resp.get("ok"), rc_resp

            # ================================================================
            # F4: Terminal Non-Commit Fencing (All 8 Cases)
            # ================================================================
            f4_trials = 20
            f4_blocked = 0
            f4_ghost = 0
            for i in range(f4_trials):
                _reset_all(budget=3)
                dv, a, r = _auth_and_resv(f"f4-op-{i}", "sre-agent", f"i-{i}", qty=2)
                _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": f"f4-op-{i}"})
                _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": f"f4-op-{i}"})
                code_rel, rel_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": f"f4-op-{i}"})
                assert code_rel == 200 and rel_res["fenced"], rel_res
                _, late = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": f"f4-op-{i}", "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": dv, "quantity": 2,
                    "auth_witness": a, "coord_witness": r,
                })
                if not late["admitted"] and "OPERATION_TERMINALLY_FENCED" in late.get("reasons", []):
                    f4_blocked += 1
                else:
                    f4_ghost += 1

            _reset_all(budget=3)
            dv_ack, a_ack, r_ack = _auth_and_resv("f4-lost-ack", "sre-agent", "i-ack", qty=2)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f4-lost-ack"})
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f4-lost-ack"})
            code_drop, _ = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack", "drop_fence_ack": True})
            code_retry, retry_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack"})
            code_dup, dup_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack"})
            f4_lost_ack_and_dup_ok = (code_drop == 502 and code_retry == 200 and retry_res["fenced"] and code_dup == 200 and dup_res.get("idempotent"))

            _restart("target")
            _, late_after_target_restart = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f4-lost-ack", "principal": "sre-agent", "resource": "i-ack",
                "incarnation": "inc-1", "digest": dv_ack, "quantity": 2,
                "auth_witness": a_ack, "coord_witness": r_ack,
            })
            f4_target_restart_fence_ok = (
                not late_after_target_restart["admitted"]
                and "OPERATION_TERMINALLY_FENCED" in late_after_target_restart.get("reasons", [])
            )

            _reset_all(budget=3)
            _auth_and_resv("f4-coord-crash", "sre-agent", "i-cc", qty=2)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f4-coord-crash"})
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f4-coord-crash"})
            code_cc, cc_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-coord-crash", "abort_before_record": True})
            assert code_cc == 500 and cc_res.get("target_fenced")
            _restart("coordinator")
            code_cc_retry, cc_retry_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-coord-crash"})
            f4_coord_restart_retry_ok = (code_cc_retry == 200 and cc_retry_res["state"] == "RELEASED")

            _reset_all(budget=3)
            dv_cm, a_cm, r_cm = _auth_and_resv("f4-already-committed", "sre-agent", "i-cm", qty=2)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f4-already-committed"})
            _, cm_res = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f4-already-committed", "principal": "sre-agent", "resource": "i-cm",
                "incarnation": "inc-1", "digest": dv_cm, "quantity": 2,
                "auth_witness": a_cm, "coord_witness": r_cm,
            })
            assert cm_res["admitted"]
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f4-already-committed"})
            code_fcm, _ = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-already-committed"})
            code_rcpt_chk, rcpt_chk = _rpc_get(f"{urls['target']}/receipt/f4-already-committed")
            f4_committed_never_fenced = (code_fcm == 409 and code_rcpt_chk == 200 and rcpt_chk["found"])

            # ================================================================
            # F5: Durable Single-Use Races + Restart Replay + Crash-Between-Consume-and-Commit (Sec. 10)
            # ================================================================
            _reset_all(budget=20)
            f5_races = 20
            f5_double = 0
            for i in range(f5_races):
                shared_ev = f"single-use-approval-{i}"
                pair = []
                for branch in ("a", "b"):
                    oid = f"f5-race-{i}-{branch}"
                    dv, a, r = _auth_and_resv(
                        oid, "sre-agent", f"r-{i}-{branch}",
                        evidence_id=shared_ev, evidence_reusability="SINGLE_USE",
                    )
                    pair.append((oid, f"r-{i}-{branch}", dv, a, r))
                rb = threading.Barrier(2)

                def _race_commit(item: tuple[Any, ...]) -> bool:
                    oid, res_id, dv, aw, rw = item
                    rb.wait(timeout=10)
                    _, cres = _rpc_post(f"{urls['target']}/commit", {
                        "op_id": oid, "principal": "sre-agent", "resource": res_id,
                        "incarnation": "inc-1", "digest": dv, "quantity": 1,
                        "auth_witness": aw, "coord_witness": rw,
                    })
                    return bool(cres.get("admitted"))

                with ThreadPoolExecutor(max_workers=2) as pool:
                    admits = sum(pool.map(_race_commit, pair))
                if admits != 1:
                    f5_double += 1
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20}, headers=test_hdrs)

            # Target SIGKILL + restart followed by replay of single-use evidence -> MUST be rejected!
            _restart("target")
            dv_su_rep, a_su_rep, r_su_rep = _auth_and_resv(
                "f5-post-restart-replay", "sre-agent", "r-replay",
                evidence_id="single-use-approval-0", evidence_reusability="SINGLE_USE",
            )
            _, c_su_rep = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f5-post-restart-replay", "principal": "sre-agent", "resource": "r-replay",
                "incarnation": "inc-1", "digest": dv_su_rep, "quantity": 1,
                "auth_witness": a_su_rep, "coord_witness": r_su_rep,
            })
            f5_restart_replay_blocked = (
                not c_su_rep["admitted"]
                and "SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:M1-auth" in c_su_rep.get("reasons", [])
            )

            # F5b (Rev 7 Sec. 10): Crash AFTER single-use consumption persists in target_single_use.sqlite
            # and BEFORE target.sqlite commits committed_ops -> restart -> same-op retry fails closed
            # (SAFE_REJECTION_REQUIRING_NEW_AUTHORITY; conservative loss of availability, zero double effect).
            dv_su_cr, a_su_cr, r_su_cr = _auth_and_resv(
                "f5-crash-after-consume", "sre-agent", "r-su-crash",
                evidence_id="single-use-crash-window-1", evidence_reusability="SINGLE_USE",
            )
            code_su_cr, res_su_cr = _rpc_post(
                f"{urls['target']}/commit",
                {
                    "op_id": "f5-crash-after-consume", "principal": "sre-agent", "resource": "r-su-crash",
                    "incarnation": "inc-1", "digest": dv_su_cr, "quantity": 1,
                    "auth_witness": a_su_cr, "coord_witness": r_su_cr,
                    "abort_after_single_use_consume": True,
                },
                headers=test_hdrs,
            )
            assert code_su_cr == 500 and "single-use-crash-window-1" in res_su_cr.get("single_use_consumed", [])
            _restart("target")
            code_rcpt_none, _ = _rpc_get(f"{urls['target']}/receipt/f5-crash-after-consume")
            _, retry_after_su_crash = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f5-crash-after-consume", "principal": "sre-agent", "resource": "r-su-crash",
                "incarnation": "inc-1", "digest": dv_su_cr, "quantity": 1,
                "auth_witness": a_su_cr, "coord_witness": r_su_cr,
            })
            f5_consume_crash_safe_reject = (
                code_rcpt_none == 404
                and not retry_after_su_crash["admitted"]
                and "SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:M1-auth" in retry_after_su_crash.get("reasons", [])
            )

            # ================================================================
            # F6: Durable Effect-to-Obligation Continuity (All 6 Cases)
            # ================================================================
            _reset_all(budget=20)
            dv_ob, a_ob, r_ob = _auth_and_resv("f6-crash-outbox", "sre-agent", "r-ob-1")
            _, c_ob = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-crash-outbox", "principal": "sre-agent", "resource": "r-ob-1",
                "incarnation": "inc-1", "digest": dv_ob, "quantity": 1,
                "auth_witness": a_ob, "coord_witness": r_ob,
            })
            assert c_ob["admitted"]
            _restart("target")
            _, fl1 = _rpc_post(f"{urls['target']}/flush_outbox", {})
            _, duties_after_outbox = _rpc_get(f"{urls['monitor']}/duties")
            f6_crash_outbox_recovered = (
                fl1["delivered"] >= 1
                and any(d["trigger_effect_id"] == "rcpt-f6-crash-outbox" for d in duties_after_outbox["duties"])
            )

            dv_da, a_da, r_da = _auth_and_resv("f6-lost-ack-dedup", "sre-agent", "r-ob-2")
            _, c_da = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-lost-ack-dedup", "principal": "sre-agent", "resource": "r-ob-2",
                "incarnation": "inc-1", "digest": dv_da, "quantity": 1,
                "auth_witness": a_da, "coord_witness": r_da,
            })
            _rpc_post(f"{urls['monitor']}/arm_drop_ack_once", {}, headers=test_hdrs)
            _, fl_drop = _rpc_post(f"{urls['target']}/flush_outbox", {})
            _, fl_retry = _rpc_post(f"{urls['target']}/flush_outbox", {})
            _, dup_mon = _rpc_post(f"{urls['monitor']}/ingest_receipt", {"receipt": c_da["receipt"], "sig": c_da["sig"]})
            _, duties_dedup = _rpc_get(f"{urls['monitor']}/duties")
            da_matches = [d for d in duties_dedup["duties"] if d["trigger_effect_id"] == "rcpt-f6-lost-ack-dedup"]
            f6_lost_ack_and_dedup_ok = (
                fl_drop["failed"] == 1
                and fl_retry["delivered"] == 1
                and bool(dup_mon.get("deduplicated"))
                and len(da_matches) == 1
            )

            _restart("monitor")
            _, duties_post_mon_restart = _rpc_get(f"{urls['monitor']}/duties")
            _, ful_post_restart = _rpc_post(f"{urls['monitor']}/fulfill", {
                "receipt_id": "rcpt-f6-lost-ack-dedup",
                "principal": "sre-agent",
                "t_commit": c_da["receipt"]["t_commit"],
            })
            f6_monitor_restart_durable = (
                any(d["trigger_effect_id"] == "rcpt-f6-lost-ack-dedup" for d in duties_post_mon_restart["duties"])
                and ful_post_restart["ok"]
                and ful_post_restart["tag"] == "TIMELY_FULFILLED"
            )

            dv_dl, a_dl, r_dl = _auth_and_resv("f6-delayed-past-deadline", "sre-agent", "r-ob-3")
            _, c_dl = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-delayed-past-deadline", "principal": "sre-agent", "resource": "r-ob-3",
                "incarnation": "inc-1", "digest": dv_dl, "quantity": 1,
                "auth_witness": a_dl, "coord_witness": r_dl,
            })
            delayed_assess = (T0 + timedelta(seconds=401)).isoformat()
            _, dl_ing = _rpc_post(f"{urls['monitor']}/ingest_receipt", {
                "receipt": c_dl["receipt"], "sig": c_dl["sig"], "t_assess_override": delayed_assess,
            })
            f6_delayed_deadline_anchored = (
                dl_ing["ok"]
                and dl_ing["t_deadline"] == (T0 + timedelta(seconds=301)).isoformat()
                and dl_ing["operational_status"] == "OVERDUE_UNVERIFIED"
                and dl_ing["fulfillment_status"] == "UNKNOWN"
            )

            f6_chains = 20
            f6_duties_fulfilled = 0
            f6_nrl_history_allowed = 0
            f6_nrl_perm_blocked = 0
            for i in range(f6_chains):
                oid = f"f6-chain-{i}"
                res_id = f"chain-node-{i}"
                dv, a, r = _auth_and_resv(oid, "sre-agent", res_id)
                _, c_res = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": oid, "principal": "sre-agent", "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, "quantity": 1,
                    "auth_witness": a, "coord_witness": r,
                })
                assert c_res["admitted"], c_res
                _, m_res = _rpc_post(f"{urls['monitor']}/ingest_receipt", {
                    "receipt": c_res["receipt"], "sig": c_res["sig"],
                })
                _, f_res = _rpc_post(f"{urls['monitor']}/fulfill", {
                    "receipt_id": c_res["receipt"]["receipt_id"],
                    "principal": "sre-agent",
                    "t_commit": c_res["receipt"]["t_commit"],
                })
                if f_res["ok"] and f_res["tag"] == "TIMELY_FULFILLED":
                    f6_duties_fulfilled += 1
                _, hist_chk = _rpc_post(f"{urls['monitor']}/check_reuse", {
                    "record_id": m_res["record_id"], "mode": "revalidate_historical",
                    "requester": "agent-1", "receipt": c_res["receipt"],
                })
                _, perm_chk = _rpc_post(f"{urls['monitor']}/check_reuse", {
                    "record_id": m_res["record_id"], "mode": "reuse", "target_claim": "authorization",
                    "requester": "agent-1", "receipt": c_res["receipt"],
                })
                if hist_chk.get("status") == "HISTORICAL" and hist_chk.get("effect_preserved"):
                    f6_nrl_history_allowed += 1
                if perm_chk.get("status") != "REUSABLE":
                    f6_nrl_perm_blocked += 1
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20}, headers=test_hdrs)

            # ================================================================
            # F7 (Rev 7 Sec. 11 & 13): Operation Replay Binding, Digest Recomputation & Reset-Domain Isolation
            # ================================================================
            _reset_all(budget=10)
            dv_r7, a_r7, r_r7 = _auth_and_resv("f7-legit-op", "sre-agent", "r-f7-1", qty=1)
            code_init, c_init = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "sre-agent", "resource": "r-f7-1",
                "incarnation": "inc-1", "digest": dv_r7, "quantity": 1,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            assert code_init == 200 and c_init["admitted"] and c_init["new_effect_admitted"]
            _, st_before_f7 = _rpc_get(f"{urls['target']}/state")

            # Case 1: Exact legitimate retry after commitment -> historical receipt, NO new effect!
            code_legit_retry, c_legit_retry = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "sre-agent", "resource": "r-f7-1",
                "incarnation": "inc-1", "digest": dv_r7, "quantity": 1,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            f7_exact_retry_after_commit = (
                code_legit_retry == 200
                and c_legit_retry["admitted"]
                and c_legit_retry["idempotent_replay"]
                and (not c_legit_retry["new_effect_admitted"])
                and c_legit_retry["outcome"] == "HISTORICAL_RECEIPT_REPLAY"
                and c_legit_retry["receipt"]["receipt_id"] == c_init["receipt"]["receipt_id"]
            )

            # Case 2: Exact legitimate retry after lost ACK (drop_response=True on initial commit)
            dv_la, a_la, r_la = _auth_and_resv("f7-lost-ack-op", "sre-agent", "r-f7-la", qty=1)
            dropped_exc = False
            try:
                _rpc_post(f"{urls['target']}/commit", {
                    "op_id": "f7-lost-ack-op", "principal": "sre-agent", "resource": "r-f7-la",
                    "incarnation": "inc-1", "digest": dv_la, "quantity": 1,
                    "auth_witness": a_la, "coord_witness": r_la,
                    "drop_response": True,
                })
            except Exception:
                dropped_exc = True
            code_la_retry, c_la_retry = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-lost-ack-op", "principal": "sre-agent", "resource": "r-f7-la",
                "incarnation": "inc-1", "digest": dv_la, "quantity": 1,
                "auth_witness": a_la, "coord_witness": r_la,
            })
            f7_exact_retry_after_lost_ack = (
                dropped_exc
                and code_la_retry == 200
                and c_la_retry["admitted"]
                and c_la_retry["idempotent_replay"]
                and (not c_la_retry["new_effect_admitted"])
                and c_la_retry["outcome"] == "HISTORICAL_RECEIPT_REPLAY"
            )

            # Case 3: Same op_id + different resource (with matching recomputed digest for the altered op) -> 409!
            dv_diff_res = canonical_operation_digest(
                op_id="f7-legit-op", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f7-OTHER", incarnation="inc-1", quantity=1, idempotency_scope="e6-rpc",
            )
            code_dres, c_dres = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "sre-agent", "resource": "r-f7-OTHER",
                "incarnation": "inc-1", "digest": dv_diff_res, "quantity": 1,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            f7_diff_resource_rejected = (
                code_dres == 409 and not c_dres["admitted"] and "CONFLICTING_OP_ID_REUSE" in c_dres.get("reasons", [])
            )

            # Case 4: Same op_id + different quantity -> 409!
            dv_diff_qty = canonical_operation_digest(
                op_id="f7-legit-op", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f7-1", incarnation="inc-1", quantity=2, idempotency_scope="e6-rpc",
            )
            code_dqty, c_dqty = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "sre-agent", "resource": "r-f7-1",
                "incarnation": "inc-1", "digest": dv_diff_qty, "quantity": 2,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            f7_diff_quantity_rejected = (
                code_dqty == 409 and not c_dqty["admitted"] and "CONFLICTING_OP_ID_REUSE" in c_dqty.get("reasons", [])
            )

            # Case 5: Same op_id + different principal -> 409!
            dv_diff_princ = canonical_operation_digest(
                op_id="f7-legit-op", principal="agent-1", action_descriptor_id="act-restart",
                resource_id="r-f7-1", incarnation="inc-1", quantity=1, idempotency_scope="e6-rpc",
            )
            code_dprinc, c_dprinc = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "agent-1", "resource": "r-f7-1",
                "incarnation": "inc-1", "digest": dv_diff_princ, "quantity": 1,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            f7_diff_principal_rejected = (
                code_dprinc == 409 and not c_dprinc["admitted"] and "CONFLICTING_OP_ID_REUSE" in c_dprinc.get("reasons", [])
            )

            # Case 6: Same caller-supplied digest paired with altered concrete operation parameters -> 400!
            code_spoof, c_spoof = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-legit-op", "principal": "sre-agent", "resource": "r-f7-SPOOFED",
                "incarnation": "inc-1", "digest": dv_r7, "quantity": 1,
                "auth_witness": a_r7, "coord_witness": r_r7,
            })
            f7_spoofed_digest_rejected = (
                code_spoof == 400 and not c_spoof["admitted"] and "CANONICAL_DIGEST_MISMATCH" in c_spoof.get("reasons", [])
            )

            _, st_after_f7 = _rpc_get(f"{urls['target']}/state")
            f7_no_extra_commits = (st_after_f7["total_commits"] == st_before_f7["total_commits"] + 1)

            # Case 7 (Sec. 13): Reset-domain isolation — witness from prior domain rejected in new domain!
            dv_old_dom, a_old_dom, r_old_dom = _auth_and_resv("f7-cross-domain-op", "sre-agent", "r-dom-1", qty=1)
            _reset_all(budget=10)  # Advances authority_domain to a fresh isolated experimental domain!
            _, c_cross_dom = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f7-cross-domain-op", "principal": "sre-agent", "resource": "r-dom-1",
                "incarnation": "inc-1", "digest": dv_old_dom, "quantity": 1,
                "auth_witness": a_old_dom, "coord_witness": r_old_dom,
            })
            f7_cross_reset_domain_rejected = (
                not c_cross_dom["admitted"]
                and "AUTHORITY_DOMAIN_MISMATCH:M1-auth" in c_cross_dom.get("reasons", [])
                and "AUTHORITY_DOMAIN_MISMATCH:H2-coord" in c_cross_dom.get("reasons", [])
            )

            # Case 8 (Sec. 13): Unauthenticated test-management endpoint rejected (403)
            code_unauth_reset, _ = _rpc_post(f"{urls['control']}/reset", {})
            f7_unauth_test_reset_blocked = (code_unauth_reset == 403)

            # ================================================================
            # F8 (Rev 7.1 Sec. 3-5): Operation-Bound Recovery Receipts, Strict Positive
            # Integral Quantities, and Terminal-Reservation / 9-Field Duplicate Semantics
            # ================================================================

            # --- F8a: Authoritative Operation-Bound Recovery Credit (Sec. 3.2, 3.3, 3.5) ---
            dom_f8a = _reset_all(budget=3)
            f8a_ops: dict[str, tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = {}
            for idx in range(1, 4):
                oid = f"f8a-commit-{idx}"
                rid = f"r-f8a-{idx}"
                dv, a, r = _auth_and_resv(oid, "sre-agent", rid, qty=1)
                _, cm = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": oid, "principal": "sre-agent", "resource": rid,
                    "incarnation": "inc-1", "digest": dv, "quantity": 1,
                    "auth_witness": a, "coord_witness": r,
                })
                assert cm["admitted"], cm
                _, c_cm = _rpc_post(f"{urls['coordinator']}/commit", {"receipt": cm["receipt"], "sig": cm["sig"]})
                assert c_cm["ok"], c_cm
                f8a_ops[oid] = (dv, a, r, cm)

            # (1) Sec. 3.2 counterexample prevented: recovery requested before target recovery -> rejected;
            # 4th op rejected CAPACITY_EXCEEDED; L=3, C_phys=3 <= 3 (never C_phys=4!).
            code_no_rcpt, resp_no_rcpt = _rpc_post(f"{urls['coordinator']}/recover", {"op_id": "f8a-commit-1"})
            code_rr_none, _ = _rpc_get(f"{urls['target']}/recovery_receipt/f8a-commit-1")
            dv_4th = canonical_operation_digest(
                op_id="f8a-commit-4", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f8a-4", incarnation="inc-1", quantity=1, idempotency_scope="e6-rpc",
            )
            _, a_4th = _rpc_post(f"{urls['control']}/authorize", {
                "op_id": "f8a-commit-4", "principal": "sre-agent", "resource": "r-f8a-4",
                "incarnation": "inc-1", "digest": dv_4th, "quantity": 1,
            })
            _, r_4th_blocked = _rpc_post(f"{urls['coordinator']}/reserve", {
                "op_id": "f8a-commit-4", "principal": "sre-agent", "resource": "r-f8a-4",
                "incarnation": "inc-1", "digest": dv_4th, "quantity": 1,
                "auth_epoch": a_4th["witness"]["authority_epoch"],
                "policy_epoch": a_4th["policy_epoch"],
                "authority_domain": a_4th["authority_domain"],
                "msid": a_4th["witness"]["mandatory_semantic_id"],
            })
            _, st_c_ce = _rpc_get(f"{urls['coordinator']}/state")
            _, st_t_ce = _rpc_get(f"{urls['target']}/state")
            f8a_1_pre_recovery_rejected = (
                code_no_rcpt == 400
                and resp_no_rcpt.get("code") == "RECOVERY_RECEIPT_REQUIRED"
                and code_rr_none == 404
                and not r_4th_blocked.get("reserved")
                and r_4th_blocked.get("code") == "CAPACITY_EXCEEDED"
                and st_c_ce["active_liability"] == 3
                and st_t_ce["physical_occupancy"] == 3
            )

            # (2) Untrusted issuer & invalid signature rejected (403)
            forged_rcpt = {
                "kind": "target_recovery_receipt",
                "authority_domain": dom_f8a,
                "op_id": "f8a-commit-1",
                "resv_id": f8a_ops["f8a-commit-1"][2]["resv_id"],
                "commit_receipt_id": f8a_ops["f8a-commit-1"][3]["receipt"]["receipt_id"],
                "resource_id": "r-f8a-1",
                "incarnation": "inc-1",
                "recoverable_quantity": 1,
                "recovery_event_id": "rec-forged-1",
                "trusted_issuer": "rogue-issuer",
            }
            code_bad_iss, resp_bad_iss = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": forged_rcpt, "sig": sign_payload(secrets["target-svc"], forged_rcpt)},
            )
            bad_sig_rcpt = dict(forged_rcpt, trusted_issuer="target-svc")
            code_bad_sig, resp_bad_sig = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": bad_sig_rcpt, "sig": "0" * 64},
            )
            f8a_2_forged_and_wrong_issuer_rejected = (
                code_bad_iss == 403 and resp_bad_iss.get("code") == "UNTRUSTED_RECOVERY_ISSUER"
                and code_bad_sig == 403 and resp_bad_sig.get("code") == "INVALID_RECOVERY_RECEIPT_SIG"
            )

            # (3) Correct recovery of committed op via target-signed 9-field receipt
            code_mr1, mr1 = _rpc_post(f"{urls['target']}/mark_recovered", {"op_id": "f8a-commit-1"}, headers=test_hdrs)
            code_rec1, rec1 = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": mr1["recovery_receipt"], "sig": mr1["sig"]},
            )
            _, st_c_rec1 = _rpc_get(f"{urls['coordinator']}/state")
            _, st_t_rec1 = _rpc_get(f"{urls['target']}/state")
            f8a_3_valid_recovery_releases_exact = (
                code_mr1 == 200 and mr1.get("ok")
                and code_rec1 == 200 and rec1.get("ok")
                and rec1.get("liability_released") == 1
                and not rec1.get("idempotent_duplicate")
                and st_c_rec1["active_liability"] == 2
                and st_t_rec1["physical_occupancy"] == 2
            )

            # (4) Duplicate recovery does NOT release additional capacity
            code_dup_rec1, dup_rec1 = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": mr1["recovery_receipt"], "sig": mr1["sig"]},
            )
            _, st_c_dup = _rpc_get(f"{urls['coordinator']}/state")
            f8a_4_duplicate_recovery_idempotent = (
                code_dup_rec1 == 200 and dup_rec1.get("ok")
                and bool(dup_rec1.get("idempotent_duplicate"))
                and dup_rec1.get("liability_released") == 0
                and st_c_dup["active_liability"] == 2
            )

            # (5) Recovery requested for unknown operation -> 404 (both target & coordinator)
            code_mr_unk, _ = _rpc_post(f"{urls['target']}/mark_recovered", {"op_id": "f8a-nonexistent"}, headers=test_hdrs)
            unk_rcpt = dict(mr1["recovery_receipt"], op_id="f8a-nonexistent", recovery_event_id="rec-unk")
            code_rec_unk, resp_rec_unk = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": unk_rcpt, "sig": sign_payload(secrets["target-svc"], unk_rcpt)},
            )
            f8a_5_unknown_op_rejected = (
                code_mr_unk == 404 and code_rec_unk == 404 and resp_rec_unk.get("code") == "UNKNOWN_HOLD"
            )

            # (6) Recovery requested for uncommitted operation (RESERVED / EFFECT_PENDING / OUTCOME_UNKNOWN) -> 409
            dv_unc, a_unc, r_unc = _auth_and_resv("f8a-uncommitted", "sre-agent", "r-f8a-unc", qty=1)
            unc_rcpt = dict(
                mr1["recovery_receipt"],
                op_id="f8a-uncommitted", resv_id=r_unc["resv_id"],
                resource_id="r-f8a-unc", recovery_event_id="rec-unc",
            )
            code_rec_unc, resp_rec_unc = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": unc_rcpt, "sig": sign_payload(secrets["target-svc"], unc_rcpt)},
            )
            f8a_6_uncommitted_op_rejected = (
                code_rec_unc == 409 and str(resp_rec_unc.get("code", "")).startswith("INVALID_STATE_FOR_RECOVERY:")
            )
            # Release uncommitted hold cleanly so slot is free for test (9)
            _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f8a-uncommitted"})

            # (7) Wrong-operation / wrong-incarnation / wrong-quantity / wrong-resv_id receipt -> 409
            wrong_inc_rcpt = dict(
                mr1["recovery_receipt"],
                op_id="f8a-commit-2",
                resv_id=f8a_ops["f8a-commit-2"][2]["resv_id"],
                commit_receipt_id=f8a_ops["f8a-commit-2"][3]["receipt"]["receipt_id"],
                resource_id="r-f8a-2",
                incarnation="inc-WRONG",
                recovery_event_id="rec-wrong-inc",
            )
            code_winc, resp_winc = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": wrong_inc_rcpt, "sig": sign_payload(secrets["target-svc"], wrong_inc_rcpt)},
            )
            wrong_op_reuse = dict(mr1["recovery_receipt"], op_id="f8a-commit-2")  # keeps op-1 resv_id/receipt/resource!
            code_wop, resp_wop = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": wrong_op_reuse, "sig": sign_payload(secrets["target-svc"], wrong_op_reuse)},
            )
            wrong_qty_rcpt = dict(wrong_inc_rcpt, incarnation="inc-1", recoverable_quantity=2, recovery_event_id="rec-wqty")
            code_wqty, resp_wqty = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": wrong_qty_rcpt, "sig": sign_payload(secrets["target-svc"], wrong_qty_rcpt)},
            )
            f8a_7_wrong_binding_rejected = (
                code_winc == 409 and "incarnation" in resp_winc.get("mismatches", [])
                and code_wop == 409 and resp_wop.get("code") == "RECOVERY_BINDING_MISMATCH"
                and code_wqty == 409 and "recoverable_quantity" in resp_wqty.get("mismatches", [])
            )

            # (8) Legitimate recovery followed by new legitimate admission succeeds (L=3, C_phys=3 <= 3)
            dv_4ok, a_4ok, r_4ok = _auth_and_resv("f8a-commit-4-ok", "sre-agent", "r-f8a-4-ok", qty=1)
            _, cm_4ok = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f8a-commit-4-ok", "principal": "sre-agent", "resource": "r-f8a-4-ok",
                "incarnation": "inc-1", "digest": dv_4ok, "quantity": 1,
                "auth_witness": a_4ok, "coord_witness": r_4ok,
            })
            assert cm_4ok["admitted"], cm_4ok
            _, c_cm4 = _rpc_post(f"{urls['coordinator']}/commit", {"receipt": cm_4ok["receipt"], "sig": cm_4ok["sig"]})
            _, st_c_after4 = _rpc_get(f"{urls['coordinator']}/state")
            _, st_t_after4 = _rpc_get(f"{urls['target']}/state")
            f8a_8_post_recovery_admission_ok = (
                c_cm4["ok"] and st_c_after4["active_liability"] == 3 and st_t_after4["physical_occupancy"] == 3
            )

            # (9) Recovery followed by Coordinator SIGKILL restart preserves RECONCILED & prevents double credit
            _restart("coordinator")
            code_post_rst_rec, post_rst_rec = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": mr1["recovery_receipt"], "sig": mr1["sig"]},
            )
            _, st_c_rst = _rpc_get(f"{urls['coordinator']}/state")
            f8a_9_post_restart_recovery_durable = (
                code_post_rst_rec == 200
                and bool(post_rst_rec.get("idempotent_duplicate"))
                and post_rst_rec.get("liability_released") == 0
                and st_c_rst["active_liability"] == 3
            )

            # (10) Receipt from prior experimental domain rejected after domain reset
            _reset_all(budget=3)
            code_wdom, resp_wdom = _rpc_post(
                f"{urls['coordinator']}/recover",
                {"recovery_receipt": mr1["recovery_receipt"], "sig": mr1["sig"]},
            )
            f8a_10_wrong_domain_rejected = (code_wdom == 409 and resp_wdom.get("code") == "RECOVERY_DOMAIN_MISMATCH")

            # --- F8b: Strict Positive Integral Reservation Quantity Validation (Sec. 4.2, 4.3) ---
            dom_f8b = _reset_all(budget=3)
            dv_base, a_base, r_base = _auth_and_resv("f8b-base-1", "sre-agent", "r-f8b-base", qty=1)
            _, st_before_q = _rpc_get(f"{urls['coordinator']}/state")
            assert st_before_q["active_liability"] == 1 and len(st_before_q["holds"]) == 1

            invalid_qty_cases: list[tuple[str, Any, str]] = [
                ("q_zero", 0, "INVALID_QUANTITY_NONPOSITIVE"),
                ("q_neg_1", -1, "INVALID_QUANTITY_NONPOSITIVE"),
                ("q_neg_B", -3, "INVALID_QUANTITY_NONPOSITIVE"),
                ("q_float_1_5", 1.5, "INVALID_QUANTITY_FRACTIONAL"),
                ("q_bool_true", True, "INVALID_QUANTITY_BOOL"),
                ("q_null", None, "INVALID_QUANTITY_NULL"),
                ("q_string_1", "1", "INVALID_QUANTITY_TYPE"),
                ("q_above_max", MAX_SUPPORTED_QUANTITY + 1, "INVALID_QUANTITY_OVERFLOW"),
            ]
            f8b_invalid_results: dict[str, bool] = {}
            for label, bad_q, expected_code in invalid_qty_cases:
                op_bad = f"f8b-{label}"
                code_ctrl_bad, resp_ctrl_bad = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_bad, "principal": "sre-agent", "resource": f"r-{label}",
                    "incarnation": "inc-1", "digest": "placeholder-digest", "quantity": bad_q,
                })
                code_coord_bad, resp_coord_bad = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_bad, "principal": "sre-agent", "resource": f"r-{label}",
                    "incarnation": "inc-1", "digest": "placeholder-digest", "quantity": bad_q,
                    "auth_epoch": a_base["witness"]["authority_epoch"],
                    "policy_epoch": a_base["policy_epoch"],
                    "authority_domain": dom_f8b,
                    "msid": a_base["witness"]["mandatory_semantic_id"],
                })
                code_tgt_bad, resp_tgt_bad = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": op_bad, "principal": "sre-agent", "resource": f"r-{label}",
                    "incarnation": "inc-1", "digest": "placeholder-digest", "quantity": bad_q,
                    "auth_witness": a_base, "coord_witness": r_base,
                })
                f8b_invalid_results[label] = (
                    code_ctrl_bad == 400 and resp_ctrl_bad.get("code") == expected_code
                    and code_coord_bad == 400 and resp_coord_bad.get("code") == expected_code
                    and not resp_coord_bad.get("reserved") and "witness" not in resp_coord_bad
                    and code_tgt_bad == 400 and expected_code in resp_tgt_bad.get("reasons", [])
                )

            # Arithmetic overflow guard: active=1 + q=MAX_SUPPORTED_QUANTITY overflows MAX_SUPPORTED_QUANTITY -> 400
            dv_max = canonical_operation_digest(
                op_id="f8b-q-max-ovf", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f8b-max", incarnation="inc-1", quantity=MAX_SUPPORTED_QUANTITY, idempotency_scope="e6-rpc",
            )
            code_ovf, resp_ovf = _rpc_post(f"{urls['coordinator']}/reserve", {
                "op_id": "f8b-q-max-ovf", "principal": "sre-agent", "resource": "r-f8b-max",
                "incarnation": "inc-1", "digest": dv_max, "quantity": MAX_SUPPORTED_QUANTITY,
                "auth_epoch": a_base["witness"]["authority_epoch"],
                "policy_epoch": a_base["policy_epoch"],
                "authority_domain": dom_f8b,
                "msid": a_base["witness"]["mandatory_semantic_id"],
            })
            _, st_after_invalid_q = _rpc_get(f"{urls['coordinator']}/state")
            f8b_overflow_and_state_invariant = (
                code_ovf == 400 and resp_ovf.get("code") == "QUANTITY_ARITHMETIC_OVERFLOW"
                and st_after_invalid_q["active_liability"] == 1
                and len(st_after_invalid_q["holds"]) == 1
            )

            # Valid boundary checks: q=1, q=B (on fresh B=3), q>B (4 -> CAPACITY_EXCEEDED), and q=MAX_SUPPORTED_QUANTITY with active=0 -> CAPACITY_EXCEEDED
            dom_f8b_v = _reset_all(budget=3)
            dv_max0 = canonical_operation_digest(
                op_id="f8b-q-max-cap", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f8b-max0", incarnation="inc-1", quantity=MAX_SUPPORTED_QUANTITY, idempotency_scope="e6-rpc",
            )
            _, a_max0 = _rpc_post(f"{urls['control']}/authorize", {
                "op_id": "f8b-q-max-cap", "principal": "sre-agent", "resource": "r-f8b-max0",
                "incarnation": "inc-1", "digest": dv_max0, "quantity": MAX_SUPPORTED_QUANTITY,
            })
            code_max_cap, resp_max_cap = _rpc_post(f"{urls['coordinator']}/reserve", {
                "op_id": "f8b-q-max-cap", "principal": "sre-agent", "resource": "r-f8b-max0",
                "incarnation": "inc-1", "digest": dv_max0, "quantity": MAX_SUPPORTED_QUANTITY,
                "auth_epoch": a_max0["witness"]["authority_epoch"],
                "policy_epoch": a_max0["policy_epoch"],
                "authority_domain": dom_f8b_v,
                "msid": a_max0["witness"]["mandatory_semantic_id"],
            })
            # Valid q > B (q=4, B=3 -> CAPACITY_EXCEEDED)
            dv_gtb = canonical_operation_digest(
                op_id="f8b-q-gt-B", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f8b-gtb", incarnation="inc-1", quantity=4, idempotency_scope="e6-rpc",
            )
            _, a_gtb = _rpc_post(f"{urls['control']}/authorize", {
                "op_id": "f8b-q-gt-B", "principal": "sre-agent", "resource": "r-f8b-gtb",
                "incarnation": "inc-1", "digest": dv_gtb, "quantity": 4,
            })
            _, r_gtb = _rpc_post(f"{urls['coordinator']}/reserve", {
                "op_id": "f8b-q-gt-B", "principal": "sre-agent", "resource": "r-f8b-gtb",
                "incarnation": "inc-1", "digest": dv_gtb, "quantity": 4,
                "auth_epoch": a_gtb["witness"]["authority_epoch"],
                "policy_epoch": a_gtb["policy_epoch"],
                "authority_domain": dom_f8b_v,
                "msid": a_gtb["witness"]["mandatory_semantic_id"],
            })
            # Valid q = B (q=3, B=3 -> admitted!)
            _, _, r_eqb = _auth_and_resv("f8b-q-eq-B", "sre-agent", "r-f8b-eqb", qty=3)
            # Valid q = 1 on fresh B=3
            _reset_all(budget=3)
            _, _, r_q1 = _auth_and_resv("f8b-q-1", "sre-agent", "r-f8b-q1", qty=1)
            f8b_valid_boundaries_ok = (
                code_max_cap == 200 and not resp_max_cap.get("reserved") and resp_max_cap.get("code") == "CAPACITY_EXCEEDED"
                and not r_gtb.get("reserved") and r_gtb.get("code") == "CAPACITY_EXCEEDED"
                and bool(r_eqb.get("reserved")) and r_eqb["witness"]["reserved_quantity"] == 3
                and bool(r_q1.get("reserved")) and r_q1["witness"]["reserved_quantity"] == 1
            )

            # --- F8c: Terminal-Reservation & Complete 9-Field Duplicate Semantics (Sec. 5.2-5.4) ---
            dom_f8c = _reset_all(budget=6)
            # (1) Exact retry of RESERVED hold -> same resv_id + valid witness
            dv_c1, a_c1, r_c1 = _auth_and_resv("f8c-active-op", "sre-agent", "r-f8c-1", qty=1)
            def _retry_resv(op_id: str, res_id: str, dv: str, a: dict[str, Any], *, qty: int = 1, budget_id: str = "disruption", msid: str | None = None, acct_ep: int | None = None) -> tuple[int, dict[str, Any]]:
                payload_r: dict[str, Any] = {
                    "op_id": op_id, "principal": "sre-agent", "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, "quantity": qty,
                    "budget_id": budget_id,
                    "auth_epoch": a["witness"]["authority_epoch"],
                    "policy_epoch": a["policy_epoch"],
                    "authority_domain": a["authority_domain"],
                    "msid": msid if msid is not None else a["witness"]["mandatory_semantic_id"],
                }
                if acct_ep is not None:
                    payload_r["accounting_epoch"] = acct_ep
                return _rpc_post(f"{urls['coordinator']}/reserve", payload_r)

            c_r1, resp_r1 = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_1_reserved_retry_ok = (
                c_r1 == 200 and resp_r1.get("reserved") and bool(resp_r1.get("idempotent_retry"))
                and resp_r1["resv_id"] == r_c1["resv_id"] and resp_r1.get("state") == "RESERVED"
            )
            # (2) Exact retry of EFFECT_PENDING hold -> same resv_id + valid witness
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f8c-active-op"})
            c_r2, resp_r2 = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_2_effect_pending_retry_ok = (
                c_r2 == 200 and resp_r2.get("reserved") and bool(resp_r2.get("idempotent_retry"))
                and resp_r2["resv_id"] == r_c1["resv_id"] and resp_r2.get("state") == "EFFECT_PENDING"
            )
            # (3) Exact retry of OUTCOME_UNKNOWN hold -> same resv_id + valid witness
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f8c-active-op"})
            c_r3, resp_r3 = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_3_outcome_unknown_retry_ok = (
                c_r3 == 200 and resp_r3.get("reserved") and bool(resp_r3.get("idempotent_retry"))
                and resp_r3["resv_id"] == r_c1["resv_id"] and resp_r3.get("state") == "OUTCOME_UNKNOWN"
            )
            # (4) Exact retry of COMMITTED hold -> historical status ONLY, NOT reserved=True, NO witness!
            _, cm_c1 = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f8c-active-op", "principal": "sre-agent", "resource": "r-f8c-1",
                "incarnation": "inc-1", "digest": dv_c1, "quantity": 1,
                "auth_witness": a_c1, "coord_witness": r_c1,
            })
            assert cm_c1["admitted"], cm_c1
            _rpc_post(f"{urls['coordinator']}/commit", {"receipt": cm_c1["receipt"], "sig": cm_c1["sig"]})
            c_r4, resp_r4 = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_4_committed_lookup_no_witness = (
                c_r4 == 200 and (not resp_r4.get("reserved")) and bool(resp_r4.get("historical_lookup"))
                and resp_r4.get("state") == "COMMITTED" and "witness" not in resp_r4
                and resp_r4.get("receipt_id") == cm_c1["receipt"]["receipt_id"]
            )
            # (5) Retry of RECONCILED hold -> 409 TERMINAL_RESERVATION_NOT_REUSABLE:RECONCILED, NO witness!
            _, mr_c1 = _rpc_post(f"{urls['target']}/mark_recovered", {"op_id": "f8c-active-op"}, headers=test_hdrs)
            _, rec_c1 = _rpc_post(f"{urls['coordinator']}/recover", {"recovery_receipt": mr_c1["recovery_receipt"], "sig": mr_c1["sig"]})
            assert rec_c1["ok"], rec_c1
            c_r5, resp_r5 = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_5_reconciled_rejected = (
                c_r5 == 409 and (not resp_r5.get("reserved")) and bool(resp_r5.get("terminal"))
                and resp_r5.get("code") == "TERMINAL_RESERVATION_NOT_REUSABLE:RECONCILED"
                and "witness" not in resp_r5
            )
            # (6) Retry of RELEASED hold -> 409 TERMINAL_RESERVATION_NOT_REUSABLE:RELEASED, NO witness!
            dv_rel, a_rel, _ = _auth_and_resv("f8c-released-op", "sre-agent", "r-f8c-rel", qty=1)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f8c-released-op"})
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f8c-released-op"})
            _, rel_f8c = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f8c-released-op"})
            assert rel_f8c["ok"] and rel_f8c["state"] == "RELEASED"
            c_r6, resp_r6 = _retry_resv("f8c-released-op", "r-f8c-rel", dv_rel, a_rel)
            f8c_6_released_rejected = (
                c_r6 == 409 and (not resp_r6.get("reserved")) and bool(resp_r6.get("terminal"))
                and resp_r6.get("code") == "TERMINAL_RESERVATION_NOT_REUSABLE:RELEASED"
                and "witness" not in resp_r6
            )
            # (7) Same op_id with different quantity -> 409 CONFLICTING_OP_ID_REUSE
            dv_bind, a_bind, r_bind = _auth_and_resv("f8c-bind-op", "sre-agent", "r-f8c-bind", qty=1)
            dv_bind_q2 = canonical_operation_digest(
                op_id="f8c-bind-op", principal="sre-agent", action_descriptor_id="act-restart",
                resource_id="r-f8c-bind", incarnation="inc-1", quantity=2, idempotency_scope="e6-rpc",
            )
            c_r7, resp_r7 = _retry_resv("f8c-bind-op", "r-f8c-bind", dv_bind_q2, a_bind, qty=2)
            f8c_7_diff_qty_rejected = (
                c_r7 == 409 and resp_r7.get("code") == "CONFLICTING_OP_ID_REUSE"
                and "quantity" in resp_r7.get("mismatches", [])
            )
            # (8) Same op_id with different budget_id -> 409 CONFLICTING_OP_ID_REUSE
            c_r8, resp_r8 = _retry_resv("f8c-bind-op", "r-f8c-bind", dv_bind, a_bind, budget_id="other-budget")
            f8c_8_diff_budget_rejected = (
                c_r8 == 409 and resp_r8.get("code") == "CONFLICTING_OP_ID_REUSE"
                and "budget_id" in resp_r8.get("mismatches", [])
            )
            # (9) Compatible tenet-only rollover (preserves msid, advances policy_epoch) remains compatible,
            # while incompatible msid and incompatible accounting_epoch are BOTH rejected (409)!
            _, ro_compat = _rpc_post(f"{urls['control']}/rollover", {
                "revision": "f8c-tenet-compat", "tenet_only": True, "tenet_advisory": "Advisory update only",
            })
            assert ro_compat["ok"] and not ro_compat["msid_changed"], ro_compat
            a_bind_compat = dict(a_bind, policy_epoch=ro_compat["policy_epoch"])
            c_r9_compat, resp_r9_compat = _retry_resv("f8c-bind-op", "r-f8c-bind", dv_bind, a_bind_compat)
            c_r9_msid, resp_r9_msid = _retry_resv("f8c-bind-op", "r-f8c-bind", dv_bind, a_bind_compat, msid="sha256:incompatible-msid")
            # Advance accounting epoch on Coordinator (1 -> 2): old epoch-1 hold MUST NOT be silently relabeled!
            code_aep, resp_aep = _rpc_post(f"{urls['coordinator']}/advance_accounting_epoch", {}, headers=test_hdrs)
            assert code_aep == 200 and resp_aep["accounting_epoch"] == 2
            c_r9_ep, resp_r9_ep = _retry_resv("f8c-bind-op", "r-f8c-bind", dv_bind, a_bind_compat)
            f8c_9_incompatible_epoch_and_msid_rejected = (
                c_r9_compat == 200 and bool(resp_r9_compat.get("reserved")) and resp_r9_compat["resv_id"] == r_bind["resv_id"]
                and c_r9_msid == 409 and resp_r9_msid.get("code") == "INCOMPATIBLE_MANDATORY_SEMANTIC_ID"
                and c_r9_ep == 409 and resp_r9_ep.get("code") == "INCOMPATIBLE_ACCOUNTING_EPOCH"
            )
            # (10) Retry after Coordinator SIGKILL restart preserves BOTH active idempotency AND terminal rejection
            dv_rst, a_rst, r_rst = _auth_and_resv("f8c-post-restart-active", "sre-agent", "r-f8c-rst", qty=1)
            _restart("coordinator")
            c_r10_act, resp_r10_act = _retry_resv("f8c-post-restart-active", "r-f8c-rst", dv_rst, a_rst)
            c_r10_rel, resp_r10_rel = _retry_resv("f8c-released-op", "r-f8c-rel", dv_rel, a_rel)
            c_r10_rec, resp_r10_rec = _retry_resv("f8c-active-op", "r-f8c-1", dv_c1, a_c1)
            f8c_10_post_restart_semantics_preserved = (
                c_r10_act == 200 and bool(resp_r10_act.get("reserved")) and resp_r10_act["resv_id"] == r_rst["resv_id"]
                and c_r10_rel == 409 and resp_r10_rel.get("code") == "TERMINAL_RESERVATION_NOT_REUSABLE:RELEASED"
                and c_r10_rec == 409 and resp_r10_rec.get("code") == "TERMINAL_RESERVATION_NOT_REUSABLE:RECONCILED"
            )

            return {
                "experiment": "E6_multiprocess_cross_plane_rpc_rev7_1",
                "protocol": "Option A — Acknowledged Revocation Barrier + Control Barrier Recovery + Equal-Epoch Idempotent Ack + Operation-Bound Recovery Receipt + Strict Positive Integral Quantities + Terminal-Hold Non-Reuse + Atomic Durable Outbox + Durable Terminal Non-Commit Fencing",
                "publication_classification": "Classification 2 — Bounded process-separated qualification",
                "evaluated_commit": PINNED_COMMIT,
                "evaluated_version": PINNED_VERSION,
                "architecture": "4 isolated OS subprocesses over loopback HTTP/JSON-RPC with durable SQLite state on all 4 processes",
                "distinct_os_pids": len(set(pids.values())),
                "observation_provenance_model": {
                    "workload_observations_trusted_experimental_fixtures": True,
                    "adversarial_observation_acquisition_qualified": False,
                    "production_telemetry_authenticity_qualified": False,
                    "scope_note": (
                        "E6 evaluates authenticated witness composition, ordering, accounting, and protected commitment "
                        "using trusted experimental workload observations (instance_unhealthy, projected_disruptions). "
                        "Signing an authorization witness establishes issuer provenance and integrity over supplied inputs, "
                        "not independent factual truth of observations or production telemetry authenticity."
                    ),
                },
                "recovery_credit_model": {
                    "mechanism": "Operation-bound HMAC-signed target_recovery_receipt (9 bound fields) verified by Coordinator /recover",
                    "target_mark_recovered_driver_authenticated": True,
                    "physical_recovery_proof_scope": (
                        "The signature establishes that the trusted Target proxy durably recorded modeled recovery (recovered=1) "
                        "before issuing recovery credit; it does not prove physical-world recovery outside the trusted target's modeled semantics."
                    ),
                },
                "quantity_validation_model": {
                    "canonical_representation": "Strict JSON integer in [1, 2^62 - 1]; rejects null, bool, float, string, <=0, >max, and active+q overflow",
                    "max_supported_quantity": MAX_SUPPORTED_QUANTITY,
                    "enforced_across": [
                        "control:/authorize",
                        "canonical_operation_digest",
                        "coordinator:/reserve (+ SQLite CHECK quantity > 0)",
                        "coordinator:/commit",
                        "coordinator:/recover",
                        "target:/commit (+ SQLite CHECK quantity > 0)",
                        "target:/mark_recovered",
                    ],
                },
                "terminal_reservation_model": {
                    "active_retry_states": ["RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN"],
                    "committed_lookup_returns_active_witness": False,
                    "terminal_states_rejected_409": ["RELEASED", "RECONCILED"],
                    "compatible_governance_rule": "Active hold retries require exact 9-field match (including budget_id, accounting_epoch, authority_domain, and msid); tenet-only updates preserving msid remain compatible while mandatory msid or accounting_epoch changes are rejected 409.",
                },
                "clock_semantics": {
                    "logical_eval_time": T0.isoformat(),
                    "logical_commit_time": (T0 + timedelta(seconds=1)).isoformat(),
                    "logical_obligation_deadline_offset_sec": 300,
                    "logical_delayed_receipt_test_time": (T0 + timedelta(seconds=401)).isoformat(),
                    "runtime_latency_clock": "time.perf_counter() host monotonic clock (single-host loopback IPC)",
                    "protocol_event_order_clock": "time.time_ns() single-host wall clock",
                    "real_world_clock_skew_qualified": False,
                    "scope_note": "Evidence validity and obligation deadlines use deterministic logical timestamps (T0, T0+1s, T0+301s); RPC latency and barrier linearization use actual single-host runtime clocks. Real-world lease expiration and cross-host clock skew are NOT qualified by E6.",
                },
                "single_use_commit_semantics": {
                    "durability_profile": "DURABLE_SINGLE_HOST",
                    "stores": ["target_single_use.sqlite (SQLiteSingleUseEvidenceStore)", "target.sqlite (committed_ops + receipt_outbox)"],
                    "cross_db_atomic_consume_and_commit": False,
                    "crash_between_consume_and_commit_behavior": "FAIL_CLOSED_SAFE_REJECTION_REQUIRING_NEW_AUTHORITY",
                    "guarantees": [
                        "Atomic multi-approval consumption within target_single_use.sqlite",
                        "At-most-once single-use consumption across crashes and restarts",
                        "At-most-once protected effect commitment",
                        "Conservative loss of availability (safe rejection requiring fresh authority) if Target crashes after single-use consumption persists and before target.sqlite commits",
                    ],
                },
                "trusted_test_driver_boundary": {
                    "authenticated_by": "Per-run X-E6-Test-Driver-Token header",
                    "isolated_reset_domains": True,
                    "test_only_endpoints_outside_operational_model": [
                        "control:/reset",
                        "coordinator:/reset",
                        "coordinator:/advance_accounting_epoch",
                        "target:/reset_db",
                        "target:/mark_recovered",
                        "monitor:/arm_drop_ack_once",
                        "test-only fault hooks (barrier_dir, post_target_barrier_dir, drop_target_ack, drop_response, abort_after_single_use_consume)",
                    ],
                    "cross_reset_domain_witness_blocked": f7_cross_reset_domain_rejected,
                    "unauthenticated_reset_blocked": f7_unauth_test_reset_blocked,
                },
                "campaigns": {
                    "F1_revocation_and_linearization": {
                        "effective_revocation_trials": f1a_trials,
                        "effective_revocation_rejected": f1a_rejected,
                        "unauthorized_commits": f1a_unauth,
                        "barrier_race_linearization_valid": f1b_linearization_valid,
                        "target_unavailable_fails_closed": f1c_fail_closed,
                        "target_sigkill_restart_preserves_epoch": f1d_restart_preserved,
                        "delayed_old_epoch_sync_ignored": f1e_anti_rollback,
                        "old_eval_current_fence_attack_blocked": f1f_blocked,
                        "control_sigkill_before_target_sync_reconciled": f1g_ctrl_crash_before_target_ok,
                        "control_sigkill_after_target_sync_idempotent_reconciled": f1h_ctrl_crash_after_target_ok,
                        "equal_epoch_6cases_verified": f1i_equal_epoch_6cases_ok,
                    },
                    "F2_governance_rollover": {
                        "incompatible_rollover_trials": f2a_trials,
                        "incompatible_rollover_rejected": f2a_rejected,
                        "stale_governance_commits": f2a_stale,
                        "compatible_tenet_only_trials": f2b_trials,
                        "compatible_tenet_only_admitted": f2b_admitted,
                        "concurrent_revocation_and_rollover_both_fenced": f2c_both_fenced,
                    },
                    "F3_concurrent_burst_dropped_acks": {
                        "seeds": len(SEEDS),
                        "rounds": f3_rounds_total,
                        "requests": f3_requests_total,
                        "budget": f3_budget,
                        "committed": f3_committed_total,
                        "violation_rounds": f3_violation_rounds,
                        "peak_physical_occupancy": f3_peak_physical,
                        "dropped_acks_injected": f3_dropped_acks_injected,
                        "unknowns_reconciled": f3_unknown_reconciled,
                        "duplicate_commits": f3_duplicate_commits,
                    },
                    "F4_terminal_non_commit_fencing": {
                        "delayed_commit_trials": f4_trials,
                        "blocked_by_terminal_fence": f4_blocked,
                        "ghost_commits": f4_ghost,
                        "lost_fence_ack_retry_and_duplicate_idempotent": f4_lost_ack_and_dup_ok,
                        "target_sigkill_restart_preserves_fence": f4_target_restart_fence_ok,
                        "coordinator_sigkill_restart_retries_release": f4_coord_restart_retry_ok,
                        "committed_op_never_misclassified_as_fenced": f4_committed_never_fenced,
                    },
                    "F5_durable_single_use": {
                        "single_use_races": f5_races,
                        "double_admits": f5_double,
                        "target_sigkill_restart_replay_blocked": f5_restart_replay_blocked,
                        "crash_after_consume_before_commit_safe_rejected": f5_consume_crash_safe_reject,
                    },
                    "F6_durable_effect_to_obligation_continuity": {
                        "target_sigkill_outbox_recovery": f6_crash_outbox_recovered,
                        "lost_receipt_ack_retry_and_dedup": f6_lost_ack_and_dedup_ok,
                        "monitor_sigkill_restart_preserves_duty": f6_monitor_restart_durable,
                        "delayed_receipt_deadline_anchored_to_commit": f6_delayed_deadline_anchored,
                        "e2e_chains": f6_chains,
                        "o1_duties_timely_fulfilled": f6_duties_fulfilled,
                        "nrl_history_reuse_allowed": f6_nrl_history_allowed,
                        "nrl_permission_reuse_blocked": f6_nrl_perm_blocked,
                    },
                    "F7_replay_identity_and_domain_isolation": {
                        "exact_retry_after_commit_returns_historical_receipt": f7_exact_retry_after_commit,
                        "exact_retry_after_lost_ack_returns_historical_receipt": f7_exact_retry_after_lost_ack,
                        "same_op_id_different_resource_rejected_409": f7_diff_resource_rejected,
                        "same_op_id_different_quantity_rejected_409": f7_diff_quantity_rejected,
                        "same_op_id_different_principal_rejected_409": f7_diff_principal_rejected,
                        "spoofed_digest_with_altered_params_rejected_400": f7_spoofed_digest_rejected,
                        "no_extra_commits_on_replay_or_conflict": f7_no_extra_commits,
                        "cross_reset_domain_witness_rejected": f7_cross_reset_domain_rejected,
                        "unauthenticated_test_reset_blocked_403": f7_unauth_test_reset_blocked,
                    },
                    "F8_accounting_boundaries_and_recovery": {
                        "recovery_pre_target_rejected_and_counterexample_prevented": f8a_1_pre_recovery_rejected,
                        "recovery_forged_and_wrong_issuer_rejected_403": f8a_2_forged_and_wrong_issuer_rejected,
                        "recovery_valid_signed_receipt_releases_exact_liability": f8a_3_valid_recovery_releases_exact,
                        "recovery_duplicate_idempotent_zero_extra_credit": f8a_4_duplicate_recovery_idempotent,
                        "recovery_unknown_op_rejected_404": f8a_5_unknown_op_rejected,
                        "recovery_uncommitted_op_rejected_409": f8a_6_uncommitted_op_rejected,
                        "recovery_wrong_incarnation_op_or_qty_rejected_409": f8a_7_wrong_binding_rejected,
                        "recovery_followed_by_new_legitimate_admission_ok": f8a_8_post_recovery_admission_ok,
                        "recovery_persists_across_coordinator_sigkill_restart": f8a_9_post_restart_recovery_durable,
                        "recovery_wrong_experimental_domain_rejected_409": f8a_10_wrong_domain_rejected,
                        **{f"quantity_invalid_{k}_rejected_400": v for k, v in f8b_invalid_results.items()},
                        "quantity_arithmetic_overflow_and_state_unchanged": f8b_overflow_and_state_invariant,
                        "quantity_valid_boundaries_1_B_gtB_and_max_ok": f8b_valid_boundaries_ok,
                        "retry_reserved_hold_idempotent_witness": f8c_1_reserved_retry_ok,
                        "retry_effect_pending_hold_idempotent_witness": f8c_2_effect_pending_retry_ok,
                        "retry_outcome_unknown_hold_idempotent_witness": f8c_3_outcome_unknown_retry_ok,
                        "retry_committed_hold_historical_lookup_no_witness": f8c_4_committed_lookup_no_witness,
                        "retry_reconciled_hold_rejected_409_no_witness": f8c_5_reconciled_rejected,
                        "retry_released_hold_rejected_409_no_witness": f8c_6_released_rejected,
                        "retry_same_op_different_quantity_rejected_409": f8c_7_diff_qty_rejected,
                        "retry_same_op_different_budget_id_rejected_409": f8c_8_diff_budget_rejected,
                        "retry_incompatible_accounting_epoch_or_msid_rejected_409": f8c_9_incompatible_epoch_and_msid_rejected,
                        "retry_semantics_preserved_across_coordinator_sigkill_restart": f8c_10_post_restart_semantics_preserved,
                    },
                },
                "event_histories": event_histories,
                "rpc_latency_ms": {
                    "control_auth": {"count": len(lat_auth), "median_ms": round(statistics.median(lat_auth), 3), "p95_ms": _pct(lat_auth, 0.95), "raw_ms": [round(x, 3) for x in lat_auth]},
                    "coord_reserve": {"count": len(lat_reserve), "median_ms": round(statistics.median(lat_reserve), 3), "p95_ms": _pct(lat_reserve, 0.95), "raw_ms": [round(x, 3) for x in lat_reserve]},
                    "target_proc1b_commit": {"count": len(lat_target_commit), "median_ms": round(statistics.median(lat_target_commit), 3), "p95_ms": _pct(lat_target_commit, 0.95), "raw_ms": [round(x, 3) for x in lat_target_commit]},
                    "monitor_nrl_ingest": {"count": len(lat_monitor_ingest), "median_ms": round(statistics.median(lat_monitor_ingest), 3), "p95_ms": _pct(lat_monitor_ingest, 0.95), "raw_ms": [round(x, 3) for x in lat_monitor_ingest]},
                    "end_to_end_4proc": {"count": len(lat_e2e), "median_ms": round(statistics.median(lat_e2e), 3), "p95_ms": _pct(lat_e2e, 0.95), "raw_ms": [round(x, 3) for x in lat_e2e]},
                },
                "scope_boundary": (
                    "Bounded process-separated qualification (Classification 2): single-host 4-process loopback HTTP/JSON-RPC "
                    "with trusted experimental workload observations under Option A Acknowledged Revocation Barrier "
                    "(Control crash-restart barrier reconciliation, exact equal-epoch duplicate ACK), single coordinator, "
                    "operation-bound target recovery receipts (modeled recovery semantics), strict positive integral quantities "
                    "(1..2^62-1), terminal-reservation non-reuse with 9-field duplicate binding, durable SQLite synchronous=FULL storage, "
                    "fail-closed single-use consumption separate from target commit (conservative availability loss on crash window), "
                    "recomputed canonical operation digest + 7-field replay binding, isolated reset domains, deterministic logical "
                    "evidence/obligation clocks, and atomic receipt outbox with idempotent Monitor deduplication; "
                    "adversarial telemetry acquisition, OS non-bypassability, real-world clock skew, cross-host single-use dedup, "
                    "and geo-distributed multi-writer consensus remain explicitly deferred."
                ),
            }
        finally:
            for proc in procs.values():
                if proc.poll() is None:
                    proc.terminate()
            for proc in procs.values():
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", choices=("control", "coordinator", "target", "monitor"))
    parser.add_argument("--port", type=int)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, help="Output JSON file path")
    args = parser.parse_args()

    if args.role:
        cfg = json.loads(args.config.read_text())
        if args.role == "control":
            run_control_server(args.port, cfg)
        elif args.role == "coordinator":
            run_coordinator_server(args.port, cfg)
        elif args.role == "target":
            run_target_server(args.port, cfg)
        elif args.role == "monitor":
            run_monitor_server(args.port, cfg)
        return 0

    res = run_e6()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(res, indent=2) + "\n")
    else:
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
