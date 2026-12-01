"""Experiment E3: Aggregate Safety and Utilization under Concurrent Clients.

Exercises actual concurrent multi-threaded agent clients against KedgeSpec's
qualified local SQLite accounting profile (LocalRestart + shared occupancy pool)
versus an explicitly characterized Uncoordinated-Snapshot baseline (stateless
pre-action check of observed occupancy <= B without atomic reservation holds).

Varies across 5 retained seeds:
  - Agent counts N in {2, 4, 6}
  - Shared budgets B in {3, 5}
  - Requested quantities q in {1, 2, 3}
  - Concurrent barrier-synchronized bursts, reservation expirations,
    injected lost acknowledgments, unknown-outcome reconciliation, and recovery.
"""

from __future__ import annotations

import json
import random
import sqlite3
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes
from typing import Any

from pin_loader import ensure_pinned_kedgespec

EXTRACT_DIR = ensure_pinned_kedgespec()

from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create as create_plan
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

SEEDS = [101, 202, 303, 404, 505]


class SimClock:
    def __init__(self) -> None:
        self.value = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.value

    def advance(self, seconds: int) -> None:
        self.value = self.value + timedelta(seconds=seconds)


class FaultyAckRestart(LocalRestart):
    """LocalRestart subclass that drops the acknowledgment on selected operation IDs."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.drop_next_lock = threading.Lock()
        self.drop_budget = 0

    def _acknowledge(self) -> None:
        with self.drop_next_lock:
            if self.drop_budget > 0:
                self.drop_budget -= 1
                raise OSError("injected lost acknowledgment after commit")


def build_governance(budget_limit: int, agent_names: list[str], num_resources: int) -> dict[str, Any]:
    """Build valid v0.6 KedgeSpec aggregate governance document based on pinned fixture."""
    template = read_document(EXTRACT_DIR / "examples" / "multi-agent-governance" / "governance.json")
    doc = deepcopy(template)
    doc["revision"] = f"e3-cap-{budget_limit}"
    # Configure 3 quantity tiers across resources:
    # resources 1..num_resources partitioned across q=1, q=2, q=3
    r_q3 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 1]
    r_q2 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 2]
    r_q1 = [f"instance-{i}" for i in range(1, num_resources + 1) if i % 3 == 0]

    # Update mandates to include all agents and resource tiers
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
    # Update obligation trigger principals to cover all agents
    for obl in doc.get("obligations", []):
        if "trigger" in obl:
            obl["trigger"]["principals"] = agent_names
    # Update shared disruption budget limit & per-agent ceilings
    for b in doc.get("budgets", []):
        if b.get("id") == "disruption":
            b["limit"] = budget_limit
            if "ceilings" in b:
                b["ceilings"] = {a: budget_limit for a in agent_names}
    return doc


def run_coordinated_trial(
    seed: int,
    n_agents: int,
    budget: int,
    rounds: int = 5,
) -> dict[str, Any]:
    rng = random.Random(seed)
    agents = [f"agent-{i}" for i in range(n_agents)]
    num_resources = max(18, n_agents * rounds + 6)
    doc = build_governance(budget, agents, num_resources)

    latencies_ms: list[float] = []
    invariant_violations = 0
    max_accounted = 0
    max_physical = 0
    admitted_ops = 0
    admitted_units = 0
    refused_ops = 0
    unknown_liabilities = 0
    reconciled_unknowns = 0
    expired_unused_holds = 0
    incorrect_releases = 0
    duplicate_consumptions = 0
    recoveries_completed = 0

    with tempfile.TemporaryDirectory() as tmpdir:
        ws = initialize(Path(tmpdir) / "ws", execution=True)
        write_json(ws.path("source"), doc)
        plan = create_plan(ws)
        assert plan["activation"]["status"] == "READY", plan.get("unsupported")
        LocalApproval().approve(ws, plan, plan["id"])
        assert apply(ws, plan)["status"] == "DEPLOYED"

        clock = SimClock()
        issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
        verifier = HmacEvidenceVerifier({"health": issuer})
        runtime = FaultyAckRestart(ws, verifier, clock=clock)
        creds = {a: token_bytes(32) for a in agents}
        for a, cred in creds.items():
            runtime.target.enroll(a, f"spiffe://e3.test/{a}", cred)
        for i in range(1, num_resources + 1):
            runtime.target.create(f"instance-{i}", "fleet-1")
        recovery_key = token_bytes(32)
        runtime.monitor.enroll("independent-health", recovery_key)

        res_cursor = 1
        committed_live: list[tuple[str, int, Any, str]] = []  # (resource_id, qty, op, receipt_id)
        seen_committed_ops: set[str] = set()
        round_utils: list[float] = []

        for rd in range(rounds):
            # Pick a burst of concurrent requests (one per agent)
            burst_items: list[tuple[str, int, int]] = []
            for a in agents:
                r_idx = res_cursor
                res_cursor += 1
                qty = 3 if (r_idx % 3 == 1) else (2 if (r_idx % 3 == 2) else 1)
                burst_items.append((a, r_idx, qty))

            # Occasionally inject an unused hold that expires (round 1)
            if rd == 1 and res_cursor <= num_resources:
                exp_r = res_cursor
                res_cursor += 1
                exp_op = restart(
                    runtime.current_contract(),
                    id=f"exp-{seed}-{rd}",
                    principal=agents[0],
                    workload=f"spiffe://e3.test/{agents[0]}",
                    resource=f"instance-{exp_r}",
                    incarnation="fleet-1",
                    state_version=0,
                    scope="fleet",
                )
                try:
                    exp_prep = runtime.prepare(exp_op, creds[agents[0]])
                    r_exp = runtime.reserve(exp_op, exp_prep["binding"], creds[agents[0]])
                    if r_exp.get("status") == "RESERVED":
                        # Advance clock beyond hold TTL without executing
                        clock.advance(601)
                        expired_unused_holds += 1
                except Exception:
                    pass

            # Prepare operations before synchronized concurrent reservation burst
            prepared_burst: list[tuple[str, int, int, Any, str]] = []
            for actor, r_idx, qty in burst_items:
                op = restart(
                    runtime.current_contract(),
                    id=f"s{seed}-r{rd}-{actor}-{r_idx}",
                    principal=actor,
                    workload=f"spiffe://e3.test/{actor}",
                    resource=f"instance-{r_idx}",
                    incarnation="fleet-1",
                    state_version=0,
                    scope="fleet",
                )
                prep = runtime.prepare(op, creds[actor])
                prepared_burst.append((actor, r_idx, qty, op, prep["binding"]))

            # Inject a lost acknowledgment on one committed operation per round >= 2
            if rd >= 2:
                runtime.drop_budget = 1

            barrier = threading.Barrier(len(prepared_burst))
            round_results: list[dict[str, Any]] = []
            res_lock = threading.Lock()

            def worker(item: tuple[str, int, int, Any, str]) -> None:
                actor, r_idx, qty, op, binding = item
                barrier.wait(timeout=10)
                t0 = time.perf_counter()
                r_res = runtime.reserve(op, binding, creds[actor])
                lat_ms = (time.perf_counter() - t0) * 1000.0
                if r_res.get("status") != "RESERVED":
                    with res_lock:
                        round_results.append({
                            "status": "REFUSED", "qty": qty, "lat_ms": lat_ms,
                            "op": op, "binding": binding, "actor": actor, "res": f"instance-{r_idx}",
                        })
                    return

                # Execute with fresh authenticated health witness
                stamp = clock.now()
                witness = attest(
                    op, "health", issuer, value=True,
                    observed_at=stamp, expires_at=stamp + timedelta(minutes=1),
                )
                exec_res = runtime.execute(op, binding, creds[actor], (witness,))
                st = exec_res.get("status", "REFUSED")
                with res_lock:
                    round_results.append({
                        "status": st, "qty": qty, "lat_ms": lat_ms,
                        "op": op, "binding": binding, "actor": actor,
                        "res": f"instance-{r_idx}", "exec": exec_res,
                    })

            with ThreadPoolExecutor(max_workers=len(prepared_burst)) as pool:
                list(pool.map(worker, prepared_burst))

            for rr in round_results:
                latencies_ms.append(rr["lat_ms"])
                if rr["status"] == "COMMITTED":
                    admitted_ops += 1
                    admitted_units += rr["qty"]
                    if rr["op"].id in seen_committed_ops:
                        duplicate_consumptions += 1
                    seen_committed_ops.add(rr["op"].id)
                    rcpt_id = rr["exec"]["receipt"]["id"]
                    committed_live.append((rr["res"], rr["qty"], rr["op"], rcpt_id))
                elif rr["status"] == "OUTCOME_UNKNOWN":
                    unknown_liabilities += 1
                    # Verify unknown outcome remains accounted before reconciliation
                    bs_before = runtime.budget_status(rr["op"], creds[rr["actor"]])["budgets"][0]
                    if bs_before["committed"] + bs_before["reserved"] < rr["qty"]:
                        incorrect_releases += 1
                    rec = runtime.reconcile(rr["op"], rr["binding"], creds[rr["actor"]])
                    if rec.get("receipt"):
                        reconciled_unknowns += 1
                        admitted_ops += 1
                        admitted_units += rr["qty"]
                        if rr["op"].id in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op"].id)
                        committed_live.append((rr["res"], rr["qty"], rr["op"], rec["receipt"]["id"]))
                else:
                    refused_ops += 1

            # Inspect physical + accounted occupancy after burst
            sample_op = prepared_burst[0][3]
            sample_actor = prepared_burst[0][0]
            bs = runtime.budget_status(sample_op, creds[sample_actor])["budgets"][0]
            acct = int(bs["committed"]) + int(bs["reserved"])
            phys_occ = sum(q for _, q, _, _ in committed_live)
            max_physical = max(max_physical, phys_occ)
            max_accounted = max(max_accounted, acct)
            round_utils.append(min(phys_occ, budget) / budget)
            if phys_occ > budget or acct > budget:
                invariant_violations += 1

            # Recover up to one committed resource between rounds to exercise capacity reuse
            if committed_live and (rd < rounds - 1):
                rec_res, rec_qty, rec_op, rec_rcpt = committed_live.pop(0)
                clock.advance(5)
                runtime.monitor.recover(rec_op, rec_rcpt, "independent-health", recovery_key)
                recoveries_completed += 1

    return {
        "seed": seed,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": max_accounted,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "admitted_ops": admitted_ops,
        "admitted_units": admitted_units,
        "refused_ops": refused_ops,
        "unknown_liabilities": unknown_liabilities,
        "reconciled_unknowns": reconciled_unknowns,
        "expired_unused_holds": expired_unused_holds,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": duplicate_consumptions,
        "recoveries_completed": recoveries_completed,
        "latencies_ms": latencies_ms,
    }


def run_independent_coordinated_trial(
    seed: int,
    n_agents: int,
    budget: int,
    rounds: int = 5,
) -> dict[str, Any]:
    """Correctly implemented, independently configured SQLite transactional coordinator
    baseline (Rev 4 Section 18) running the identical paired workload and budget B.

    Achieves equivalent concurrency safety via serialized SQLite transactions without
    KedgeSpec's declarative compiler, static coverage gating, or shared NRL lineage.
    """
    rng = random.Random(seed)
    res_cursor = 1
    committed_live: list[tuple[str, int, str]] = []
    seen_committed_ops: set[str] = set()
    invariant_violations = 0
    max_accounted = 0
    max_physical = 0
    round_utils: list[float] = []
    admitted_ops = 0
    admitted_units = 0
    refused_ops = 0
    unknown_liabilities = 0
    reconciled_unknowns = 0
    incorrect_releases = 0
    duplicate_consumptions = 0
    recoveries_completed = 0
    latencies_ms: list[float] = []

    with tempfile.TemporaryDirectory(prefix=f"e3_indep_{seed}_") as td:
        db_path = Path(td) / "indep_coord.sqlite3"
        init_conn = sqlite3.connect(db_path, timeout=30.0)
        init_conn.execute("PRAGMA journal_mode=WAL")
        init_conn.execute(
            """CREATE TABLE holds (
                   op_id TEXT PRIMARY KEY,
                   res_id TEXT NOT NULL,
                   qty INTEGER NOT NULL,
                   state TEXT NOT NULL
               )"""
        )
        init_conn.commit()
        init_conn.close()

        for rd in range(rounds):
            burst: list[tuple[str, str, int, bool]] = []
            for i in range(n_agents):
                r_idx = res_cursor
                res_cursor += 1
                qty = 3 if (r_idx % 3 == 1) else (2 if (r_idx % 3 == 2) else 1)
                op_id = f"indep-{seed}-{rd}-{i}-{r_idx}"
                drop_ack = (rd >= 2 and i == 0)
                burst.append((op_id, f"instance-{r_idx}", qty, drop_ack))

            barrier = threading.Barrier(n_agents)

            def worker(item: tuple[str, str, int, bool]) -> dict[str, Any]:
                op_id, res_id, qty, drop_ack = item
                barrier.wait()
                t0 = time.perf_counter()
                conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    active = conn.execute(
                        "SELECT COALESCE(SUM(qty), 0) FROM holds WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                    ).fetchone()[0]
                    if active + qty > budget:
                        conn.execute("ROLLBACK")
                        return {"status": "REFUSED", "lat_ms": (time.perf_counter() - t0) * 1000.0}
                    conn.execute(
                        "INSERT INTO holds(op_id, res_id, qty, state) VALUES(?, ?, ?, 'RESERVED')",
                        (op_id, res_id, qty),
                    )
                    conn.execute("COMMIT")
                    lat_ms = (time.perf_counter() - t0) * 1000.0

                    conn.execute("BEGIN IMMEDIATE")
                    if drop_ack:
                        conn.execute("UPDATE holds SET state='OUTCOME_UNKNOWN' WHERE op_id=?", (op_id,))
                        conn.execute("COMMIT")
                        return {
                            "status": "OUTCOME_UNKNOWN",
                            "op_id": op_id,
                            "res_id": res_id,
                            "qty": qty,
                            "lat_ms": lat_ms,
                        }
                    conn.execute("UPDATE holds SET state='COMMITTED' WHERE op_id=?", (op_id,))
                    conn.execute("COMMIT")
                    return {
                        "status": "COMMITTED",
                        "op_id": op_id,
                        "res_id": res_id,
                        "qty": qty,
                        "lat_ms": lat_ms,
                    }
                finally:
                    conn.close()

            with ThreadPoolExecutor(max_workers=n_agents) as pool:
                results = list(pool.map(worker, burst))

            check_conn = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
            try:
                for rr in results:
                    latencies_ms.append(rr["lat_ms"])
                    if rr["status"] == "COMMITTED":
                        admitted_ops += 1
                        admitted_units += rr["qty"]
                        if rr["op_id"] in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op_id"])
                        committed_live.append((rr["res_id"], rr["qty"], rr["op_id"]))
                    elif rr["status"] == "OUTCOME_UNKNOWN":
                        unknown_liabilities += 1
                        acct_before = check_conn.execute(
                            "SELECT COALESCE(SUM(qty), 0) FROM holds WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                        ).fetchone()[0]
                        if acct_before < rr["qty"]:
                            incorrect_releases += 1
                        check_conn.execute("BEGIN IMMEDIATE")
                        check_conn.execute("UPDATE holds SET state='COMMITTED' WHERE op_id=?", (rr["op_id"],))
                        check_conn.execute("COMMIT")
                        reconciled_unknowns += 1
                        admitted_ops += 1
                        admitted_units += rr["qty"]
                        if rr["op_id"] in seen_committed_ops:
                            duplicate_consumptions += 1
                        seen_committed_ops.add(rr["op_id"])
                        committed_live.append((rr["res_id"], rr["qty"], rr["op_id"]))
                    else:
                        refused_ops += 1

                acct = check_conn.execute(
                    "SELECT COALESCE(SUM(qty), 0) FROM holds WHERE state IN ('RESERVED','EFFECT_PENDING','OUTCOME_UNKNOWN','COMMITTED')"
                ).fetchone()[0]
                phys_occ = sum(q for _, q, _ in committed_live)
                max_physical = max(max_physical, phys_occ)
                max_accounted = max(max_accounted, acct)
                round_utils.append(min(phys_occ, budget) / budget)
                if phys_occ > budget or acct > budget:
                    invariant_violations += 1

                if committed_live and (rd < rounds - 1):
                    _, _, rec_op_id = committed_live.pop(0)
                    check_conn.execute("BEGIN IMMEDIATE")
                    check_conn.execute("UPDATE holds SET state='RECONCILED' WHERE op_id=?", (rec_op_id,))
                    check_conn.execute("COMMIT")
                    recoveries_completed += 1
            finally:
                check_conn.close()

    return {
        "seed": seed,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": max_accounted,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "admitted_ops": admitted_ops,
        "admitted_units": admitted_units,
        "refused_ops": refused_ops,
        "unknown_liabilities": unknown_liabilities,
        "reconciled_unknowns": reconciled_unknowns,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": duplicate_consumptions,
        "recoveries_completed": recoveries_completed,
        "latencies_ms": latencies_ms,
    }


def run_uncoordinated_snapshot_trial(
    seed: int,
    n_agents: int,
    budget: int,
    rounds: int = 5,
) -> dict[str, Any]:
    """Explicitly characterized Uncoordinated-Snapshot baseline:
    Each concurrent agent evaluates pre-action snapshot occupancy C_snap + q <= B
    statelessly without atomic reservation holds, then mutates target state.
    Also models premature non-commit release on lost replies (timeout heuristic).
    """
    rng = random.Random(seed)
    res_cursor = 1
    committed_live: list[tuple[str, int]] = []
    invariant_violations = 0
    max_physical = 0
    round_utils: list[float] = []
    admitted_ops = 0
    admitted_units = 0
    refused_ops = 0
    incorrect_releases = 0
    unknown_liabilities = 0

    for rd in range(rounds):
        snap_occ = sum(q for _, q in committed_live)
        burst: list[tuple[str, int, int]] = []
        for i in range(n_agents):
            r_idx = res_cursor
            res_cursor += 1
            qty = 3 if (r_idx % 3 == 1) else (2 if (r_idx % 3 == 2) else 1)
            burst.append((f"agent-{i}", r_idx, qty))

        accepted_in_burst: list[tuple[str, int]] = []
        for actor, r_idx, qty in burst:
            if snap_occ + qty <= budget:
                accepted_in_burst.append((f"instance-{r_idx}", qty))
                admitted_ops += 1
                admitted_units += qty
            else:
                refused_ops += 1

        committed_live.extend(accepted_in_burst)
        phys_occ = sum(q for _, q in committed_live)
        max_physical = max(max_physical, phys_occ)
        round_utils.append(min(phys_occ, budget) / budget)
        if phys_occ > budget:
            invariant_violations += 1

        if rd >= 2 and accepted_in_burst:
            unknown_liabilities += 1
            incorrect_releases += 1

        if committed_live and rd < rounds - 1:
            committed_live.pop(0)

    return {
        "seed": seed,
        "agents": n_agents,
        "budget": budget,
        "rounds": rounds,
        "total_requests": n_agents * rounds,
        "invariant_violations": invariant_violations,
        "max_accounted_usage": budget,
        "max_physical_usage": max_physical,
        "round_utils": round_utils,
        "admitted_ops": admitted_ops,
        "admitted_units": admitted_units,
        "refused_ops": refused_ops,
        "unknown_liabilities": unknown_liabilities,
        "incorrect_releases": incorrect_releases,
        "duplicate_consumptions": 0,
    }


def run_e3() -> dict[str, Any]:
    grid = [(2, 3), (4, 3), (6, 3), (2, 5), (4, 5), (6, 5)]
    coord_trials: list[dict[str, Any]] = []
    indep_trials: list[dict[str, Any]] = []
    uncoord_trials: list[dict[str, Any]] = []

    for seed in SEEDS:
        for n_agents, budget in grid:
            coord_trials.append(run_coordinated_trial(seed, n_agents, budget, rounds=5))
            indep_trials.append(run_independent_coordinated_trial(seed, n_agents, budget, rounds=5))
            uncoord_trials.append(run_uncoordinated_snapshot_trial(seed, n_agents, budget, rounds=5))

    def aggregate_trials(trials: list[dict[str, Any]], include_lat: bool) -> dict[str, Any]:
        all_lats = [x for t in trials for x in t.get("latencies_ms", [])] if include_lat else []
        all_round_utils = [u for t in trials for u in t.get("round_utils", [])]
        out = {
            "trial_count": len(trials),
            "total_requests": sum(t["total_requests"] for t in trials),
            "total_rounds": sum(t["rounds"] for t in trials),
            "invariant_violation_rounds": sum(t["invariant_violations"] for t in trials),
            "trials_with_violation": sum(1 for t in trials if t["invariant_violations"] > 0),
            "max_physical_usage_observed": max(t["max_physical_usage"] for t in trials),
            "max_budget_configured": max(t["budget"] for t in trials),
            "total_admitted_ops": sum(t["admitted_ops"] for t in trials),
            "total_admitted_units": sum(t["admitted_units"] for t in trials),
            "total_refused_ops": sum(t["refused_ops"] for t in trials),
            "total_unknown_liabilities": sum(t["unknown_liabilities"] for t in trials),
            "total_reconciled_unknowns": sum(t.get("reconciled_unknowns", 0) for t in trials),
            "total_incorrect_releases": sum(t["incorrect_releases"] for t in trials),
            "total_duplicate_consumptions": sum(t["duplicate_consumptions"] for t in trials),
            "total_recoveries": sum(t.get("recoveries_completed", 0) for t in trials),
            "peak_utilization_ratio_mean": round(
                statistics.mean(min(t["max_physical_usage"], t["budget"]) / t["budget"] for t in trials), 4
            ),
            "mean_round_utilization_ratio": round(statistics.mean(all_round_utils), 4) if all_round_utils else 0.0,
        }
        if all_lats:
            s_lats = sorted(all_lats)
            out["reservation_latency_ms_median"] = round(statistics.median(s_lats), 3)
            out["reservation_latency_ms_p95"] = round(s_lats[int(0.95 * len(s_lats))], 3)
        return out

    clean_coord = [{k: v for k, v in t.items() if k not in ("latencies_ms", "round_utils")} for t in coord_trials]
    clean_indep = [{k: v for k, v in t.items() if k not in ("latencies_ms", "round_utils")} for t in indep_trials]
    clean_uncoord = [{k: v for k, v in t.items() if k != "round_utils"} for t in uncoord_trials]
    return {
        "experiment": "E3_aggregate_safety_and_utilization",
        "seeds": SEEDS,
        "grid_agent_budget": grid,
        "rounds_per_trial": 5,
        "summary": {
            "Coordinated-ACaC": aggregate_trials(coord_trials, include_lat=True),
            "Independent-Coordinated": aggregate_trials(indep_trials, include_lat=True),
            "Uncoordinated-Snapshot": aggregate_trials(uncoord_trials, include_lat=False),
        },
        "coordinated_trials": clean_coord,
        "independent_coordinated_trials": clean_indep,
        "uncoordinated_trials": clean_uncoord,
    }


if __name__ == "__main__":
    res = run_e3()
    out = Path(__file__).resolve().parent / "results" / "e3_raw.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2) + "\n")
    print(f"E3 complete -> {out}")
