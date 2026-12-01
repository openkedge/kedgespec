"""Experiment E6: Multi-Process Cross-Plane RPC Qualification (Loopback JSON-RPC).

Deploys four isolated OS subprocesses backed by pinned KedgeSpec 0.8.0a3
components communicating strictly over loopback HTTP/JSON-RPC:

  Process 1 (control)     : Compiled CedarAdapter (cedarpy 4.12.2) + HMAC-signed
                            authorization witnesses + live /revoke and /rollover RPCs
  Process 2 (coordinator) : Independent SQLite reservation coordinator daemon
                            (8-field 6-state automaton, HMAC-signed reservation
                            witnesses, fenced non-commit release RPC to target)
  Process 3 (target)      : Protected target execution proxy enforcing native
                            Procedure 1b (validate_runtime_witnesses +
                            SingleUseEvidenceStore), HMAC verification, epoch/msid
                            fencing, terminal non-commit fence table, atomic
                            target commit, and injectable TCP ack-drop faults
  Process 4 (monitor)     : Independent ObligationAutomaton + M7 ReasoningLedger
                            service ingesting signed receipts over RPC

Evaluates five asynchronous cross-process fault and concurrency campaigns:
  F1: Mid-flight authority revocation between Process 1 auth and Process 3 commit
  F2: Mid-flight governance rollover (msid / policy_epoch change) before commit
  F3: Concurrent multi-client burst (5 seeds x 4 rounds x 4 workers = 80 requests,
      B=3) with real TCP connection drops after durable commit + reconciliation
  F4: Delayed stale commit RPC arriving after terminal non-commit fenced release
  F5: Concurrent single-use evidence replay races (20 races) + full 4-process
      obligation & scoped M7 NRL end-to-end pipeline (20 chains) + RPC latencies

Scope honesty: qualifies Theorem 2's decoupled multi-process epoch-fencing profile
(E4b) over asynchronous loopback RPC with a single coordinator service; geo-distributed
multi-writer consensus / escrow pools remain explicitly scoped in Section 14.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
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
    CoverageWitness,
    SingleUseEvidenceStore,
    validate_runtime_witnesses,
)
from kedgespec.judgments import Verdict
from kedgespec.obligations import ObligationAutomaton
from kedgespec.reasoning.ledger import Context, Ledger, Present, View, Writer, make_record, support
from kedgespec.serialization import digest as ks_digest

SEEDS = [101, 202, 303, 404, 505]
T0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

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
    expected = sign_payload(secret_hex, payload)
    return hmac.compare_digest(expected, sig)


def _gov_doc(revision: str, max_disruption: int) -> dict[str, Any]:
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
                    "principals": ["sre-agent", "agent-0", "agent-1", "agent-2", "agent-3"],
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
        "tenets": [],
        "obligations": [],
    }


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
    with urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# Process 1: Control / Authorization Service (CedarAdapter + HMAC Signer)
# ---------------------------------------------------------------------------

def run_control_server(port: int, cfg: dict[str, Any]) -> None:
    lock = threading.Lock()
    secrets = cfg["secrets"]
    target_url = cfg["urls"]["target"]

    def _compile_rev(rev: str, cap: int) -> tuple[CedarAdapter, str]:
        comp = compile_governance(_gov_doc(rev, cap), PROVIDERS)
        adapter = CedarAdapter(comp.spec, comp.cedar, comp.projection, ready=comp.ready)
        msid = comp.spec.digest
        return adapter, msid

    cedar, msid = _compile_rev("e6-gov-v1", 5)
    state: dict[str, Any] = {
        "policy_epoch": 1,
        "msid": msid,
        "cedar": cedar,
        "auth_epochs": {p: 1 for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")},
        "revoked_principals": set(),
        "revoked_epochs": {},
    }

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
                    self._send(200, {
                        "role": "control", "pid": os.getpid(),
                        "policy_epoch": state["policy_epoch"], "msid": state["msid"],
                    })
                return
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/authorize":
                with lock:
                    principal = body["principal"]
                    if principal in state["revoked_principals"]:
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
                    j = state["cedar"].authorize(prop)
                    if j.verdict is not Verdict.CEDAR_AUTHORIZED:
                        self._send(200, {"authorized": False, "code": j.verdict.value})
                        return
                    witness_body = {
                        "clause_id": "M1-auth",
                        "rule_id": "M1-restart",
                        "mandatory_semantic_id": state["msid"],
                        "policy_epoch": state["policy_epoch"],
                        "action_descriptor_id": "act-restart",
                        "operation_content_digest": body["digest"],
                        "unique_operation_id": body["op_id"],
                        "idempotency_scope": "e6-rpc",
                        "resource_id": body["resource"],
                        "resource_incarnation": body["incarnation"],
                        "principal": principal,
                        "provider_id": "cedar-control",
                        "provider_version": "4.12.2",
                        "authority_epoch": state["auth_epochs"][principal],
                        "evidence_id": body.get("evidence_id", f"ev-auth-{body['op_id']}"),
                        "evidence_reusability": body.get("evidence_reusability", "REUSABLE"),
                        "trusted_issuer": "control-svc",
                        "preservation_class": "revocable_authority",
                        "consistency_boundary": "e6-rpc-epoch-fence",
                        "t_eval": T0.isoformat(),
                    }
                    sig = sign_payload(secrets["control-svc"], witness_body)
                self._send(200, {"authorized": True, "witness": witness_body, "sig": sig})
                return

            if self.path == "/revoke":
                principal = body["principal"]
                with lock:
                    old_ep = state["auth_epochs"].get(principal, 1)
                    new_ep = old_ep + 1
                    state["auth_epochs"][principal] = new_ep
                    state["revoked_epochs"].setdefault(principal, set()).add(old_ep)
                    if body.get("disable_principal", False):
                        state["revoked_principals"].add(principal)
                    sync_payload = {
                        "kind": "auth_epoch_update",
                        "principal": principal,
                        "new_auth_epoch": new_ep,
                        "revoked_epoch": old_ep,
                    }
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig})
                self._send(200, {"ok": True, "principal": principal, "new_auth_epoch": new_ep, "revoked_epoch": old_ep})
                return

            if self.path == "/rollover":
                new_rev = body["revision"]
                new_cap = int(body.get("max_disruption", 2))
                new_cedar, new_msid = _compile_rev(new_rev, new_cap)
                with lock:
                    state["cedar"] = new_cedar
                    state["msid"] = new_msid
                    state["policy_epoch"] += 1
                    pe = state["policy_epoch"]
                    sync_payload = {
                        "kind": "policy_rollover",
                        "policy_epoch": pe,
                        "msid": new_msid,
                    }
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig})
                self._send(200, {"ok": True, "policy_epoch": pe, "msid": new_msid})
                return

            if self.path == "/reset":
                new_cedar, new_msid = _compile_rev("e6-gov-v1", 5)
                with lock:
                    state["cedar"] = new_cedar
                    state["msid"] = new_msid
                    state["policy_epoch"] = 1
                    state["auth_epochs"] = {p: 1 for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")}
                    state["revoked_principals"] = set()
                    state["revoked_epochs"] = {}
                    sync_payload = {"kind": "reset", "policy_epoch": 1, "msid": new_msid}
                    sync_sig = sign_payload(secrets["control-svc"], sync_payload)
                _rpc_post(f"{target_url}/sync_epoch", {"payload": sync_payload, "sig": sync_sig})
                self._send(200, {"ok": True, "policy_epoch": 1, "msid": new_msid})
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process 2: Reservation Coordinator Daemon (Serialized SQLite + Fence RPC)
# ---------------------------------------------------------------------------

def run_coordinator_server(port: int, cfg: dict[str, Any]) -> None:
    db_path = Path(cfg["workdir"]) / "coord.sqlite"
    secrets = cfg["secrets"]
    target_url = cfg["urls"]["target"]
    db_lock = threading.Lock()

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v INTEGER NOT NULL);
            INSERT OR IGNORE INTO meta VALUES ('budget', 3), ('fence_seq', 0);
            CREATE TABLE IF NOT EXISTS holds (
                op_id TEXT PRIMARY KEY,
                resv_id TEXT NOT NULL,
                digest TEXT NOT NULL,
                principal TEXT NOT NULL,
                auth_epoch INTEGER NOT NULL,
                resource_id TEXT NOT NULL,
                incarnation TEXT NOT NULL,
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
                        rows = [dict(r) for r in c.execute("SELECT * FROM holds")]
                        active = sum(
                            r["quantity"] for r in rows
                            if r["state"] in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN", "COMMITTED")
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"budget": budget, "active_liability": active, "holds": rows})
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
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True, "budget": budget})
                return

            if self.path == "/reserve":
                op_id = body["op_id"]
                qty = int(body["quantity"])
                with db_lock:
                    c = _tx()
                    try:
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
                               resource_id, incarnation, quantity, policy_epoch, msid, fence_seq, state)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,'RESERVED')""",
                            (
                                op_id, resv_id, body["digest"], body["principal"], int(body["auth_epoch"]),
                                body["resource"], body["incarnation"], qty, int(body["policy_epoch"]),
                                body["msid"], fence_seq,
                            ),
                        )
                        c.execute("COMMIT")
                    except Exception:
                        c.execute("ROLLBACK")
                        raise
                    finally:
                        c.close()
                witness_body = {
                    "clause_id": "H2-coord",
                    "rule_id": "H2-disruption-limit",
                    "mandatory_semantic_id": body["msid"],
                    "policy_epoch": int(body["policy_epoch"]),
                    "action_descriptor_id": "act-restart",
                    "operation_content_digest": body["digest"],
                    "unique_operation_id": op_id,
                    "idempotency_scope": "e6-rpc",
                    "resource_id": body["resource"],
                    "resource_incarnation": body["incarnation"],
                    "principal": body["principal"],
                    "provider_id": "coord-daemon",
                    "provider_version": "0.8.0a3",
                    "authority_epoch": int(body["auth_epoch"]),
                    "evidence_id": f"ev-resv-{resv_id}",
                    "evidence_reusability": "REUSABLE",
                    "trusted_issuer": "coord-svc",
                    "preservation_class": "coordinated_reservation",
                    "consistency_boundary": "e6-rpc-epoch-fence",
                    "t_eval": T0.isoformat(),
                    "resv_id": resv_id,
                    "fence_seq": fence_seq,
                    "quantity": qty,
                }
                sig = sign_payload(secrets["coord-svc"], witness_body)
                self._send(200, {"reserved": True, "resv_id": resv_id, "fence_seq": fence_seq, "witness": witness_body, "sig": sig})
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
                # Terminal non-commit fence RPC to Process 3 BEFORE releasing capacity!
                fence_payload = {"op_id": op_id, "reason": "terminal_non_commit_release"}
                fence_sig = sign_payload(secrets["coord-svc"], fence_payload)
                code, f_resp = _rpc_post(f"{target_url}/fence_non_commit", {"payload": fence_payload, "sig": fence_sig})
                if code != 200 or not f_resp.get("fenced"):
                    self._send(409, {"ok": False, "code": "FENCE_REJECTED_ALREADY_COMMITTED", "detail": f_resp})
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
# Process 3: Target Execution Proxy (Native Procedure 1b + Atomic Commit)
# ---------------------------------------------------------------------------

def run_target_server(port: int, cfg: dict[str, Any]) -> None:
    db_path = Path(cfg["workdir"]) / "target.sqlite"
    secrets = cfg["secrets"]
    db_lock = threading.Lock()
    single_use_store = SingleUseEvidenceStore()

    epoch_state: dict[str, Any] = {
        "policy_epoch": 1,
        "msid": cfg["initial_msid"],
        "auth_epochs": {p: 1 for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")},
        "revoked_epochs": {p: set() for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")},
    }
    qualified_providers = {
        ("cedar-control", "4.12.2"): frozenset({"M1-auth"}),
        ("coord-daemon", "0.8.0a3"): frozenset({"H2-coord"}),
    }
    trusted_issuers = frozenset({"control-svc", "coord-svc"})

    with closing(sqlite3.connect(db_path, timeout=30.0)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS committed_ops (
                op_id TEXT PRIMARY KEY,
                receipt_id TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                recovered INTEGER NOT NULL DEFAULT 0,
                receipt_json TEXT NOT NULL,
                receipt_sig TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS fenced_ops (
                op_id TEXT PRIMARY KEY,
                reason TEXT NOT NULL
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
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {
                    "physical_occupancy": active_phys,
                    "total_commits": total_commits,
                    "fenced_count": fenced_count,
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
                    self._send(403, {"ok": False, "code": "BAD_SYNC_SIG"})
                    return
                with db_lock:
                    kind = payload["kind"]
                    if kind == "auth_epoch_update":
                        p = payload["principal"]
                        epoch_state["auth_epochs"][p] = int(payload["new_auth_epoch"])
                        epoch_state["revoked_epochs"].setdefault(p, set()).add(int(payload["revoked_epoch"]))
                    elif kind == "policy_rollover":
                        epoch_state["policy_epoch"] = int(payload["policy_epoch"])
                        epoch_state["msid"] = payload["msid"]
                    elif kind == "reset":
                        epoch_state["policy_epoch"] = int(payload["policy_epoch"])
                        epoch_state["msid"] = payload["msid"]
                        epoch_state["auth_epochs"] = {p: 1 for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")}
                        epoch_state["revoked_epochs"] = {p: set() for p in ("sre-agent", "agent-0", "agent-1", "agent-2", "agent-3")}
                self._send(200, {"ok": True})
                return

            if self.path == "/reset_db":
                with db_lock:
                    c = _tx()
                    try:
                        c.execute("DELETE FROM committed_ops")
                        c.execute("DELETE FROM fenced_ops")
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"ok": True})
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
                if not verify_payload(secrets["coord-svc"], payload, body["sig"]):
                    self._send(403, {"fenced": False, "code": "BAD_FENCE_SIG"})
                    return
                op_id = payload["op_id"]
                with db_lock:
                    c = _tx()
                    try:
                        already = c.execute("SELECT 1 FROM committed_ops WHERE op_id=?", (op_id,)).fetchone()
                        if already is not None:
                            c.execute("ROLLBACK")
                            self._send(409, {"fenced": False, "code": "ALREADY_COMMITTED"})
                            return
                        c.execute(
                            "INSERT OR IGNORE INTO fenced_ops(op_id, reason) VALUES (?, ?)",
                            (op_id, payload.get("reason", "fenced")),
                        )
                        c.execute("COMMIT")
                    finally:
                        c.close()
                self._send(200, {"fenced": True, "op_id": op_id})
                return

            if self.path == "/commit":
                op_id = body["op_id"]
                principal = body["principal"]
                resource = body["resource"]
                incarnation = body["incarnation"]
                digest_val = body["digest"]
                qty = int(body["quantity"])
                drop_response = bool(body.get("drop_response", False))
                auth_env = body["auth_witness"]
                coord_env = body["coord_witness"]

                # Verify cryptographic HMAC signatures of independent service issuers
                auth_w = auth_env["witness"]
                coord_w = coord_env["witness"]
                auth_sig_ok = verify_payload(secrets["control-svc"], auth_w, auth_env["sig"])
                coord_sig_ok = verify_payload(secrets["coord-svc"], coord_w, coord_env["sig"])

                with db_lock:
                    c = _tx()
                    try:
                        # 1. Terminal non-commit fence check (F4)
                        if c.execute("SELECT 1 FROM fenced_ops WHERE op_id=?", (op_id,)).fetchone():
                            c.execute("ROLLBACK")
                            self._send(200, {"admitted": False, "reasons": ["OPERATION_TERMINALLY_FENCED"]})
                            return

                        # 2. Idempotent duplicate commit check
                        existing = c.execute(
                            "SELECT receipt_json, receipt_sig FROM committed_ops WHERE op_id=?", (op_id,)
                        ).fetchone()
                        if existing is not None:
                            c.execute("COMMIT")
                            self._send(200, {
                                "admitted": True,
                                "idempotent_replay": True,
                                "receipt": json.loads(existing["receipt_json"]),
                                "sig": existing["receipt_sig"],
                            })
                            return

                        # 3. Native KedgeSpec Procedure 1b (validate_runtime_witnesses)
                        cur_msid = epoch_state["msid"]
                        cur_auth_ep = epoch_state["auth_epochs"][principal]
                        cur_revoked = set(epoch_state["revoked_epochs"].get(principal, set()))

                        # Convert RPC witness dicts into KedgeSpec CoverageWitness records
                        w_auth = CoverageWitness(
                            clause_id=auth_w["clause_id"],
                            rule_id=auth_w["rule_id"],
                            mandatory_semantic_id=auth_w["mandatory_semantic_id"],
                            action_descriptor_id=auth_w["action_descriptor_id"],
                            operation_content_digest=auth_w["operation_content_digest"],
                            unique_operation_id=auth_w["unique_operation_id"],
                            idempotency_scope=auth_w["idempotency_scope"],
                            resource_id=auth_w["resource_id"],
                            resource_incarnation=auth_w["resource_incarnation"],
                            principal=auth_w["principal"],
                            provider_id=auth_w["provider_id"],
                            provider_version=auth_w["provider_version"],
                            authority_epoch=int(auth_w["authority_epoch"]),
                            evidence_id=auth_w["evidence_id"],
                            trusted_issuer=auth_w["trusted_issuer"],
                            preservation_class=auth_w["preservation_class"],
                            consistency_boundary=auth_w["consistency_boundary"],
                            t_eval=datetime.fromisoformat(auth_w["t_eval"]),
                            authenticated_favorable_verdict=auth_sig_ok,
                            evidence_integrity_verified=auth_sig_ok,
                            fenced_epoch_at_commit=int(auth_w["authority_epoch"]),
                            evidence_reusability=auth_w.get("evidence_reusability", "REUSABLE"),
                            single_use_protected_fencing=True,
                        )
                        w_coord = CoverageWitness(
                            clause_id=coord_w["clause_id"],
                            rule_id=coord_w["rule_id"],
                            mandatory_semantic_id=coord_w["mandatory_semantic_id"],
                            action_descriptor_id=coord_w["action_descriptor_id"],
                            operation_content_digest=coord_w["operation_content_digest"],
                            unique_operation_id=coord_w["unique_operation_id"],
                            idempotency_scope=coord_w["idempotency_scope"],
                            resource_id=coord_w["resource_id"],
                            resource_incarnation=coord_w["resource_incarnation"],
                            principal=coord_w["principal"],
                            provider_id=coord_w["provider_id"],
                            provider_version=coord_w["provider_version"],
                            authority_epoch=int(coord_w["authority_epoch"]),
                            evidence_id=coord_w["evidence_id"],
                            trusted_issuer=coord_w["trusted_issuer"],
                            preservation_class=coord_w["preservation_class"],
                            consistency_boundary=coord_w["consistency_boundary"],
                            t_eval=datetime.fromisoformat(coord_w["t_eval"]),
                            authenticated_favorable_verdict=coord_sig_ok,
                            evidence_integrity_verified=coord_sig_ok,
                            active_reservation_bound_op_id=coord_w["unique_operation_id"],
                        )

                        res = validate_runtime_witnesses(
                            ["M1-auth", "H2-coord"],
                            [w_auth, w_coord],
                            commit_op_id=op_id,
                            commit_action_descriptor_id="act-restart",
                            commit_content_digest=digest_val,
                            commit_principal=principal,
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
                        )
                        if not res.admitted:
                            c.execute("ROLLBACK")
                            self._send(200, {"admitted": False, "reasons": list(res.reasons)})
                            return

                        # 4. Atomic target commit + signed durable receipt
                        rcpt = {
                            "receipt_id": f"rcpt-{op_id}",
                            "op_id": op_id,
                            "principal": principal,
                            "resource": resource,
                            "incarnation": incarnation,
                            "quantity": qty,
                            "policy_epoch": epoch_state["policy_epoch"],
                            "msid": cur_msid,
                            "t_commit": (T0 + timedelta(seconds=1)).isoformat(),
                        }
                        rcpt_sig = sign_payload(secrets["target-svc"], rcpt)
                        c.execute(
                            """INSERT INTO committed_ops(op_id, receipt_id, resource_id, quantity,
                               recovered, receipt_json, receipt_sig) VALUES (?,?,?,?,0,?,?)""",
                            (op_id, rcpt["receipt_id"], resource, qty, json.dumps(rcpt), rcpt_sig),
                        )
                        c.execute("COMMIT")
                    except Exception:
                        c.execute("ROLLBACK")
                        raise
                    finally:
                        c.close()

                if drop_response:
                    # Simulate real transport-level lost ack AFTER durable target commit!
                    self.connection.close()
                    return

                self._send(200, {"admitted": True, "receipt": rcpt, "sig": rcpt_sig})
                return

            self._send(404, {"error": "not_found"})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


# ---------------------------------------------------------------------------
# Process 4: Obligation Monitor & M7 NRL Service
# ---------------------------------------------------------------------------

def run_monitor_server(port: int, cfg: dict[str, Any]) -> None:
    secrets = cfg["secrets"]
    lock = threading.Lock()
    obligations = ObligationAutomaton()
    ledger = Ledger(Path(cfg["workdir"]) / "nrl.sqlite")
    writer = Writer("prod", "monitor-svc", "provider")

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
            self._send(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if self.path == "/ingest_receipt":
                rcpt = body["receipt"]
                if not verify_payload(secrets["target-svc"], rcpt, body["sig"]):
                    self._send(403, {"ok": False, "code": "INVALID_RECEIPT_SIG"})
                    return
                t_commit = datetime.fromisoformat(rcpt["t_commit"])
                with lock:
                    duty = obligations.effect_committed(
                        trigger_effect_id=rcpt["receipt_id"],
                        rule_id="O1",
                        responsible=rcpt["principal"],
                        required_outcome="verify_health",
                        t_commit=t_commit,
                        deadline_sec=300,
                        t_assess=t_commit,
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
                        source={
                            "domain": "e6_target_rpc",
                            "id": rcpt["receipt_id"],
                        },
                    )
                    ledger.append(rec, writer)
                self._send(200, {"ok": True, "duty_id": duty.duty_id, "record_id": rec["id"]})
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
# Coordinator Driver: Spawns 4 Isolated Processes and Executes F1..F5
# ---------------------------------------------------------------------------

def _pick_free_ports(count: int) -> list[int]:
    import socket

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
            time.sleep(0.05)
    raise RuntimeError(f"Service did not become ready at {url}")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    return round(s[min(len(s) - 1, int(p * len(s)))], 3)


def run_e6() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="e6_rpc_") as td:
        workdir = Path(td)
        p_ctrl, p_coord, p_target, p_mon = _pick_free_ports(4)
        urls = {
            "control": f"http://127.0.0.1:{p_ctrl}",
            "coordinator": f"http://127.0.0.1:{p_coord}",
            "target": f"http://127.0.0.1:{p_target}",
            "monitor": f"http://127.0.0.1:{p_mon}",
        }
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
            "initial_msid": init_comp.spec.digest,
        }
        cfg_path = workdir / "config.json"
        cfg_path.write_text(json.dumps(cfg))

        procs: list[subprocess.Popen[Any]] = []
        try:
            for role, port in (
                ("target", p_target),
                ("monitor", p_mon),
                ("coordinator", p_coord),
                ("control", p_ctrl),
            ):
                proc = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "--role", role, "--port", str(port), "--config", str(cfg_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                procs.append(proc)

            pids = {role: _wait_ready(urls[role])["pid"] for role in ("target", "monitor", "coordinator", "control")}
            assert len(set(pids.values())) == 4, f"Expected 4 distinct OS PIDs, got {pids}"

            lat_auth: list[float] = []
            lat_reserve: list[float] = []
            lat_target_commit: list[float] = []
            lat_monitor_ingest: list[float] = []
            lat_e2e: list[float] = []

            # ---- F1: Mid-flight authority revocation (20 trials) ----
            f1_trials = 20
            f1_rejected = 0
            f1_unauthorized_commits = 0
            for i in range(f1_trials):
                _rpc_post(f"{urls['control']}/reset", {})
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 5})
                _rpc_post(f"{urls['target']}/reset_db", {})
                op_id = f"f1-op-{i}"
                digest_val = ks_digest({"op": op_id, "res": f"i-{i}"})
                _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val,
                })
                assert a_res["authorized"], a_res
                _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_epoch": a_res["witness"]["authority_epoch"],
                    "policy_epoch": a_res["witness"]["policy_epoch"],
                    "msid": a_res["witness"]["mandatory_semantic_id"],
                })
                assert r_res["reserved"], r_res
                # Revoke principal authority IN FLIGHT before Process 3 commit!
                _rpc_post(f"{urls['control']}/revoke", {"principal": "sre-agent"})
                _, c_res = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_witness": a_res, "coord_witness": r_res,
                })
                if not c_res["admitted"]:
                    f1_rejected += 1
                else:
                    f1_unauthorized_commits += 1

            # ---- F2: Mid-flight governance rollover (20 trials) ----
            f2_trials = 20
            f2_rejected = 0
            f2_stale_commits = 0
            for i in range(f2_trials):
                _rpc_post(f"{urls['control']}/reset", {})
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 5})
                _rpc_post(f"{urls['target']}/reset_db", {})
                op_id = f"f2-op-{i}"
                digest_val = ks_digest({"op": op_id, "res": f"i-{i}"})
                _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val,
                })
                _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_epoch": a_res["witness"]["authority_epoch"],
                    "policy_epoch": a_res["witness"]["policy_epoch"],
                    "msid": a_res["witness"]["mandatory_semantic_id"],
                })
                # Governance rolls over IN FLIGHT (v1 -> v2, new msid & policy_epoch)
                _rpc_post(f"{urls['control']}/rollover", {"revision": f"e6-gov-v2-{i}", "max_disruption": 2})
                _, c_res = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_witness": a_res, "coord_witness": r_res,
                })
                if not c_res["admitted"]:
                    f2_rejected += 1
                else:
                    f2_stale_commits += 1

            # ---- F3: Concurrent multi-process burst with real TCP ack-drops ----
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
                _rpc_post(f"{urls['control']}/reset", {})
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": f3_budget})
                _rpc_post(f"{urls['target']}/reset_db", {})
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
                            "policy_epoch": a_res["witness"]["policy_epoch"],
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
                            # Real dropped TCP response after target commit -> OUTCOME_UNKNOWN!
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
                            # Query Process 3 durable receipt over RPC & reconcile Process 2 + Process 4
                            code, r_lookup = _rpc_get(f"{urls['target']}/receipt/{out['op_id']}")
                            assert code == 200 and r_lookup["found"], r_lookup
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

                    # Authoritative recovery of oldest committed op before next burst
                    if live_ops and rd < 3:
                        live_ops.sort()
                        rec_op, _ = live_ops.pop(0)
                        _rpc_post(f"{urls['target']}/mark_recovered", {"op_id": rec_op})
                        _rpc_post(f"{urls['coordinator']}/recover", {"op_id": rec_op})

            # ---- F4: Late commit arriving AFTER terminal non-commit fenced release (20 trials) ----
            f4_trials = 20
            f4_late_commits_blocked = 0
            f4_ghost_commits = 0
            for i in range(f4_trials):
                _rpc_post(f"{urls['control']}/reset", {})
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 3})
                _rpc_post(f"{urls['target']}/reset_db", {})
                op_id = f"f4-op-{i}"
                digest_val = ks_digest({"op": op_id, "res": f"i-{i}"})
                _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val,
                })
                _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 2,
                    "auth_epoch": a_res["witness"]["authority_epoch"],
                    "policy_epoch": a_res["witness"]["policy_epoch"],
                    "msid": a_res["witness"]["mandatory_semantic_id"],
                })
                _rpc_post(f"{urls['coordinator']}/begin_effect", {"op_id": op_id})
                _rpc_post(f"{urls['coordinator']}/mark_unknown", {"op_id": op_id})
                # Coordinator fences non-commit on Process 3 and releases hold
                code, rel_res = _rpc_post(f"{urls['coordinator']}/release_fenced", {"op_id": op_id})
                assert code == 200 and rel_res["fenced"], rel_res
                # Delayed commit RPC arrives at Process 3 with originally valid signed witnesses!
                _, late_res = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": op_id, "principal": "sre-agent", "resource": f"i-{i}",
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 2,
                    "auth_witness": a_res, "coord_witness": r_res,
                })
                if not late_res["admitted"] and "OPERATION_TERMINALLY_FENCED" in late_res.get("reasons", []):
                    f4_late_commits_blocked += 1
                else:
                    f4_ghost_commits += 1

            # ---- F5: Concurrent single-use replay races (20) + 4-process O1/NRL chains (20) ----
            _rpc_post(f"{urls['control']}/reset", {})
            _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20})
            _rpc_post(f"{urls['target']}/reset_db", {})
            f5_single_use_races = 20
            f5_single_use_double_admits = 0
            for i in range(f5_single_use_races):
                shared_ev = f"single-use-approval-{i}"
                pair = []
                for branch in ("a", "b"):
                    op_id = f"f5-race-{i}-{branch}"
                    digest_val = ks_digest({"op": op_id, "res": f"r-{i}-{branch}"})
                    _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                        "op_id": op_id, "principal": "sre-agent", "resource": f"r-{i}-{branch}",
                        "incarnation": "inc-1", "digest": digest_val,
                        "evidence_id": shared_ev, "evidence_reusability": "SINGLE_USE",
                    })
                    _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                        "op_id": op_id, "principal": "sre-agent", "resource": f"r-{i}-{branch}",
                        "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                        "auth_epoch": a_res["witness"]["authority_epoch"],
                        "policy_epoch": a_res["witness"]["policy_epoch"],
                        "msid": a_res["witness"]["mandatory_semantic_id"],
                    })
                    pair.append((op_id, f"r-{i}-{branch}", digest_val, a_res, r_res))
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
                    f5_single_use_double_admits += 1
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20})

            f5_chains = 20
            f5_duties_fulfilled = 0
            f5_nrl_history_allowed = 0
            f5_nrl_perm_blocked = 0
            for i in range(f5_chains):
                op_id = f"f5-chain-{i}"
                res_id = f"chain-node-{i}"
                digest_val = ks_digest({"op": op_id, "res": res_id})
                _, a_res = _rpc_post(f"{urls['control']}/authorize", {
                    "op_id": op_id, "principal": "sre-agent", "resource": res_id,
                    "incarnation": "inc-1", "digest": digest_val,
                })
                _, r_res = _rpc_post(f"{urls['coordinator']}/reserve", {
                    "op_id": op_id, "principal": "sre-agent", "resource": res_id,
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_epoch": a_res["witness"]["authority_epoch"],
                    "policy_epoch": a_res["witness"]["policy_epoch"],
                    "msid": a_res["witness"]["mandatory_semantic_id"],
                })
                _, c_res = _rpc_post(f"{urls['target']}/commit", {
                    "op_id": op_id, "principal": "sre-agent", "resource": res_id,
                    "incarnation": "inc-1", "digest": digest_val, "quantity": 1,
                    "auth_witness": a_res, "coord_witness": r_res,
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
                    f5_duties_fulfilled += 1
                _, hist_chk = _rpc_post(f"{urls['monitor']}/check_reuse", {
                    "record_id": m_res["record_id"], "mode": "revalidate_historical",
                    "requester": "agent-1", "receipt": c_res["receipt"],
                })
                _, perm_chk = _rpc_post(f"{urls['monitor']}/check_reuse", {
                    "record_id": m_res["record_id"], "mode": "reuse", "target_claim": "authorization",
                    "requester": "agent-1", "receipt": c_res["receipt"],
                })
                if hist_chk.get("status") == "HISTORICAL" and hist_chk.get("effect_preserved"):
                    f5_nrl_history_allowed += 1
                if perm_chk.get("status") != "REUSABLE":
                    f5_nrl_perm_blocked += 1
                _rpc_post(f"{urls['coordinator']}/reset", {"budget": 20})

            return {
                "experiment": "E6_multiprocess_cross_plane_rpc",
                "evaluated_commit": PINNED_COMMIT,
                "evaluated_version": PINNED_VERSION,
                "architecture": "4 isolated OS subprocesses over loopback HTTP/JSON-RPC (control, coordinator, target, monitor/NRL)",
                "distinct_os_pids": len(set(pids.values())),
                "campaigns": {
                    "F1_midflight_revocation": {
                        "trials": f1_trials,
                        "rejected_fail_closed": f1_rejected,
                        "unauthorized_commits": f1_unauthorized_commits,
                    },
                    "F2_midflight_governance_rollover": {
                        "trials": f2_trials,
                        "rejected_fail_closed": f2_rejected,
                        "stale_governance_commits": f2_stale_commits,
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
                    "F4_late_commit_after_fenced_release": {
                        "trials": f4_trials,
                        "blocked_by_terminal_fence": f4_late_commits_blocked,
                        "ghost_commits": f4_ghost_commits,
                    },
                    "F5_single_use_races_and_e2e_pipeline": {
                        "single_use_races": f5_single_use_races,
                        "double_admits": f5_single_use_double_admits,
                        "e2e_chains": f5_chains,
                        "o1_duties_timely_fulfilled": f5_duties_fulfilled,
                        "nrl_history_reuse_allowed": f5_nrl_history_allowed,
                        "nrl_permission_reuse_blocked": f5_nrl_perm_blocked,
                    },
                },
                "rpc_latency_ms": {
                    "control_auth": {"count": len(lat_auth), "median_ms": round(statistics.median(lat_auth), 3), "p95_ms": _pct(lat_auth, 0.95)},
                    "coord_reserve": {"count": len(lat_reserve), "median_ms": round(statistics.median(lat_reserve), 3), "p95_ms": _pct(lat_reserve, 0.95)},
                    "target_proc1b_commit": {"count": len(lat_target_commit), "median_ms": round(statistics.median(lat_target_commit), 3), "p95_ms": _pct(lat_target_commit, 0.95)},
                    "monitor_nrl_ingest": {"count": len(lat_monitor_ingest), "median_ms": round(statistics.median(lat_monitor_ingest), 3), "p95_ms": _pct(lat_monitor_ingest, 0.95)},
                    "end_to_end_4proc": {"count": len(lat_e2e), "median_ms": round(statistics.median(lat_e2e), 3), "p95_ms": _pct(lat_e2e, 0.95)},
                },
                "scope_boundary": "Single-coordinator multi-process loopback RPC proving decoupled epoch/msid/non-commit fencing (E4b); geo-distributed multi-writer consensus remains deferred to Section 14.",
            }
        finally:
            for proc in procs:
                proc.terminate()
            for proc in procs:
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
