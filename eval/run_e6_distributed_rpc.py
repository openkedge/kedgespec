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


def _rpc_post(url: str, body: dict[str, Any], timeout: float = 10.0) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=True).encode("utf-8")
    req = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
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
                msid TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS auth_epochs (
                principal TEXT PRIMARY KEY,
                epoch INTEGER NOT NULL,
                revoked_json TEXT NOT NULL,
                disabled INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS revocation_log (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                principal TEXT NOT NULL,
                old_epoch INTEGER NOT NULL,
                new_epoch INTEGER NOT NULL,
                status TEXT NOT NULL,
                ts_ns INTEGER NOT NULL
            );
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO gov_state VALUES (1, 'e6-gov-v1', 5, 1, ?)", (init_msid,)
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

    # Reload persisted governance on startup
    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.row_factory = sqlite3.Row
        g = db.execute("SELECT * FROM gov_state WHERE singleton=1").fetchone()
        cedar_holder = {"cedar": _compile_rev(g["revision"], g["max_disruption"])[0]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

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
                    "policy_epoch": g["policy_epoch"], "msid": g["msid"], "revision": g["revision"],
                })
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/authorize":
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
                        Observation("o2", "projected_disruptions", int(body.get("projected_disruptions", 1)), T0, resource=body["resource"], source="coord"),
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
                        authority_domain="e6-prod",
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
                self._send(200, {"authorized": True, "witness": wdict, "policy_epoch": policy_ep, "sig": sig})
                return

            if self.path == "/revoke":
                principal = body["principal"]
                barrier_dir = body.get("barrier_dir")
                with lock:
                    c = _tx()
                    try:
                        arow = c.execute("SELECT * FROM auth_epochs WHERE principal=?", (principal,)).fetchone()
                        old_ep = int(arow["epoch"])
                        new_ep = old_ep + 1
                        rev_list = sorted(set(json.loads(arow["revoked_json"]) + [old_ep]))
                        disabled = 1 if body.get("disable_principal", False) else int(arow["disabled"])
                        c.execute(
                            "UPDATE auth_epochs SET epoch=?, revoked_json=?, disabled=? WHERE principal=?",
                            (new_ep, json.dumps(rev_list), disabled, principal),
                        )
                        ts_accept = time.time_ns()
                        cur = c.execute(
                            "INSERT INTO revocation_log(principal, old_epoch, new_epoch, status, ts_ns) VALUES (?,?,?,'BARRIER_PENDING',?)",
                            (principal, old_ep, new_ep, ts_accept),
                        )
                        log_seq = cur.lastrowid
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    sync_payload = {
                        "kind": "auth_epoch_update",
                        "principal": principal,
                        "new_auth_epoch": new_ep,
                        "revoked_epoch": old_ep,
                    }
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)

                # Deterministic synchronization barrier for Section 15 race testing (no flaky sleep!)
                if barrier_dir:
                    bpath = Path(barrier_dir)
                    (bpath / "revoke_accepted.flag").write_text(json.dumps({"ts_ns": ts_accept, "new_epoch": new_ep}))
                    deadline = time.perf_counter() + 10.0
                    while not (bpath / "release_barrier.flag").exists() and time.perf_counter() < deadline:
                        time.sleep(0.005)

                # Option A: Acknowledged revocation barrier — target MUST durably install fence!
                try:
                    code, resp = _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig}, timeout=3.0)
                    barrier_ok = (code == 200 and bool(resp.get("barrier_acked")))
                except (URLError, OSError, Exception) as exc:
                    barrier_ok = False
                    resp = {"error": str(exc)}

                ts_done = time.time_ns()
                with lock:
                    c = _tx()
                    try:
                        c.execute(
                            "UPDATE revocation_log SET status=?, ts_ns=? WHERE seq=?",
                            ("EFFECTIVE" if barrier_ok else "BARRIER_INCOMPLETE", ts_done, log_seq),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()

                if not barrier_ok:
                    self._send(503, {
                        "ok": False,
                        "effective": False,
                        "status": "REVOCATION_BARRIER_INCOMPLETE",
                        "principal": principal,
                        "new_auth_epoch": new_ep,
                        "revoked_epoch": old_ep,
                        "accepted_ts_ns": ts_accept,
                        "detail": resp,
                    })
                    return

                self._send(200, {
                    "ok": True,
                    "effective": True,
                    "status": "EFFECTIVE",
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
                new_cedar, new_msid = _compile_rev("e6-gov-v1", 5)
                with lock:
                    c = _tx()
                    try:
                        c.execute(
                            "UPDATE gov_state SET revision='e6-gov-v1', max_disruption=5, policy_epoch=1, msid=? WHERE singleton=1",
                            (new_msid,),
                        )
                        for p in PRINCIPALS:
                            c.execute("UPDATE auth_epochs SET epoch=1, revoked_json='[]', disabled=0 WHERE principal=?", (p,))
                        c.execute("DELETE FROM revocation_log")
                        c.execute("COMMIT")
                    finally:
                        c.close()
                    cedar_holder["cedar"] = new_cedar
                    sync_payload = {"kind": "reset", "policy_epoch": 1, "msid": new_msid}
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig}, timeout=3.0)
                self._send(200, {"ok": True, "policy_epoch": 1, "msid": new_msid})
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
    target_url = cfg["urls"]["target"]
    issuer_keys = {k: bytes.fromhex(v) for k, v in secrets.items()}
    signer = TrustedWitnessVerifier(issuer_keys)
    db_lock = threading.Lock()

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL);
            INSERT OR IGNORE INTO meta VALUES ('budget', 3), ('fence_seq', 0), ('accounting_epoch', 1);
            CREATE TABLE IF NOT EXISTS holds (
                op_id TEXT PRIMARY KEY,
                resv_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                principal TEXT NOT NULL,
                auth_epoch INTEGER NOT NULL,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
                budget_id TEXT NOT NULL,
                accounting_epoch INTEGER NOT NULL,
                quantity INTEGER NOT NULL,
                policy_epoch INTEGER NOT NULL,
                msid TEXT NOT NULL,
                fence_seq INTEGER NOT NULL,
                state TEXT NOT NULL,
                receipt_id TEXT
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
                        rows = [dict(r) for r in c.execute("SELECT * FROM holds")]
                        active = sum(
                            r["quantity"] for r in rows
                            if r["state"] in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN", "COMMITTED")
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"budget": budget, "accounting_epoch": acct_ep, "active_liability": active, "holds": rows})
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/reset":
                budget = int(body.get("budget", 3))
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("DELETE FROM holds")
                        c.execute("UPDATE meta SET v=? WHERE k='budget'", (budget,))
                        c.execute("UPDATE meta SET v=1 WHERE k='accounting_epoch'")
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "budget": budget})
                return

            if self.path == "/reserve":
                op_id = body["op_id"]
                qty = int(body["quantity"])
                budget_id = body.get("budget_id", "disruption")
                with db_lock:
                    c = _tx()
                    try:
                        acct_ep = int(c.execute("SELECT v FROM meta WHERE k='accounting_epoch'").fetchone()[0])
                        existing = c.execute("SELECT * FROM holds WHERE op_id=?", (op_id,)).fetchone()
                        if existing is not None:
                            same = (
                                existing["digest"] == body["digest"]
                                and existing["principal"] == body["principal"]
                                and existing["resource_id"] == body["resource"]
                                and existing["incarnation"] == body["incarnation"]
                                and int(existing["quantity"]) == qty
                            )
                            c.execute("COMMIT")
                            if not same:
                                self._send(409, {"reserved": False, "code": "CONFLICTING_OP_ID_REUSE"})
                                return
                            resv_id = existing["resv_id"]
                            fence_seq = int(existing["fence_seq"])
                        else:
                            budget = c.execute("SELECT v FROM meta WHERE k='budget'").fetchone()[0]
                            active = c.execute(
                                "SELECT COALESCE(SUM(quantity), 0) FROM holds "
                                "WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                            ).fetchone()[0]
                            if active + qty > budget:
                                c.execute("ROLLBACK")
                                self._send(200, {"reserved": False, "code": "CAPACITY_EXCEEDED", "active": active, "budget": budget})
                                return
                            fence_seq = c.execute("SELECT v FROM meta WHERE k='fence_seq'").fetchone()[0] + 1
                            c.execute("UPDATE meta SET v=? WHERE k='fence_seq'", (fence_seq,))
                            resv_id = f"resv-{fence_seq}-{op_id}"
                            c.execute(
                                """INSERT INTO holds(op_id, resv_id, digest, principal, auth_epoch,
                                   resource_id, incarnation, budget_id, accounting_epoch, quantity,
                                   policy_epoch, msid, fence_seq, state)
                                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,'RESERVED')""",
                                (
                                    op_id, resv_id, body["digest"], body["principal"], int(body["auth_epoch"]),
                                    body["resource"], body["incarnation"], budget_id, acct_ep, qty,
                                    int(body["policy_epoch"]), body["msid"], fence_seq,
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
                    mandatory_semantic_id=body["msid"],
                    action_descriptor_id="act-restart",
                    action_descriptor_version="1.0",
                    operation_content_digest=body["digest"],
                    unique_operation_id=op_id,
                    idempotency_scope="e6-rpc",
                    resource_id=body["resource"],
                    resource_incarnation=body["incarnation"],
                    principal=body["principal"],
                    delegated_authority_id="M1-del",
                    authority_domain="e6-prod",
                    provider_id="coord-daemon",
                    provider_version=PINNED_VERSION,
                    authority_epoch=int(body["auth_epoch"]),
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
                    budget_id=budget_id,
                    accounting_epoch=acct_ep,
                    reserved_quantity=qty,
                    evidence_reusability="REUSABLE",
                )
                sig = signer.sign_claim(claim)
                self._send(200, {
                    "reserved": True, "resv_id": resv_id, "fence_seq": fence_seq,
                    "accounting_epoch": acct_ep, "witness": _claim_to_dict(claim), "sig": sig,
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
                        if int(rcpt["quantity"]) > int(row["quantity"]):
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
                op_id = body["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("UPDATE holds SET state='RECONCILED' WHERE op_id=? AND state='COMMITTED'", (op_id,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "state": "RECONCILED"})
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
                msid TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS principal_epochs (
                principal TEXT PRIMARY KEY,
                auth_epoch INTEGER NOT NULL,
                revoked_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS committed_ops (
                op_id TEXT PRIMARY KEY,
                receipt_id TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                recovered INTEGER NOT NULL DEFAULT 0,
                commit_ts_ns INTEGER NOT NULL,
                receipt_json TEXT NOT NULL,
                receipt_sig TEXT NOT NULL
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
            "INSERT OR IGNORE INTO epoch_meta VALUES (1, 1, ?)", (cfg["initial_msid"],)
        )
        for p in PRINCIPALS:
            db.execute("INSERT OR IGNORE INTO principal_epochs VALUES (?, 1, '[]')", (p,))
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
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/sync_epoch":
                payload = body["payload"]
                if not verify_payload(secrets["control-svc"], payload, body["sig"]):
                    self._send(403, {"ok": False, "barrier_acked": False, "code": "BAD_SYNC_SIG"})
                    return
                ts_fence = time.time_ns()
                with db_lock:
                    c = _tx()
                    try:
                        kind = payload["kind"]
                        if kind == "auth_epoch_update":
                            p = payload["principal"]
                            new_ep = int(payload["new_auth_epoch"])
                            rev_ep = int(payload["revoked_epoch"])
                            cur = c.execute("SELECT * FROM principal_epochs WHERE principal=?", (p,)).fetchone()
                            cur_ep = int(cur["auth_epoch"])
                            # Strict monotonic guard: delayed older epoch message MUST NOT roll back!
                            if new_ep <= cur_ep:
                                c.execute("COMMIT")
                                self._send(200, {
                                    "ok": True,
                                    "barrier_acked": False,
                                    "code": "STALE_EPOCH_SYNC_IGNORED",
                                    "current_epoch": cur_ep,
                                })
                                return
                            rev_list = sorted(set(json.loads(cur["revoked_json"]) + [rev_ep]))
                            c.execute(
                                "UPDATE principal_epochs SET auth_epoch=?, revoked_json=? WHERE principal=?",
                                (new_ep, json.dumps(rev_list), p),
                            )
                        elif kind == "policy_rollover":
                            new_pe = int(payload["policy_epoch"])
                            cur = c.execute("SELECT * FROM epoch_meta WHERE singleton=1").fetchone()
                            if new_pe < int(cur["policy_epoch"]):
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
                            c.execute(
                                "UPDATE epoch_meta SET policy_epoch=?, msid=? WHERE singleton=1",
                                (int(payload["policy_epoch"]), payload["msid"]),
                            )
                            for p in PRINCIPALS:
                                c.execute(
                                    "UPDATE principal_epochs SET auth_epoch=1, revoked_json='[]' WHERE principal=?",
                                    (p,),
                                )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "barrier_acked": True, "fence_ts_ns": ts_fence})
                return

            if self.path == "/reset_db":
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
                op_id = body["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("UPDATE committed_ops SET recovered=1 WHERE op_id=?", (op_id,))
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True})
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
                resource = body["resource"]
                incarnation = body["incarnation"]
                digest_val = body["digest"]
                qty = int(body["quantity"])
                budget_id = body.get("budget_id", "disruption")
                acct_ep = int(body.get("accounting_epoch", 1))
                drop_response = bool(body.get("drop_response", False))
                fenced_epoch_override = body.get("fenced_epoch_override")
                auth_env = body["auth_witness"]
                coord_env = body["coord_witness"]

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
                    self._send(200, {"admitted": False, "reasons": [exc.code]})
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
                            self._send(200, {"admitted": False, "reasons": ["OPERATION_TERMINALLY_FENCED"]})
                            return

                        # 2. Idempotent duplicate commit check
                        existing = c.execute(
                            "SELECT receipt_json, receipt_sig, commit_ts_ns FROM committed_ops WHERE op_id=?", (op_id,)
                        ).fetchone()
                        if existing is not None:
                            c.execute("COMMIT")
                            self._send(200, {
                                "admitted": True,
                                "idempotent_replay": True,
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
                        cur_auth_ep = int(pe["auth_epoch"])
                        cur_revoked = set(json.loads(pe["revoked_json"]))

                        # Layer 3: Strict fail-closed native Procedure 1b admission (0.8.0a4)
                        res = admit_verified_witnesses(
                            required_clause_rules,
                            [vw_auth, vw_coord],
                            commit_op_id=op_id,
                            commit_action_descriptor_id="act-restart",
                            commit_action_descriptor_version="1.0",
                            commit_content_digest=digest_val,
                            commit_idempotency_scope="e6-rpc",
                            commit_principal=principal,
                            commit_delegated_authority_id="M1-del",
                            commit_authority_domain="e6-prod",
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
                                "reasons": list(res.reasons),
                                "observed_auth_epoch": cur_auth_ep,
                            })
                            return

                        # 4. Atomic target commit + durable receipt + durable receipt_outbox!
                        commit_ts_ns = time.time_ns()
                        rcpt = {
                            "receipt_id": f"rcpt-{op_id}",
                            "op_id": op_id,
                            "principal": principal,
                            "resource": resource,
                            "incarnation": incarnation,
                            "quantity": qty,
                            "policy_epoch": cur_policy_ep,
                            "auth_epoch": cur_auth_ep,
                            "msid": cur_msid,
                            "t_commit": (T0 + timedelta(seconds=1)).isoformat(),
                        }
                        rcpt_sig = sign_payload(secrets["target-svc"], rcpt)
                        rcpt_json = json.dumps(rcpt)
                        c.execute(
                            """INSERT INTO committed_ops(op_id, receipt_id, resource_id, incarnation,
                               quantity, recovered, commit_ts_ns, receipt_json, receipt_sig)
                               VALUES (?,?,?,?,?,0,?,?,?)""",
                            (op_id, rcpt["receipt_id"], resource, incarnation, qty, commit_ts_ns, rcpt_json, rcpt_sig),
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
    with tempfile.TemporaryDirectory(prefix="e6_rev6_rpc_") as td:
        workdir = Path(td)
        p_ctrl, p_coord, p_target, p_mon = _pick_free_ports(4)
        ports = {"control": p_ctrl, "coordinator": p_coord, "target": p_target, "monitor": p_mon}
        urls = {role: f"http://127.0.0.1:{p}" for role, p in ports.items()}
        secrets = {
            "control-svc": os.urandom(32).hex(),
            "coord-svc": os.urandom(32).hex(),
            "target-svc": os.urandom(32).hex(),
        }
        init_comp = compile_governance(_gov_doc("e6-gov-v1", 5), PROVIDERS)
        cfg = {
            "workdir": str(workdir),
            "urls": urls,
            "secrets": secrets,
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

            def _reset_all(budget: int = 5) -> None:
                _rpc_post(f"{urls['control']}/reset", {})
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": budget})
                _rpc_post(f"{urls['target']}/reset_db", {})

            def _auth_and_resv(
                op_id: str, principal: str, res_id: str, qty: int = 1, **extra: Any
            ) -> tuple[str, dict[str, Any], dict[str, Any]]:
                dv = ks_digest({"op": op_id, "res": res_id, "qty": qty})
                _, a = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": principal, "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, **extra,
                })
                assert a["authorized"], a
                _, r = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": principal, "resource": res_id,
                    "incarnation": "inc-1", "digest": dv, "quantity": qty,
                    "auth_epoch": a["witness"]["authority_epoch"],
                    "policy_epoch": a["policy_epoch"],
                    "msid": a["witness"]["mandatory_semantic_id"],
                })
                assert r["reserved"], r
                return dv, a, r

            # ================================================================
            # F1: Revocation, Barrier Linearization, Crash-Restart & Anti-Rollback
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
                )
                rev_holder["code"] = code_r
                rev_holder["resp"] = resp_r

            t_rev = threading.Thread(target=_do_barrier_revoke)
            t_rev.start()
            # Wait deterministically until Control has accepted revocation (BARRIER_PENDING)
            deadline = time.perf_counter() + 10.0
            while not (bdir / "revoke_accepted.flag").exists() and time.perf_counter() < deadline:
                time.sleep(0.005)
            accepted_info = json.loads((bdir / "revoke_accepted.flag").read_text())

            # Op 1 commits while barrier is STILL PENDING -> valid under Option A (linearizes BEFORE effective revocation)
            _, c_pre = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f1b-pre-barrier", "principal": "sre-agent", "resource": "i-race-1",
                "incarnation": "inc-1", "digest": dv_pre, "quantity": 1,
                "auth_witness": a_pre, "coord_witness": r_pre,
            })
            # Release barrier -> Target installs durable fence -> Control marks EFFECTIVE
            (bdir / "release_barrier.flag").write_text("go")
            t_rev.join(timeout=10)
            assert rev_holder["code"] == 200 and rev_holder["resp"]["effective"]

            # Op 2 attempts commit AFTER revocation is EFFECTIVE -> MUST fail closed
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
            new_target_pid = _restart("target")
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
                        digest_val = ks_digest({"op": op_id, "res": res_id, "qty": qty})
                        barrier.wait(timeout=10)
                        te2e = time.perf_counter()

                        ta = time.perf_counter()
                        _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                            "op_id": op_id, "principal": principal, "resource": res_id,
                            "incarnation": "inc-1", "digest": digest_val,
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
                        _rpc_post(f"{urls['target']}/mark_recovered", {"op_id": rec_op})
                        _rpc_post(f"{urls['coordinator']}/recover", {"op_id": rec_op})

            # ================================================================
            # F4: Terminal Non-Commit Fencing (All 8 Cases from Section 16)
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

            # F4 extended fault cases (2-8 of Section 16):
            # Case 2 & 3: Lost fence ACK -> retry -> duplicate fence idempotency
            _reset_all(budget=3)
            dv_ack, a_ack, r_ack = _auth_and_resv("f4-lost-ack", "sre-agent", "i-ack", qty=2)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f4-lost-ack"})
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f4-lost-ack"})
            code_drop, _ = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack", "drop_fence_ack": True})
            code_retry, retry_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack"})
            code_dup, dup_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-lost-ack"})
            f4_lost_ack_and_dup_ok = (code_drop == 502 and code_retry == 200 and retry_res["fenced"] and code_dup == 200 and dup_res.get("idempotent"))

            # Case 4 & 5: Target SIGKILL + restart after fence -> delayed commit STILL blocked!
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

            # Case 6 & 7: Coordinator crashes after Target installs fence and before recording release -> restart & retry!
            _reset_all(budget=3)
            _auth_and_resv("f4-coord-crash", "sre-agent", "i-cc", qty=2)
            _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": "f4-coord-crash"})
            _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": "f4-coord-crash"})
            code_cc, cc_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-coord-crash", "abort_before_record": True})
            assert code_cc == 500 and cc_res.get("target_fenced")
            _restart("coordinator")
            code_cc_retry, cc_retry_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-coord-crash"})
            f4_coord_restart_retry_ok = (code_cc_retry == 200 and cc_retry_res["state"] == "RELEASED")

            # Case 8: Non-commit fence on already-committed operation -> 409 ALREADY_COMMITTED, outcome preserved!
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
            code_fcm, fcm_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": "f4-already-committed"})
            code_rcpt_chk, rcpt_chk = _rpc_get(f"{urls['target']}/receipt/f4-already-committed")
            f4_committed_never_fenced = (code_fcm == 409 and code_rcpt_chk == 200 and rcpt_chk["found"])

            # ================================================================
            # F5: Durable Single-Use Races (20) + Target Restart Replay Test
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
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20})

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

            # ================================================================
            # F6: Durable Effect-to-Obligation Continuity (All 6 Cases from Sec. 17)
            # ================================================================
            # Case 1: Target commits + writes atomic outbox, then SIGKILL BEFORE receipt send -> restart -> outbox recovers!
            _reset_all(budget=20)
            dv_ob, a_ob, r_ob = _auth_and_resv("f6-crash-outbox", "sre-agent", "r-ob-1")
            _, c_ob = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-crash-outbox", "principal": "sre-agent", "resource": "r-ob-1",
                "incarnation": "inc-1", "digest": dv_ob, "quantity": 1,
                "auth_witness": a_ob, "coord_witness": r_ob,
            })
            assert c_ob["admitted"]
            _restart("target")  # Crash after commit, before outbox sent to Monitor!
            _, fl1 = _rpc_post(f"{urls['target']}/flush_outbox", {})
            _, duties_after_outbox = _rpc_get(f"{urls['monitor']}/duties")
            f6_crash_outbox_recovered = (
                fl1["delivered"] >= 1
                and any(d["trigger_effect_id"] == "rcpt-f6-crash-outbox" for d in duties_after_outbox["duties"])
            )

            # Case 2 & 3: Lost receipt ACK + retry + duplicate delivery -> strictly 1 logical duty!
            dv_da, a_da, r_da = _auth_and_resv("f6-lost-ack-dedup", "sre-agent", "r-ob-2")
            _, c_da = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-lost-ack-dedup", "principal": "sre-agent", "resource": "r-ob-2",
                "incarnation": "inc-1", "digest": dv_da, "quantity": 1,
                "auth_witness": a_da, "coord_witness": r_da,
            })
            _rpc_post(f"{urls['monitor']}/arm_drop_ack_once", {})
            _, fl_drop = _rpc_post(f"{urls['target']}/flush_outbox", {})  # fails due to dropped ACK
            _, fl_retry = _rpc_post(f"{urls['target']}/flush_outbox", {})  # retries -> Monitor deduplicates!
            # Explicit extra duplicate delivery
            _, dup_mon = _rpc_post(f"{urls['monitor']}/ingest_receipt", {"receipt": c_da["receipt"], "sig": c_da["sig"]})
            _, duties_dedup = _rpc_get(f"{urls['monitor']}/duties")
            da_matches = [d for d in duties_dedup["duties"] if d["trigger_effect_id"] == "rcpt-f6-lost-ack-dedup"]
            f6_lost_ack_and_dedup_ok = (
                fl_drop["failed"] == 1
                and fl_retry["delivered"] == 1
                and bool(dup_mon.get("deduplicated"))
                and len(da_matches) == 1
            )

            # Case 4: Monitor SIGKILL + restart -> durable duties survive and remain fulfillable!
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

            # Case 5: Delayed receipt arriving beyond obligation deadline (anchored to t_commit, NOT t_ingest!)
            dv_dl, a_dl, r_dl = _auth_and_resv("f6-delayed-past-deadline", "sre-agent", "r-ob-3")
            _, c_dl = _rpc_post(f"{urls['target']}/commit", {
                "op_id": "f6-delayed-past-deadline", "principal": "sre-agent", "resource": "r-ob-3",
                "incarnation": "inc-1", "digest": dv_dl, "quantity": 1,
                "auth_witness": a_dl, "coord_witness": r_dl,
            })
            delayed_assess = (T0 + timedelta(seconds=401)).isoformat()  # 400s after t_commit (> 300s deadline)
            _, dl_ing = _rpc_post(f"{urls['monitor']}/ingest_receipt", {
                "receipt": c_dl["receipt"], "sig": c_dl["sig"], "t_assess_override": delayed_assess,
            })
            f6_delayed_deadline_anchored = (
                dl_ing["ok"]
                and dl_ing["t_deadline"] == (T0 + timedelta(seconds=301)).isoformat()
                and dl_ing["operational_status"] == "OVERDUE_UNVERIFIED"
                and dl_ing["fulfillment_status"] == "UNKNOWN"
            )

            # Case 6: 20 full 4-process E2E chains + historical receipt replay separation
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
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20})

            return {
                "experiment": "E6_multiprocess_cross_plane_rpc_rev6",
                "protocol": "Option A — Acknowledged Revocation Barrier + Atomic Durable Outbox + Durable Terminal Non-Commit Fencing",
                "publication_classification": "Classification 2 — Bounded process-separated qualification",
                "evaluated_commit": PINNED_COMMIT,
                "evaluated_version": PINNED_VERSION,
                "architecture": "4 isolated OS subprocesses over loopback HTTP/JSON-RPC with durable SQLite state on all 4 processes",
                "distinct_os_pids": len(set(pids.values())),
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
                    "under Option A Acknowledged Revocation Barrier, single coordinator, durable SQLite synchronous=FULL storage, "
                    "and atomic receipt outbox with idempotent Monitor deduplication; geo-distributed multi-writer consensus and "
                    "WAN/partitioned deployments remain explicitly deferred."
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
