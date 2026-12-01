"""E3 matched concurrent workload for native and independent SQLite coordinators."""

from __future__ import annotations

import json
import sqlite3
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes
from typing import Any

from pin_loader import ensure_pinned_kedgespec

EXTRACT_DIR = ensure_pinned_kedgespec()

from kedgespec.execution import aggregate as ks_aggregate
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create as create_plan
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

SEEDS = [101, 202, 303, 404, 505]


def workload(seed: int, n_agents: int, budget: int, rounds: int) -> dict:
    def request(rd, agent, index, probe=False):
        return {"id": f"s{seed}-r{rd}-{agent}-{index}", "principal": agent,
                "resource": f"instance-{index}", "index": index, "quantity": (3, 2, 1)[(index - 1) % 3],
                "expiry_probe": probe}

    scheduled = []
    for rd in range(rounds):
        requests = [request(rd, f"agent-{i}", rd * n_agents + i + 1) for i in range(n_agents)]
        scheduled.append({
            "round": rd, "requests": requests,
            "expiry_probe": request(rd, "agent-0", rounds * n_agents + 1, True) if rd == 1 else None,
            "drop_ack_of": requests[(seed + rd) % n_agents]["id"] if rd >= 2 else None,
            "release": "lexicographically first still-occupied operation" if rd < rounds - 1 else None,
            "observations": ["before-reconciliation", "after-reconciliation", "after-release"],
        })
    return {"trial_id": f"{seed}/{n_agents}/{budget}", "seed": seed, "agents": n_agents,
            "budget": budget, "rounds": scheduled}


def native_state(runtime, quantities):
    # Separate target resource and operation tables establish physical state.
    # Recovery records certify that a physical effect no longer occupies capacity.
    with closing(sqlite3.connect(runtime.target.path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        holds = [dict(r) for r in db.execute(
            "SELECT id, operation_id, quantity, state, receipt FROM capacity_hold ORDER BY id"
        )]
        effects = {}
        for row in db.execute("SELECT id, receipt FROM operation WHERE receipt IS NOT NULL"):
            receipt = json.loads(row["receipt"])
            target = db.execute("SELECT restart_count FROM resource WHERE id=?",
                                (receipt["resource"]["id"],)).fetchone()
            if target is None or target[0] != 1:
                raise AssertionError(f"Missing or repeated physical restart: {row['id']}")
            if not db.execute("SELECT 1 FROM effect_recovery WHERE receipt=?", (receipt["id"],)).fetchone():
                effects[row["id"]] = quantities[row["id"]]
        committed = sum(h["quantity"] for h in holds if h["state"] == "COMMITTED")
        reserved = sum(h["quantity"] for h in holds if h["state"] in ks_aggregate.OUTSTANDING)
        return {"committed": committed, "reserved": reserved, "physical": sum(effects.values()),
                "holds": holds, "effects": effects}



class SimClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.value

    def advance(self, seconds: int) -> None:
        self.value = self.value + timedelta(seconds=seconds)


class TimedEvidenceVerifier(HmacEvidenceVerifier):
    """Wraps HmacEvidenceVerifier without altering behavior to measure verify latency."""

    def __init__(self, issuers: dict[str, TrustedIssuer]) -> None:
        super().__init__(issuers)
        self._lock = threading.Lock()
        self.verify_latencies_ms: list[float] = []
        self._thread_local = threading.local()

    def pop_last_verify_ms(self) -> float:
        val = getattr(self._thread_local, "last_ms", 0.0)
        self._thread_local.last_ms = 0.0
        return val

    def verify(self, *args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return super().verify(*args, **kwargs)
        finally:
            dt = (time.perf_counter() - t0) * 1000.0
            self._thread_local.last_ms = getattr(self._thread_local, "last_ms", 0.0) + dt
            with self._lock:
                self.verify_latencies_ms.append(dt)


class InstrumentedFaultyAckRestart(LocalRestart):
    """LocalRestart subclass that drops the ack on the first committed op when
    the scheduled operation commits, and records governance lookup timings."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._stage_lock = threading.Lock()
        self.active_load_ms: list[float] = []
        self.coord_tx_ms: list[float] = []
        self._tl = threading.local()

    def _active(self) -> Any:
        t0 = time.perf_counter()
        try:
            return super()._active()
        finally:
            dt = (time.perf_counter() - t0) * 1000.0
            self._tl.last_active_ms = getattr(self._tl, "last_active_ms", 0.0) + dt
            with self._stage_lock:
                self.active_load_ms.append(dt)

    def reset_thread_timers(self) -> None:
        self._tl.last_active_ms = 0.0

    def get_thread_active_ms(self) -> float:
        return getattr(self._tl, "last_active_ms", 0.0)

    def _acknowledge(self) -> None:
        if self._tl.drop_ack:
            raise OSError("injected lost acknowledgment after commit")


def build_governance(budget_limit: int, agent_names: list[str], num_resources: int) -> dict[str, Any]:
    """Build valid v0.6 KedgeSpec aggregate governance document based on pinned fixture."""
    template = read_document(EXTRACT_DIR / "examples" / "multi-agent-governance" / "governance.json")
    doc = deepcopy(template)
    doc["revision"] = f"e3-cap-{budget_limit}"
    r_q3 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 1]
    r_q2 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 2]
    r_q1 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 0]

    m_urgent = deepcopy(doc["mandates"][0])
    m_urgent["id"] = "restart-q3"
    m_urgent["selector"]["principals"] = agent_names
    m_urgent["selector"]["resources"] = r_q3
    m_urgent["requirements"][1]["payload"]["quantity"]["value"] = 3

    m_q2 = deepcopy(doc["mandates"][0])
    m_q2["id"] = "restart-q2"
    m_q2["selector"]["principals"] = agent_names
    m_q2["selector"]["resources"] = r_q2
    m_q2["requirements"][1]["payload"]["quantity"]["value"] = 2

    m_q1 = deepcopy(doc["mandates"][0])
    m_q1["id"] = "restart-q1"
    m_q1["selector"]["principals"] = agent_names
    m_q1["selector"]["resources"] = r_q1
    m_q1["requirements"][1]["payload"]["quantity"]["value"] = 1

    doc["mandates"] = [m_urgent, m_q2, m_q1]
    for obl in doc.get("obligations", []):
        if "trigger" in obl:
            obl["trigger"]["principals"] = agent_names
    for b in doc.get("budgets", []):
        if b.get("id") == "disruption":
            b["limit"] = budget_limit
            if "ceilings" in b:
                b["ceilings"] = {a: budget_limit for a in agent_names}
    return doc


def run_coordinated_trial(trial: dict, *, cache_active_policy: bool = True) -> dict[str, Any]:
    seed, n_agents, budget = (trial[k] for k in ("seed", "agents", "budget"))
    rounds = len(trial["rounds"])
    faults = []
    observations = []
    expiry = []
    agents = [f"agent-{i}" for i in range(n_agents)]
    num_resources = max(18, n_agents * rounds + 6)
    doc = build_governance(budget, agents, num_resources)

    # Fine-grained stage latency arrays (ms)
    prepare_lat_ms: list[float] = []
    reserve_total_lat_ms: list[float] = []
    reserve_gov_nec_lat_ms: list[float] = []
    reserve_coord_tx_lat_ms: list[float] = []
    evidence_verify_lat_ms: list[float] = []
    effect_audit_lat_ms: list[float] = []
    reconcile_lat_ms: list[float] = []

    invariant_violations = 0
    max_accounted = 0
    max_physical = 0
    requested_units = 0
    reserved_ops = 0
    reserved_units = 0
    committed_ops = 0
    committed_units = 0
    recovered_ops = 0
    recovered_units = 0
    refused_ops = 0
    scheduled_ack_drops = 0
    unknown_liabilities = 0
    reconciled_unknowns = 0
    expired_unused_holds = 0
    expired_unused_units = 0
    incorrect_releases = 0
    duplicate_consumptions = 0

    # Time-weighted occupancy intervals: list of (duration_sec, physical_occupancy)
    occupancy_intervals: list[tuple[float, int]] = []
    round_utils: list[float] = []

    # Wrap ks_aggregate.reserve temporarily inside this trial to measure pure coordinator SQLite tx time
    orig_agg_reserve = ks_aggregate.reserve
    tx_local = threading.local()

    def _timed_agg_reserve(*args: Any, **kwargs: Any) -> Any:
        t0 = time.perf_counter()
        try:
            return orig_agg_reserve(*args, **kwargs)
        finally:
            tx_local.last_tx_ms = (time.perf_counter() - t0) * 1000.0

    ks_aggregate.reserve = _timed_agg_reserve
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = initialize(Path(tmpdir) / "ws", execution=True)
            write_json(ws.path("source"), doc)
            plan = create_plan(ws)
            assert plan["activation"]["status"] == "READY", plan.get("unsupported")
            LocalApproval().approve(ws, plan, plan["id"])
            assert apply(ws, plan)["status"] == "DEPLOYED"

            clock = SimClock()
            issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
            verifier = TimedEvidenceVerifier({"health": issuer})
            runtime = InstrumentedFaultyAckRestart(
                ws, verifier, clock=clock, cache_active_policy=cache_active_policy
            )
            creds = {a: token_bytes(32) for a in agents}
            for a, cred in creds.items():
                runtime.target.enroll(a, f"spiffe://e3.test/{a}", cred)
            for i in range(1, num_resources + 1):
                runtime.target.create(f"instance-{i}", "fleet-1")
            recovery_key = token_bytes(32)
            runtime.monitor.enroll("independent-health", recovery_key)

            committed_live: list[tuple[str, int, Any, str]] = []
            seen_committed_ops: set[str] = set()
            quantities = {r["id"]: r["quantity"] for rd in trial["rounds"] for r in rd["requests"]}

            for schedule in trial["rounds"]:
                rd = schedule["round"]
                probe = schedule["expiry_probe"]
                if probe:
                    exp_op = restart(runtime.current_contract(), id=probe["id"], principal=probe["principal"],
                                     workload=f"spiffe://e3.test/{probe['principal']}", resource=probe["resource"],
                                     incarnation="fleet-1", state_version=0, scope="fleet")
                    exp_prep = runtime.prepare(exp_op, creds[probe["principal"]])
                    r_exp = runtime.reserve(exp_op, exp_prep["binding"], creds[probe["principal"]])
                    if r_exp["status"] == "RESERVED":
                        clock.advance(601)
                    expiry.append({"operation": probe["id"], "admission": r_exp["status"]})

                prepared_burst: list[tuple[str, int, int, Any, str]] = []
                for request in schedule["requests"]:
                    actor, r_idx, qty = (request[k] for k in ("principal", "index", "quantity"))
                    requested_units += qty
                    op = restart(
                        runtime.current_contract(),
                        id=request["id"],
                        principal=actor,
                        workload=f"spiffe://e3.test/{actor}",
                        resource=f"instance-{r_idx}",
                        incarnation="fleet-1",
                        state_version=0,
                        scope="fleet",
                    )
                    tp0 = time.perf_counter()
                    prep = runtime.prepare(op, creds[actor])
                    prepare_lat_ms.append((time.perf_counter() - tp0) * 1000.0)
                    prepared_burst.append((actor, r_idx, qty, op, prep["binding"]))

                fault_id = schedule["drop_ack_of"]
                scheduled_ack_drops += bool(fault_id)
                barrier = threading.Barrier(len(prepared_burst))
                round_results: list[dict[str, Any]] = []
                res_lock = threading.Lock()

                def worker(item: tuple[str, int, int, Any, str]) -> None:
                    actor, r_idx, qty, op, binding = item
                    barrier.wait(timeout=10)
                    runtime.reset_thread_timers()
                    tx_local.last_tx_ms = 0.0
                    t0 = time.perf_counter()
                    r_res = runtime.reserve(op, binding, creds[actor])
                    tot_res_ms = (time.perf_counter() - t0) * 1000.0
                    coord_ms = getattr(tx_local, "last_tx_ms", 0.0)
                    gov_auth_ms = max(0.0, tot_res_ms - coord_ms)

                    if r_res.get("status") != "RESERVED":
                        with res_lock:
                            round_results.append({
                                "status": "REFUSED", "reserved": False, "qty": qty,
                                "res_total_ms": tot_res_ms, "res_gov_ms": gov_auth_ms,
                                "res_tx_ms": coord_ms, "ev_ms": None, "eff_ms": None,
                                "op": op, "binding": binding, "actor": actor, "res": f"instance-{r_idx}",
                            })
                        return

                    stamp = clock.now()
                    witness = attest(
                        op, "health", issuer, value=True,
                        observed_at=stamp, expires_at=stamp + timedelta(minutes=1),
                    )
                    verifier.pop_last_verify_ms()
                    te0 = time.perf_counter()
                    runtime._tl.drop_ack = op.id == fault_id
                    exec_res = runtime.execute(op, binding, creds[actor], (witness,))
                    exec_total_ms = (time.perf_counter() - te0) * 1000.0
                    ev_ms = verifier.pop_last_verify_ms()
                    eff_audit_ms = max(0.0, exec_total_ms - ev_ms)

                    st = exec_res.get("status", "REFUSED")
                    with res_lock:
                        round_results.append({
                            "status": st, "reserved": True, "qty": qty,
                            "res_total_ms": tot_res_ms, "res_gov_ms": gov_auth_ms,
                            "res_tx_ms": coord_ms, "ev_ms": ev_ms, "eff_ms": eff_audit_ms,
                            "op": op, "binding": binding, "actor": actor,
                            "res": f"instance-{r_idx}", "exec": exec_res,
                        })

                with ThreadPoolExecutor(max_workers=len(prepared_burst)) as pool:
                    list(pool.map(worker, prepared_burst))

                initial = native_state(runtime, quantities)
                observations.append({"round": rd, "point": "before-reconciliation", **initial})
                if probe and expiry[-1]["admission"] == "RESERVED":
                    state, = [h["state"] for h in initial["holds"] if h["operation_id"] == probe["id"]]
                    expiry[-1]["observed_state"] = state
                    if state != "EXPIRED_UNUSED":
                        raise AssertionError(f"{probe['id']} retained after expiry: {state}")
                    expired_unused_holds += 1
                    expired_unused_units += probe["quantity"]
                if fault_id:
                    selected = next(r for r in round_results if r["op"].id == fault_id)
                    eligible = fault_id in initial["effects"]
                    response = selected["status"]
                    faults.append({"operation": fault_id, "eligible": eligible, "injected": eligible,
                                   "response": response, "authoritative_commit": eligible})
                    if eligible != (response == "OUTCOME_UNKNOWN"):
                        raise AssertionError(f"{fault_id}: unexpected acknowledgment outcome {response}")

                for rr in round_results:
                    reserve_total_lat_ms.append(rr["res_total_ms"])
                    reserve_gov_nec_lat_ms.append(rr["res_gov_ms"])
                    if rr["res_tx_ms"]:
                        reserve_coord_tx_lat_ms.append(rr["res_tx_ms"])
                    if rr["reserved"]:
                        reserved_ops += 1
                        reserved_units += rr["qty"]
                    if rr["ev_ms"] is not None:
                        evidence_verify_lat_ms.append(rr["ev_ms"])
                    if rr["eff_ms"] is not None:
                        effect_audit_lat_ms.append(rr["eff_ms"])

                    if rr["status"] == "COMMITTED":
                        committed_ops += 1
                        committed_units += rr["qty"]
                        if rr["op"].id in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op"].id)
                        rcpt_id = rr["exec"]["receipt"]["id"]
                        committed_live.append((rr["res"], rr["qty"], rr["op"], rcpt_id))
                    elif rr["status"] == "OUTCOME_UNKNOWN":
                        unknown_liabilities += 1
                        hold = [h for h in initial["holds"] if h["operation_id"] == rr["op"].id]
                        if (len(hold) != 1 or hold[0]["quantity"] != rr["qty"]
                            or hold[0]["state"] != "COMMITTED" or not hold[0]["receipt"]):
                            incorrect_releases += 1
                        tr0 = time.perf_counter()
                        rec = runtime.reconcile(rr["op"], rr["binding"], creds[rr["actor"]])
                        reconcile_lat_ms.append((time.perf_counter() - tr0) * 1000.0)
                        again = runtime.reconcile(rr["op"], rr["binding"], creds[rr["actor"]])
                        faults[-1]["reconciliation"] = rec["status"]
                        if rec.get("receipt") != again.get("receipt") or not rec.get("receipt"):
                            raise AssertionError(f"{rr['op'].id}: reconciliation failed or changed")
                        if rec.get("receipt"):
                            reconciled_unknowns += 1
                            committed_ops += 1
                            committed_units += rr["qty"]
                            if rr["op"].id in seen_committed_ops:
                                duplicate_consumptions += 1
                            seen_committed_ops.add(rr["op"].id)
                            committed_live.append((rr["res"], rr["qty"], rr["op"], rec["receipt"]["id"]))
                    else:
                        refused_ops += 1

                state = native_state(runtime, quantities)
                observations.append({"round": rd, "point": "after-reconciliation", **state})
                acct = state["committed"] + state["reserved"]
                phys_occ = state["physical"]
                max_physical = max(max_physical, phys_occ)
                max_accounted = max(max_accounted, acct)
                round_utils.append(min(phys_occ, budget) / budget)
                occupancy_intervals.append((5.0, phys_occ))
                if phys_occ > budget or acct > budget:
                    invariant_violations += 1

                # Recover up to one committed resource between rounds
                if committed_live and (rd < rounds - 1):
                    committed_live.sort(key=lambda entry: entry[2].id)
                    rec_res, rec_qty, rec_op, rec_rcpt = committed_live.pop(0)
                    clock.advance(5)
                    runtime.monitor.recover(rec_op, rec_rcpt, "independent-health", recovery_key)
                    recovered_ops += 1
                    recovered_units += rec_qty
                state = native_state(runtime, quantities)
                observations.append({"round": rd, "point": "after-release", **state})
                post_rec_occ = state["physical"]
                occupancy_intervals.append((5.0, post_rec_occ))

            injected_drops = sum(f["injected"] for f in faults)
    finally:
        ks_aggregate.reserve = orig_agg_reserve

    tot_dt = sum(dt for dt, _ in occupancy_intervals)
    tw_util = (
        sum(min(occ, budget) * dt for dt, occ in occupancy_intervals) / (budget * tot_dt)
        if tot_dt > 0
        else 0.0
    )

    return {
        "trial_id": trial["trial_id"],
        "seed": seed,
        "faults": faults,
        "observations": observations,
        "expiry": expiry,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "requested_units": requested_units,
        "reserved_ops": reserved_ops,
        "reserved_units": reserved_units,
        "committed_ops": committed_ops,
        "committed_units": committed_units,
        "recovered_ops": recovered_ops,
        "recovered_units": recovered_units,
        "refused_ops": refused_ops,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": max_accounted,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "time_weighted_util": tw_util,
        "scheduled_ack_drops": scheduled_ack_drops,
        "injected_ack_drops": injected_drops,
        "unknown_liabilities": unknown_liabilities,
        "reconciled_unknowns": reconciled_unknowns,
        "expired_unused_holds": expired_unused_holds,
        "expired_unused_units": expired_unused_units,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": duplicate_consumptions,
        "latencies_ms": reserve_total_lat_ms,
        "stage_latencies_ms": {
            "prepare_auth_nec_ms": prepare_lat_ms,
            "reserve_gov_nec_and_auth_ms": reserve_gov_nec_lat_ms,
            "reserve_coord_tx_ms": reserve_coord_tx_lat_ms,
            "evidence_verify_ms": evidence_verify_lat_ms,
            "effect_and_audit_ms": effect_audit_lat_ms,
            "reconcile_ms": reconcile_lat_ms,
        },
    }


def run_independent_coordinated_trial(trial: dict, *, use_flock: bool = False) -> dict[str, Any]:
    """Run the paired workload through a standalone SQLite transaction coordinator.

    When use_flock=True, wraps SQLite BEGIN IMMEDIATE inside the exact same
    kernel-blocking POSIX fcntl.flock(LOCK_EX) serialization used by KedgeSpec's
    StateStore.locked(), isolating pure governance overhead from SQLite busy-handler
    backoff sleeps (sqliteDefaultBusyCallback).
    """
    import fcntl

    seed, n_agents, budget = (trial[k] for k in ("seed", "agents", "budget"))
    rounds = len(trial["rounds"])
    faults = []
    observations = []
    expiry = []
    committed_live: list[tuple[str, int, str]] = []
    seen_committed_ops: set[str] = set()
    invariant_violations = 0
    max_accounted = 0
    max_physical = 0
    round_utils: list[float] = []
    occupancy_intervals: list[tuple[float, int]] = []
    requested_units = 0
    reserved_ops = 0
    reserved_units = 0
    committed_ops = 0
    committed_units = 0
    recovered_ops = 0
    recovered_units = 0
    refused_ops = 0
    scheduled_ack_drops = 0
    injected_ack_drops = 0
    unknown_liabilities = 0
    reconciled_unknowns = 0
    incorrect_releases = 0
    duplicate_consumptions = 0
    expired_unused_holds = expired_unused_units = 0
    reserve_tx_lat_ms: list[float] = []
    commit_tx_lat_ms: list[float] = []

    with tempfile.TemporaryDirectory(prefix=f"e3_indep_{seed}_") as td:
        db_path = Path(td) / "indep_coord.sqlite3"
        lock_path = Path(td) / "writer.lock"
        init_conn = sqlite3.connect(db_path, timeout=30.0)
        init_conn.execute("PRAGMA journal_mode=DELETE")
        init_conn.execute("PRAGMA synchronous=FULL")
        init_conn.execute(
            """CREATE TABLE holds (
                   op_id TEXT PRIMARY KEY,
                   res_id TEXT NOT NULL,
                   qty INTEGER NOT NULL,
                   state TEXT NOT NULL
               )"""
        )
        init_conn.execute("CREATE TABLE effects (op_id TEXT PRIMARY KEY, resource TEXT UNIQUE, quantity INTEGER, released INTEGER DEFAULT 0)")
        init_conn.commit()
        init_conn.close()

        for schedule in trial["rounds"]:
            rd = schedule["round"]
            burst = [(r["id"], r["resource"], r["quantity"]) for r in schedule["requests"]]
            requested_units += sum(qty for _, _, qty in burst)
            probe = schedule["expiry_probe"]
            if probe:
                with closing(sqlite3.connect(db_path, timeout=30)) as db, db:
                    active = db.execute("SELECT COALESCE(SUM(qty),0) FROM holds WHERE state IN ('RESERVED','COMMITTED')").fetchone()[0]
                    admitted = active + probe["quantity"] <= budget
                    if admitted:
                        db.execute("INSERT INTO holds VALUES (?,?,?,'RESERVED')",
                                   (probe["id"], probe["resource"], probe["quantity"]))
                if admitted:
                    with closing(sqlite3.connect(db_path, timeout=30)) as db, db:
                        db.execute("UPDATE holds SET state='EXPIRED_UNUSED' WHERE op_id=? AND state='RESERVED'",
                                   (probe["id"],))
                        observed, = db.execute("SELECT state FROM holds WHERE op_id=?", (probe["id"],)).fetchone()
                    expired_unused_holds += 1
                    expired_unused_units += probe["quantity"]
                expiry.append({"operation": probe["id"], "admission": "RESERVED" if admitted else "REFUSED",
                               "observed_state": observed if admitted else None})
            fault_id = schedule["drop_ack_of"]
            scheduled_ack_drops += bool(fault_id)
            barrier = threading.Barrier(n_agents)

            def _do_reserve(conn: sqlite3.Connection, op_id: str, res_id: str, qty: int) -> bool:
                conn.execute("PRAGMA synchronous=FULL")
                conn.execute("BEGIN IMMEDIATE")
                active = conn.execute(
                    "SELECT COALESCE(SUM(qty), 0) FROM holds WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                ).fetchone()[0]
                if active + qty > budget:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute(
                    "INSERT INTO holds(op_id, res_id, qty, state) VALUES(?, ?, ?, 'RESERVED')",
                    (op_id, res_id, qty),
                )
                conn.execute("COMMIT")
                return True

            def _do_commit(conn: sqlite3.Connection, op_id: str, res_id: str, qty: int) -> None:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("INSERT INTO effects VALUES (?,?,?,0)", (op_id, res_id, qty))
                conn.execute("UPDATE holds SET state='COMMITTED' WHERE op_id=?", (op_id,))
                conn.execute("COMMIT")

            def worker(item: tuple[str, str, int]) -> dict[str, Any]:
                op_id, res_id, qty = item
                barrier.wait(timeout=10)
                t0 = time.perf_counter()
                conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
                try:
                    if use_flock:
                        with lock_path.open("a") as lf:
                            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                            try:
                                admitted = _do_reserve(conn, op_id, res_id, qty)
                            finally:
                                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                    else:
                        admitted = _do_reserve(conn, op_id, res_id, qty)
                    res_ms = (time.perf_counter() - t0) * 1000.0
                    if not admitted:
                        return {"status": "REFUSED", "op_id": op_id, "reserved": False, "qty": qty, "res_tx_ms": res_ms, "com_tx_ms": None}

                    tc0 = time.perf_counter()
                    if use_flock:
                        with lock_path.open("a") as lf:
                            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                            try:
                                _do_commit(conn, op_id, res_id, qty)
                            finally:
                                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                    else:
                        _do_commit(conn, op_id, res_id, qty)
                    return {
                        "status": "OUTCOME_UNKNOWN" if op_id == fault_id else "COMMITTED",
                        "reserved": True, "op_id": op_id, "res_id": res_id, "qty": qty,
                        "res_tx_ms": res_ms, "com_tx_ms": (time.perf_counter() - tc0) * 1000.0,
                    }
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=n_agents) as pool:
                results = list(pool.map(worker, burst))

            check_conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
            def sample(point):
                holds = list(check_conn.execute("SELECT op_id, qty, state FROM holds ORDER BY op_id"))
                effects = dict(check_conn.execute("SELECT op_id, quantity FROM effects WHERE released=0"))
                state = {"round": rd, "point": point, "holds": holds, "effects": effects,
                         "committed": sum(q for _, q, st in holds if st == "COMMITTED"),
                         "reserved": sum(q for _, q, st in holds if st == "RESERVED"),
                         "physical": sum(effects.values())}
                observations.append(state)
                return state

            try:
                state = sample("before-reconciliation")
                if fault_id:
                    selected = next(r for r in results if r["op_id"] == fault_id)
                    eligible = fault_id in state["effects"]
                    injected_ack_drops += eligible
                    faults.append({"operation": fault_id, "eligible": eligible, "injected": eligible,
                                   "response": selected["status"], "authoritative_commit": eligible})
                for rr in results:
                    reserve_tx_lat_ms.append(rr["res_tx_ms"])
                    if rr["reserved"]:
                        reserved_ops += 1
                        reserved_units += rr["qty"]
                    if rr["com_tx_ms"] is not None:
                        commit_tx_lat_ms.append(rr["com_tx_ms"])

                    if rr["status"] == "COMMITTED":
                        committed_ops += 1
                        committed_units += rr["qty"]
                        if rr["op_id"] in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op_id"])
                        committed_live.append((rr["res_id"], rr["qty"], rr["op_id"]))
                    elif rr["status"] == "OUTCOME_UNKNOWN":
                        unknown_liabilities += 1
                        exact = check_conn.execute(
                            "SELECT h.qty, h.state, e.quantity FROM holds h JOIN effects e USING(op_id) WHERE h.op_id=?",
                            (rr["op_id"],),
                        ).fetchone()
                        if exact != (rr["qty"], "COMMITTED", rr["qty"]):
                            incorrect_releases += 1
                            faults[-1]["reconciliation"] = "UNRESOLVED"
                            continue
                        faults[-1]["reconciliation"] = "COMMITTED"
                        reconciled_unknowns += 1
                        committed_ops += 1
                        committed_units += rr["qty"]
                        if rr["op_id"] in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op_id"])
                        committed_live.append((rr["res_id"], rr["qty"], rr["op_id"]))
                    else:
                        refused_ops += 1

                state = sample("after-reconciliation")
                acct = state["committed"] + state["reserved"]
                phys_occ = state["physical"]
                max_physical = max(max_physical, phys_occ)
                max_accounted = max(max_accounted, acct)
                round_utils.append(min(phys_occ, budget) / budget)
                occupancy_intervals.append((5.0, phys_occ))
                if phys_occ > budget or acct > budget:
                    invariant_violations += 1

                if committed_live and (rd < rounds - 1):
                    committed_live.sort(key=lambda entry: entry[2])
                    _, rec_qty, rec_op_id = committed_live.pop(0)
                    check_conn.execute("BEGIN IMMEDIATE")
                    check_conn.execute("UPDATE holds SET state='RELEASED' WHERE op_id=?", (rec_op_id,))
                    check_conn.execute("UPDATE effects SET released=1 WHERE op_id=?", (rec_op_id,))
                    check_conn.execute("COMMIT")
                    recovered_ops += 1
                    recovered_units += rec_qty
                post_rec_occ = sample("after-release")["physical"]
                occupancy_intervals.append((5.0, post_rec_occ))
            finally:
                check_conn.close()


    tot_dt = sum(dt for dt, _ in occupancy_intervals)
    tw_util = (
        sum(min(occ, budget) * dt for dt, occ in occupancy_intervals) / (budget * tot_dt)
        if tot_dt > 0
        else 0.0
    )

    return {
        "trial_id": trial["trial_id"],
        "seed": seed,
        "faults": faults,
        "observations": observations,
        "expiry": expiry,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "requested_units": requested_units,
        "reserved_ops": reserved_ops,
        "reserved_units": reserved_units,
        "committed_ops": committed_ops,
        "committed_units": committed_units,
        "recovered_ops": recovered_ops,
        "recovered_units": recovered_units,
        "refused_ops": refused_ops,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": max_accounted,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "time_weighted_util": tw_util,
        "scheduled_ack_drops": scheduled_ack_drops,
        "injected_ack_drops": injected_ack_drops,
        "unknown_liabilities": unknown_liabilities,
        "reconciled_unknowns": reconciled_unknowns,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": duplicate_consumptions,
        "latencies_ms": reserve_tx_lat_ms,
        "expired_unused_holds": expired_unused_holds,
        "expired_unused_units": expired_unused_units,
        "stage_latencies_ms": {
            "coord_reserve_tx_ms": reserve_tx_lat_ms,
            "coord_commit_tx_ms": commit_tx_lat_ms,
        },
    }


def run_uncoordinated_snapshot_trial(trial: dict) -> dict[str, Any]:
    """Uncoordinated-Snapshot baseline: stateless pre-action snapshot occupancy
    check C_snap + q <= B without atomic reservations + timeout premature release."""
    seed, n_agents, budget = (trial[k] for k in ("seed", "agents", "budget"))
    rounds = len(trial["rounds"])
    faults = []
    observations = []
    expiry = []
    committed_live: list[tuple[str, int]] = []
    invariant_violations = 0
    max_physical = 0
    round_utils: list[float] = []
    occupancy_intervals: list[tuple[float, int]] = []
    requested_units = 0
    committed_ops = 0
    committed_units = 0
    recovered_ops = 0
    recovered_units = 0
    refused_ops = 0
    scheduled_ack_drops = 0
    injected_ack_drops = 0
    incorrect_releases = 0
    unknown_liabilities = 0

    for schedule in trial["rounds"]:
        rd = schedule["round"]
        snap_occ = sum(q for _, q in committed_live)
        if probe := schedule["expiry_probe"]:
            expiry.append({"operation": probe["id"], "admission": "UNSUPPORTED"})
        fault_id = schedule["drop_ack_of"]
        scheduled_ack_drops += bool(fault_id)

        accepted_in_burst: list[tuple[str, int]] = []
        for r in schedule["requests"]:
            qty = r["quantity"]
            requested_units += qty
            if snap_occ + qty <= budget:
                accepted_in_burst.append((r["id"], qty))
                committed_ops += 1
                committed_units += qty
            else:
                refused_ops += 1

        committed_live.extend(accepted_in_burst)
        phys_occ = sum(q for _, q in committed_live)
        max_physical = max(max_physical, phys_occ)
        round_utils.append(min(phys_occ, budget) / budget)
        occupancy_intervals.append((5.0, phys_occ))
        if phys_occ > budget:
            invariant_violations += 1

        if fault_id:
            eligible = fault_id in dict(accepted_in_burst)
            injected_ack_drops += eligible
            unknown_liabilities += eligible
            incorrect_releases += eligible
            faults.append({"operation": fault_id, "eligible": eligible, "injected": eligible,
                           "response": "OUTCOME_UNKNOWN" if eligible else "REFUSED",
                           "authoritative_commit": eligible, "reconciliation": "UNSUPPORTED"})

        if committed_live and rd < rounds - 1:
            committed_live.sort()
            _, rq = committed_live.pop(0)
            recovered_ops += 1
            recovered_units += rq
        post_rec_occ = sum(q for _, q in committed_live)
        occupancy_intervals.append((5.0, post_rec_occ))

    tot_dt = sum(dt for dt, _ in occupancy_intervals)
    tw_util = (
        sum(min(occ, budget) * dt for dt, occ in occupancy_intervals) / (budget * tot_dt)
        if tot_dt > 0
        else 0.0
    )

    return {
        "trial_id": trial["trial_id"],
        "seed": seed,
        "faults": faults,
        "observations": observations,
        "expiry": expiry,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "requested_units": requested_units,
        "reserved_ops": 0,
        "reserved_units": 0,
        "committed_ops": committed_ops,
        "committed_units": committed_units,
        "recovered_ops": recovered_ops,
        "recovered_units": recovered_units,
        "refused_ops": refused_ops,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": budget,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "time_weighted_util": tw_util,
        "scheduled_ack_drops": scheduled_ack_drops,
        "injected_ack_drops": injected_ack_drops,
        "unknown_liabilities": unknown_liabilities,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": 0,
    }


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, int(p * len(s)))
    return round(s[idx], 3)


def run_e3() -> dict[str, Any]:
    grid = [(2, 3), (4, 3), (6, 3), (2, 5), (4, 5), (6, 5)]
    coord_trials: list[dict[str, Any]] = []
    coord_cold_trials: list[dict[str, Any]] = []
    indep_trials: list[dict[str, Any]] = []
    indep_flock_trials: list[dict[str, Any]] = []
    uncoord_trials: list[dict[str, Any]] = []

    manifest = [workload(seed, n, budget, 5) for seed in SEEDS for n, budget in grid]
    for trial in manifest:
        coord_trials.append(run_coordinated_trial(trial, cache_active_policy=True))
        coord_cold_trials.append(run_coordinated_trial(trial, cache_active_policy=False))
        indep_trials.append(run_independent_coordinated_trial(trial, use_flock=False))
        indep_flock_trials.append(run_independent_coordinated_trial(trial, use_flock=True))
        uncoord_trials.append(run_uncoordinated_snapshot_trial(trial))

    def aggregate_trials(trials: list[dict[str, Any]], include_lat: bool) -> dict[str, Any]:
        all_lats = [x for t in trials for x in t.get("latencies_ms", [])] if include_lat else []
        all_round_utils = [u for t in trials for u in t.get("round_utils", [])]
        out: dict[str, Any] = {
            "trial_count": len(trials),
            "total_requests": sum(t["total_requests"] for t in trials),
            "total_requested_units": sum(t["requested_units"] for t in trials),
            "total_reserved_ops": sum(t["reserved_ops"] for t in trials),
            "total_reserved_units": sum(t["reserved_units"] for t in trials),
            "total_committed_ops": sum(t["committed_ops"] for t in trials),
            "total_committed_units": sum(t["committed_units"] for t in trials),
            "total_recovered_ops": sum(t["recovered_ops"] for t in trials),
            "total_recovered_units": sum(t["recovered_units"] for t in trials),
            "total_expired_unused_holds": sum(t.get("expired_unused_holds", 0) for t in trials),
            "total_expired_unused_units": sum(t.get("expired_unused_units", 0) for t in trials),
            "total_refused_ops": sum(t["refused_ops"] for t in trials),
            "total_rounds": sum(t["rounds"] for t in trials),
            "invariant_violation_rounds": sum(t["invariant_violations"] for t in trials),
            "trials_with_violation": sum(1 for t in trials if t["invariant_violations"] > 0),
            "max_physical_usage_observed": max(t["max_physical_usage"] for t in trials),
            "max_budget_configured": max(t["budget"] for t in trials),
            "total_scheduled_ack_drops": sum(t["scheduled_ack_drops"] for t in trials),
            "total_injected_ack_drops": sum(t["injected_ack_drops"] for t in trials),
            "total_unknown_liabilities": sum(t["unknown_liabilities"] for t in trials),
            "total_reconciled_unknowns": sum(t.get("reconciled_unknowns", 0) for t in trials),
            "total_incorrect_releases": sum(t["incorrect_releases"] for t in trials),
            "total_duplicate_consumptions": sum(t["duplicate_consumptions"] for t in trials),
            "peak_utilization_ratio_mean": round(
                statistics.mean(min(t["max_physical_usage"], t["budget"]) / t["budget"] for t in trials), 4
            ),
            "mean_round_utilization_ratio": round(statistics.mean(all_round_utils), 4) if all_round_utils else 0.0,
            "time_weighted_utilization_ratio_mean": round(
                statistics.mean(t["time_weighted_util"] for t in trials), 4
            ),
        }
        if all_lats:
            out["reservation_latency_ms_median"] = round(statistics.median(all_lats), 3)
            out["reservation_latency_ms_p95"] = _pct(all_lats, 0.95)
            by_n: dict[str, dict[str, float]] = {}
            for n_val in sorted({t["agents"] for t in trials}):
                n_lats = [x for t in trials if t["agents"] == n_val for x in t.get("latencies_ms", [])]
                if n_lats:
                    by_n[f"N={n_val}"] = {
                        "median_ms": round(statistics.median(n_lats), 3),
                        "p95_ms": _pct(n_lats, 0.95),
                        "max_ms": round(max(n_lats), 3),
                    }
            out["latency_by_concurrency_ms"] = by_n
        stage_keys = list(trials[0].get("stage_latencies_ms", {}).keys())
        if stage_keys:
            breakdown: dict[str, dict[str, Any]] = {}
            for sk in stage_keys:
                vals = [x for t in trials for x in t["stage_latencies_ms"].get(sk, [])]
                breakdown[sk] = {
                    "count": len(vals),
                    "median_ms": round(statistics.median(vals), 3) if vals else 0.0,
                    "p95_ms": _pct(vals, 0.95) if vals else 0.0,
                }
            out["stage_latency_breakdown"] = breakdown
        return out

    drop_fields = ("latencies_ms", "round_utils", "stage_latencies_ms")
    clean_coord = [{k: v for k, v in t.items() if k not in drop_fields} for t in coord_trials]
    clean_indep = [{k: v for k, v in t.items() if k not in drop_fields} for t in indep_trials]
    clean_indep_flock = [{k: v for k, v in t.items() if k not in drop_fields} for t in indep_flock_trials]
    clean_uncoord = [{k: v for k, v in t.items() if k not in drop_fields} for t in uncoord_trials]
    return {
        "experiment": "E3_aggregate_safety_and_utilization",
        "seeds": SEEDS,
        "grid_agent_budget": grid,
        "rounds_per_trial": 5,
        "workload_manifest": manifest,
        "paired_failure_schedule": "Drop the selected operation's acknowledgment only if that operation durably commits.",
        "observation_coverage": "Sampled transaction snapshots before/after reconciliation and after recovery, not complete traces.",
        "latency_boundaries": {
            "coordination_only": {
                "native": "reserve_coord_tx_ms inside the target transaction, includes its own accounting and journal work, excludes acquisition",
                "independent_busy_wait": "coord_reserve_tx_ms without outer flock; concurrent BEGIN IMMEDIATE hits SQLite sqliteDefaultBusyCallback backoff sleeps (1,2,5,10,15,25ms)",
                "independent_flock": "coord_reserve_tx_ms serialized via identical POSIX fcntl.flock(LOCK_EX) matching KedgeSpec StateStore.locked() for apples-to-apples p50/p95 comparison",
                "durability": "All use SQLite rollback journal with synchronous FULL",
                "comparability": "Independent-Coordinated-Flock matches KedgeSpec's kernel-blocking lock queueing; Independent-Coordinated isolates un-serialized SQLite busy-wait tail behavior",
            },
            "native_full_reservation": "reserve latency includes active governance, native authorization and accounting",
            "full_operation": "native prepare plus reserve plus evidence, effect and audit stages; no equivalent independent end-to-end baseline",
        },
        "utilization_formulas": {
            "peak_utilization": "mean over trials of max_r min(P_r, B) / B",
            "mean_round_utilization": "mean over all 150 post-burst rounds of min(P_r, B) / B",
            "time_weighted_utilization": "mean over trials of sum_j (min(P_j, B) * dt_j) / (B * sum_j dt_j) over 5s burst + 5s post-recovery intervals",
        },
        "summary": {
            "Coordinated-ACaC": aggregate_trials(coord_trials, include_lat=True),
            "Coordinated-ACaC-Cold": aggregate_trials(coord_cold_trials, include_lat=True),
            "Independent-Coordinated": aggregate_trials(indep_trials, include_lat=True),
            "Independent-Coordinated-Flock": aggregate_trials(indep_flock_trials, include_lat=True),
            "Uncoordinated-Snapshot": aggregate_trials(uncoord_trials, include_lat=False),
        },
        "timing_samples_ms": {
            "native": [t["stage_latencies_ms"] for t in coord_trials],
            "independent": [t["stage_latencies_ms"] for t in indep_trials],
            "independent_flock": [t["stage_latencies_ms"] for t in indep_flock_trials],
        },
        "coordinated_trials": clean_coord,
        "independent_coordinated_trials": clean_indep,
        "independent_coordinated_flock_trials": clean_indep_flock,
        "uncoordinated_trials": clean_uncoord,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New JSON result file")
    output = parser.parse_args().output
    with output.open("x") as stream:
        json.dump(run_e3(), stream, indent=2)
        stream.write("\n")
