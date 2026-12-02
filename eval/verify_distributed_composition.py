"""Bounded explicit-state BFS model checker for ACaC distributed & global safety composition.

Addresses two formal verification boundaries highlighted in peer review:
  1. Model A (Cross-Plane Option A Revocation Barrier + Split-Store Single-Use Crash +
     Verify-Fence-Reissue Automated Recovery): Exhaustively explores asynchronous
     interleavings across Control, Target single-use store (`target_single_use.sqlite`),
     Target commit store (`target.sqlite`), Target fence store (`fenced_ops`),
     reordered/retried network witnesses, and asynchronous SIGKILL crashes on both
     Control and Target (including the exact split-store window between CONSUMED
     and committed_ops). Verifies 6 safety invariants + catches 5/5 injected defects.
  2. Model B (Unified Mode-Indexed Global Safety Composition over
     T_modeled = T_effect U T_env^mod U T_gov^mod): Exhaustively composes Theorem 2
     (NEC-mediated protected effects) with Proposition 3 (dynamic-capacity draining
     reservations) and modeled target physical occupancy/recovery across both
     reject-mode and drain-mode capacity contraction. Verifies global state-and-action
     safety across all three transition classes + catches 3/3 injected defects.

Scope note: This is exhaustive finite-domain explicit-state BFS model checking
(complementary to the pen-and-paper proofs of Lemma 1, Theorem 1, Theorem 2, and
Proposition 3), not unbounded mechanized theorem proving in Lean or TLA+.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any


# ======================================================================
# Model A: Cross-Plane Option A Barrier & Split-Store Crash Composition
# ======================================================================


@dataclass(frozen=True)
class ModelAState:
    ctrl_epoch: int  # 1 (active) or 2 (revoked)
    ctrl_msid: int  # 1 (initial mandatory semantics) or 2 (mandatory rollover)
    barrier_state: str  # "IDLE" | "PENDING" | "ACKED"
    ctrl_crashed: bool
    target_epoch: int  # 1 or 2
    target_msid: int  # 1 or 2
    target_crashed: bool
    su_e1: str  # "AVAIL" | "CONSUMED"
    su_e2: str  # "AVAIL" | "CONSUMED"
    comm_op1: int  # count of commits for op1 (0, 1, or 2 under mutant)
    comm_op2: int  # count of commits for op2 (0, 1, or 2 under mutant)
    fenced_op1: bool
    fenced_op2: bool
    # Active in-flight split-store window after Store-1 CONSUMED and before Store-2 commit:
    # None or (op_id, token_id, alpha_val, alpha_fence, msid)
    target_mid: tuple[str, str, int, int, int] | None
    # Network pool of issued witnesses: frozenset of (op_id, token_id, alpha_val, alpha_fence, msid)
    net_witnesses: frozenset[tuple[str, str, int, int, int]]
    reissue_count: int  # 0 or 1
    revoke_acked: bool  # True once Option A barrier returned 200 OK to revoker


def _explore_model_a(*, mutant: str | None = None) -> dict[str, Any]:
    """Exhaustively BFS-check Model A; optionally inject one of 6 protocol defects."""
    init = ModelAState(
        ctrl_epoch=1,
        ctrl_msid=1,
        barrier_state="IDLE",
        ctrl_crashed=False,
        target_epoch=1,
        target_msid=1,
        target_crashed=False,
        su_e1="AVAIL",
        su_e2="AVAIL",
        comm_op1=0,
        comm_op2=0,
        fenced_op1=False,
        fenced_op2=False,
        target_mid=None,
        net_witnesses=frozenset(),
        reissue_count=0,
        revoke_acked=False,
    )

    visited: set[ModelAState] = {init}
    queue: deque[ModelAState] = deque([init])
    transitions_checked = 0
    violations: list[dict[str, Any]] = []
    invariant_checks = {
        "S1_revocation_and_msid_linearization": 0,
        "S2_barrier_crash_recovery": 0,
        "S3_single_use_exclusivity": 0,
        "S4_split_store_fail_closed": 0,
        "S5_logical_intent_at_most_once": 0,
        "S6_fence_commit_disjointness": 0,
    }
    split_store_crashes_explored = 0
    reissue_recoveries_explored = 0
    ctrl_crash_recoveries_explored = 0
    target_crash_recoveries_explored = 0

    def _record_violation(inv: str, label: str, s: ModelAState, nxt: ModelAState) -> None:
        if len(violations) < 10:
            violations.append(
                {
                    "invariant": inv,
                    "transition": label,
                    "from_state": repr(s),
                    "to_state": repr(nxt),
                }
            )

    def _check_state_and_edge(
        label: str,
        s: ModelAState,
        nxt: ModelAState,
        committed_w: tuple[str, str, int, int, int] | None = None,
    ) -> None:
        # S1: Revocation linearization, validated-epoch binding, and mandatory msid matching
        invariant_checks["S1_revocation_and_msid_linearization"] += 1
        if committed_w is not None:
            _op, _tok, a_val, a_fence, w_msid = committed_w
            if s.revoke_acked and a_val < 2:
                _record_violation("S1_revocation_and_msid_linearization", label, s, nxt)
            if a_val != a_fence or a_fence < s.target_epoch:
                _record_violation("S1_revocation_and_msid_linearization", label, s, nxt)
            if w_msid != s.target_msid:
                _record_violation("S1_revocation_and_msid_linearization", label, s, nxt)
            if s.ctrl_epoch == 2 and s.barrier_state == "ACKED" and a_val < 2:
                _record_violation("S1_revocation_and_msid_linearization", label, s, nxt)

        # S2: Barrier crash-recovery consistency (never ACK while target < 2; no epoch/msid rollback)
        invariant_checks["S2_barrier_crash_recovery"] += 1
        if nxt.revoke_acked and nxt.target_epoch < 2:
            _record_violation("S2_barrier_crash_recovery", label, s, nxt)
        if (
            nxt.ctrl_epoch < s.ctrl_epoch
            or nxt.target_epoch < s.target_epoch
            or nxt.ctrl_msid < s.ctrl_msid
            or nxt.target_msid < s.target_msid
        ):
            _record_violation("S2_barrier_crash_recovery", label, s, nxt)

        # S3: Single-use exclusivity per token
        invariant_checks["S3_single_use_exclusivity"] += 1
        if nxt.comm_op1 > 1 or nxt.comm_op2 > 1:
            _record_violation("S3_single_use_exclusivity", label, s, nxt)

        # S4: Split-store crash fail-closed (burned E1 without reissue never double-commits)
        invariant_checks["S4_split_store_fail_closed"] += 1
        if s.su_e1 == "CONSUMED" and s.target_mid is None and s.comm_op1 == 0 and nxt.comm_op1 > 0:
            _record_violation("S4_split_store_fail_closed", label, s, nxt)

        # S5: Logical intent at-most-once across Verify-Fence-Reissue
        invariant_checks["S5_logical_intent_at_most_once"] += 1
        if (nxt.comm_op1 + nxt.comm_op2) > 1:
            _record_violation("S5_logical_intent_at_most_once", label, s, nxt)

        # S6: Terminal fence / commit disjointness
        invariant_checks["S6_fence_commit_disjointness"] += 1
        if (nxt.fenced_op1 and nxt.comm_op1 > 0) or (nxt.fenced_op2 and nxt.comm_op2 > 0):
            _record_violation("S6_fence_commit_disjointness", label, s, nxt)

    def _push(
        label: str,
        s: ModelAState,
        nxt: ModelAState,
        committed_w: tuple[str, str, int, int, int] | None = None,
    ) -> None:
        nonlocal transitions_checked
        transitions_checked += 1
        _check_state_and_edge(label, s, nxt, committed_w)
        if nxt not in visited:
            visited.add(nxt)
            queue.append(nxt)

    while queue:
        s = queue.popleft()

        # 1. Control issues initial witness for (op1, E1) when active & not crashed
        if not s.ctrl_crashed and s.ctrl_epoch == 1 and s.barrier_state == "IDLE":
            w1 = ("op1", "E1", 1, 1, s.ctrl_msid)
            if w1 not in s.net_witnesses:
                _push(
                    f"ControlIssueWitness(op1,E1,msid={s.ctrl_msid})",
                    s,
                    ModelAState(**{**s.__dict__, "net_witnesses": s.net_witnesses | {w1}}),
                )

        # Mutant M2: Attacker/faulty proxy pairs stale alpha_val=1 with new alpha_fence=2
        if mutant == "M2_fence_only_no_val_binding" and s.target_epoch == 2:
            w_stale_fence = ("op1", "E1", 1, 2, s.target_msid)
            if w_stale_fence not in s.net_witnesses:
                _push(
                    "ForgeStaleValNewFence(op1,E1)",
                    s,
                    ModelAState(**{**s.__dict__, "net_witnesses": s.net_witnesses | {w_stale_fence}}),
                )

        # 1b. Mandatory governance rollover (ctrl_msid: 1 -> 2) and async Target adoption
        if not s.ctrl_crashed and s.ctrl_msid == 1:
            _push(
                "ControlRolloverMsid(1->2)",
                s,
                ModelAState(**{**s.__dict__, "ctrl_msid": 2}),
            )
        if not s.target_crashed and s.ctrl_msid == 2 and s.target_msid == 1:
            if s.target_mid is None:
                _push(
                    "TargetAdoptMsid(1->2)",
                    s,
                    ModelAState(**{**s.__dict__, "target_msid": 2}),
                )

        # 2. Control begins Option A revocation barrier (durably records BARRIER_PENDING)
        if not s.ctrl_crashed and s.ctrl_epoch == 1 and s.barrier_state == "IDLE":
            if mutant == "M1_async_revoke_no_barrier":
                _push(
                    "ControlAsyncRevokeNoBarrier",
                    s,
                    ModelAState(
                        **{**s.__dict__, "ctrl_epoch": 2, "barrier_state": "ACKED", "revoke_acked": True}
                    ),
                )
            else:
                _push(
                    "ControlBeginRevokeBarrier",
                    s,
                    ModelAState(**{**s.__dict__, "ctrl_epoch": 2, "barrier_state": "PENDING"}),
                )

        # 3. Target synchronizes revocation epoch (Option A barrier RPC).
        # Target holds a SQLite BEGIN IMMEDIATE write lock on target.sqlite across single-use
        # consumption and committed_ops insertion, serializing revocation against in-flight
        # commit (requiring target_mid is None) unless a Target SIGKILL aborts Store 2.
        if not s.target_crashed and s.barrier_state == "PENDING" and s.target_epoch < 2:
            if s.target_mid is None or mutant == "M6_unlocked_split_store_revoke_race":
                _push(
                    "TargetSyncRevokeEpoch",
                    s,
                    ModelAState(**{**s.__dict__, "target_epoch": 2}),
                )

        # 4. Control completes Option A revocation barrier after Target ACK
        if not s.ctrl_crashed and s.barrier_state == "PENDING" and s.target_epoch >= 2:
            _push(
                "ControlCompleteRevokeBarrier",
                s,
                ModelAState(**{**s.__dict__, "barrier_state": "ACKED", "revoke_acked": True}),
            )

        # 5. Control SIGKILL crash & durable restart reconciliation
        if not s.ctrl_crashed:
            _push(
                "ControlSIGKILL",
                s,
                ModelAState(**{**s.__dict__, "ctrl_crashed": True}),
            )
        else:
            ctrl_crash_recoveries_explored += 1
            if mutant == "M5_lost_barrier_pending_on_crash" and s.barrier_state == "PENDING":
                _push(
                    "ControlRestartLostPending",
                    s,
                    ModelAState(
                        **{**s.__dict__, "ctrl_crashed": False, "ctrl_epoch": 1, "barrier_state": "IDLE"}
                    ),
                )
            else:
                _push(
                    "ControlRestartDurableReconcile",
                    s,
                    ModelAState(**{**s.__dict__, "ctrl_crashed": False}),
                )

        # 5b. Target SIGKILL crash (idle or mid-split-store!) & durable restart
        if not s.target_crashed:
            if s.target_mid is not None:
                split_store_crashes_explored += 1
                _push(
                    f"TargetSplitStoreSIGKILL({s.target_mid[0]},{s.target_mid[1]})",
                    s,
                    ModelAState(**{**s.__dict__, "target_crashed": True, "target_mid": None}),
                )
            else:
                _push(
                    "TargetIdleSIGKILL",
                    s,
                    ModelAState(**{**s.__dict__, "target_crashed": True}),
                )
        else:
            target_crash_recoveries_explored += 1
            _push(
                "TargetRestartDurable",
                s,
                ModelAState(**{**s.__dict__, "target_crashed": False}),
            )

        # 6. Target Store-1 step: Verify witness & atomically consume single-use token
        if not s.target_crashed and s.target_mid is None:
            for w in sorted(s.net_witnesses):
                op, tok, a_val, a_fence, w_msid = w
                is_fenced = s.fenced_op1 if op == "op1" else s.fenced_op2
                is_comm = s.comm_op1 > 0 if op == "op1" else s.comm_op2 > 0
                su_state = s.su_e1 if tok == "E1" else s.su_e2

                if mutant == "M2_fence_only_no_val_binding":
                    epoch_ok = (a_fence == s.target_epoch)
                else:
                    epoch_ok = (a_val == a_fence == s.target_epoch)

                if not epoch_ok or w_msid != s.target_msid or is_fenced:
                    continue
                if is_comm:
                    continue

                if su_state == "AVAIL":
                    su_field = "su_e1" if tok == "E1" else "su_e2"
                    _push(
                        f"TargetConsumeSingleUse({op},{tok})",
                        s,
                        ModelAState(**{**s.__dict__, su_field: "CONSUMED", "target_mid": w}),
                    )
                elif mutant == "M4_non_atomic_single_use":
                    _push(
                        f"TargetNonAtomicDoubleConsume({op},{tok})",
                        s,
                        ModelAState(**{**s.__dict__, "target_mid": w}),
                    )

        # 7. Target Store-2 step: Complete commit
        if not s.target_crashed and s.target_mid is not None:
            w = s.target_mid
            op, tok, _av, _af, _ms = w
            comm_field = "comm_op1" if op == "op1" else "comm_op2"
            nxt_count = (s.comm_op1 if op == "op1" else s.comm_op2) + 1
            _push(
                f"TargetCommitStore2({op},{tok})",
                s,
                ModelAState(**{**s.__dict__, comm_field: nxt_count, "target_mid": None}),
                committed_w=w,
            )

        # 8. Terminal non-commit fencing of uncommitted op1
        if (
            not s.target_crashed
            and not s.fenced_op1
            and s.comm_op1 == 0
            and s.target_mid is None
            and s.su_e1 == "CONSUMED"
        ):
            _push(
                "TargetFenceUncommitted(op1)",
                s,
                ModelAState(**{**s.__dict__, "fenced_op1": True}),
            )

        # 9. Verify-Fence-Reissue Automated Recovery Protocol (Question 3)
        if (
            not s.ctrl_crashed
            and not s.target_crashed
            and s.ctrl_epoch == 1
            and s.barrier_state == "IDLE"
            and s.reissue_count == 0
            and s.su_e1 == "CONSUMED"
            and s.comm_op1 == 0
        ):
            w2 = ("op2", "E2", 1, 1, s.ctrl_msid)
            if mutant == "M3_reissue_without_fence":
                if w2 not in s.net_witnesses:
                    _push(
                        "DefectiveReissueWithoutFence(op2,E2)",
                        s,
                        ModelAState(
                            **{
                                **s.__dict__,
                                "reissue_count": 1,
                                "net_witnesses": s.net_witnesses | {w2},
                            }
                        ),
                    )
            else:
                if s.target_mid is None and w2 not in s.net_witnesses:
                    reissue_recoveries_explored += 1
                    _push(
                        "VerifyFenceReissue(op1->op2,E2)",
                        s,
                        ModelAState(
                            **{
                                **s.__dict__,
                                "fenced_op1": True,
                                "reissue_count": 1,
                                "net_witnesses": s.net_witnesses | {w2},
                            }
                        ),
                    )

        # Mutant M4: concurrent race double-commit on op1
        if mutant == "M4_non_atomic_single_use" and not s.target_crashed and s.comm_op1 == 1 and s.target_mid is None:
            for w in sorted(s.net_witnesses):
                if w[0] == "op1" and w[2] == w[3] == s.target_epoch and w[4] == s.target_msid:
                    _push(
                        "TargetRaceSecondCommit(op1,E1)",
                        s,
                        ModelAState(**{**s.__dict__, "comm_op1": 2}),
                        committed_w=w,
                    )
                    break

    return {
        "mutant": mutant or "clean",
        "states_explored": len(visited),
        "transitions_checked": transitions_checked,
        "violations_count": len(violations),
        "sample_violations": violations[:3],
        "invariant_checks": invariant_checks,
        "split_store_crashes_explored": split_store_crashes_explored,
        "reissue_recoveries_explored": reissue_recoveries_explored,
        "ctrl_crash_recoveries_explored": ctrl_crash_recoveries_explored,
        "target_crash_recoveries_explored": target_crash_recoveries_explored,
        "passed": len(violations) == 0,
    }


# ======================================================================
# Model B: Unified Mode-Indexed Global Safety over T_effect U T_env^mod U T_gov^mod
# ======================================================================


# Hold states for each of 2 bounded operations (op0: q=1, op1: q=2):
#   "NONE", "RESERVED", "PENDING", "UNKNOWN", "COMMITTED", "RELEASED", "RECONCILED"
OP_QUANTS = (1, 2)


@dataclass(frozen=True)
class ModelBState:
    B: int  # dynamic capacity in {0, 1, 2, 3}
    holds: tuple[str, str]  # states for op0 (q=1) and op1 (q=2)
    c_phys: int  # physical target occupancy
    phys_recovered: tuple[bool, bool]  # whether Target has durably established recovery receipt
    fenced: tuple[bool, bool]  # durable terminal non-commit fence on Target
    drain: bool  # draining mode flag (L > B)
    epoch: int  # authority epoch in {1, 2}


def _active_liability(holds: tuple[str, str]) -> int:
    active_states = {"RESERVED", "PENDING", "UNKNOWN", "COMMITTED"}
    return sum(q for st, q in zip(holds, OP_QUANTS) if st in active_states)


def _explore_model_b(*, contract_mode: str, mutant: str | None = None) -> dict[str, Any]:
    """Exhaustively BFS-check Unified Global Safety over T_effect U T_env^mod U T_gov^mod."""
    init = ModelBState(
        B=2,
        holds=("NONE", "NONE"),
        c_phys=0,
        phys_recovered=(False, False),
        fenced=(False, False),
        drain=False,
        epoch=1,
    )
    visited: set[ModelBState] = {init}
    queue: deque[ModelBState] = deque([init])
    transitions_checked = 0
    class_counts = {"T_effect": 0, "T_env_mod": 0, "T_gov_mod": 0}
    violations: list[dict[str, Any]] = []

    def _check(tr_class: str, label: str, s: ModelBState, nxt: ModelBState) -> None:
        L_s = _active_liability(s.holds)
        X_s = max(0, L_s - s.B)
        L_n = _active_liability(nxt.holds)
        X_n = max(0, L_n - nxt.B)

        errs: list[str] = []
        # Global physical correspondence: C_phys <= L
        if nxt.c_phys > L_n or nxt.c_phys < 0:
            errs.append(f"PHYSICAL_EXCEEDS_LIABILITY(C_phys={nxt.c_phys}, L={L_n})")
        # Mode consistency
        if nxt.drain != (L_n > nxt.B):
            errs.append(f"DRAIN_FLAG_INCONSISTENT(drain={nxt.drain}, L={L_n}, B={nxt.B})")
        # Normal-mode invariant: ~drain => C_phys <= L <= B
        if not nxt.drain and L_n > nxt.B:
            errs.append(f"NORMAL_MODE_CAP_EXCEEDED(L={L_n}, B={nxt.B})")
        # Reject-mode strong single-state global invariant: ALWAYS C_phys <= L <= B
        if contract_mode == "reject" and (nxt.drain or L_n > nxt.B or nxt.c_phys > nxt.B):
            errs.append(f"REJECT_MODE_GLOBAL_CAP_VIOLATED(C_phys={nxt.c_phys}, L={L_n}, B={nxt.B})")
        # Two-state action invariant: non-contraction steps never expand excess X
        if label != "CapContract" and X_n > X_s:
            errs.append(f"NON_CONTRACTION_EXPANDED_EXCESS(X:{X_s}->{X_n})")
        # Two-state action invariant: draining never increases liability L
        if s.drain and L_n > L_s:
            errs.append(f"DRAINING_INCREASED_LIABILITY(L:{L_s}->{L_n})")
        # Fence/commit disjointness
        for i in range(2):
            if nxt.fenced[i] and nxt.holds[i] == "COMMITTED":
                errs.append(f"FENCED_OP_COMMITTED(op={i})")

        if errs and len(violations) < 10:
            violations.append(
                {
                    "tr_class": tr_class,
                    "transition": label,
                    "errors": errs,
                    "from": repr(s),
                    "to": repr(nxt),
                }
            )

    def _push(tr_class: str, label: str, s: ModelBState, nxt: ModelBState) -> None:
        nonlocal transitions_checked
        transitions_checked += 1
        class_counts[tr_class] += 1
        _check(tr_class, label, s, nxt)
        if nxt not in visited:
            visited.add(nxt)
            queue.append(nxt)

    while queue:
        s = queue.popleft()
        L_s = _active_liability(s.holds)

        # ---- T_effect transitions (NEC-mediated) ----
        for i, q in enumerate(OP_QUANTS):
            st = s.holds[i]
            # Reserve(i, q)
            if st == "NONE" and s.epoch == 1:
                if mutant == "GM2_drain_admits_reserve":
                    # Defective: admits even while draining
                    allow_resv = (L_s + q <= s.B) or s.drain
                else:
                    allow_resv = (not s.drain) and (L_s + q <= s.B)
                if allow_resv:
                    nh = list(s.holds)
                    nh[i] = "RESERVED"
                    nh_t = (nh[0], nh[1])
                    L_n = _active_liability(nh_t)
                    _push(
                        "T_effect",
                        f"Reserve(op{i},q={q})",
                        s,
                        ModelBState(**{**s.__dict__, "holds": nh_t, "drain": L_n > s.B}),
                    )
            # BeginEffect(i)
            if st == "RESERVED":
                nh = list(s.holds)
                nh[i] = "PENDING"
                _push("T_effect", f"BeginEffect(op{i})", s, ModelBState(**{**s.__dict__, "holds": (nh[0], nh[1])}))
            # MarkUnknown(i)
            if st == "PENDING":
                nh = list(s.holds)
                nh[i] = "UNKNOWN"
                _push("T_effect", f"MarkUnknown(op{i})", s, ModelBState(**{**s.__dict__, "holds": (nh[0], nh[1])}))
            # Commit(i) from PENDING or unfenced UNKNOWN (increases physical occupancy by q)
            if st in ("PENDING", "UNKNOWN") and not s.fenced[i]:
                nh = list(s.holds)
                nh[i] = "COMMITTED"
                _push(
                    "T_effect",
                    f"Commit(op{i},q={q})",
                    s,
                    ModelBState(**{**s.__dict__, "holds": (nh[0], nh[1]), "c_phys": s.c_phys + q}),
                )

        # Mutant GM3: Out-of-band unmediated target write bypassing NEC (violating E1)
        if mutant == "GM3_unmediated_effect_bypass" and s.c_phys == 0:
            _push(
                "T_effect",
                "UnmediatedBypassWrite",
                s,
                ModelBState(**{**s.__dict__, "c_phys": s.c_phys + 1}),
            )

        # ---- T_env^mod transitions (modeled physical recovery & receipt issuance) ----
        for i, q in enumerate(OP_QUANTS):
            # Target physical recovery reduces C_phys and issues signed target_recovery_receipt
            if s.holds[i] == "COMMITTED" and not s.phys_recovered[i]:
                np_rec = list(s.phys_recovered)
                np_rec[i] = True
                _push(
                    "T_env_mod",
                    f"TargetPhysicalRecover(op{i})",
                    s,
                    ModelBState(
                        **{**s.__dict__, "c_phys": s.c_phys - q, "phys_recovered": (np_rec[0], np_rec[1])}
                    ),
                )
            # Coordinator Recover(i) upon verified signed recovery receipt
            if s.holds[i] == "COMMITTED":
                can_recover = True if mutant == "GM1_unverified_recover" else s.phys_recovered[i]
                if can_recover:
                    nh = list(s.holds)
                    nh[i] = "RECONCILED"
                    nh_t = (nh[0], nh[1])
                    L_n = _active_liability(nh_t)
                    _push(
                        "T_env_mod",
                        f"CoordinatorRecover(op{i})",
                        s,
                        ModelBState(**{**s.__dict__, "holds": nh_t, "drain": L_n > s.B}),
                    )

        # ---- T_gov_mod transitions (releases, fenced recon, revocation, capacity updates) ----
        for i, q in enumerate(OP_QUANTS):
            st = s.holds[i]
            if st == "RESERVED":
                nh = list(s.holds)
                nh[i] = "RELEASED"
                nh_t = (nh[0], nh[1])
                L_n = _active_liability(nh_t)
                _push(
                    "T_gov_mod",
                    f"ReleaseOrExpireReserved(op{i})",
                    s,
                    ModelBState(**{**s.__dict__, "holds": nh_t, "drain": L_n > s.B}),
                )
            if st == "UNKNOWN":
                # Durable terminal non-commit fence + release
                nh = list(s.holds)
                nh[i] = "RELEASED"
                nh_t = (nh[0], nh[1])
                nf = list(s.fenced)
                nf[i] = True
                L_n = _active_liability(nh_t)
                _push(
                    "T_gov_mod",
                    f"ReleaseUnknownFenced(op{i})",
                    s,
                    ModelBState(**{**s.__dict__, "holds": nh_t, "fenced": (nf[0], nf[1]), "drain": L_n > s.B}),
                )

        # Authority revocation (monotone 1 -> 2)
        if s.epoch == 1:
            _push("T_gov_mod", "RevokeAuthorityEpoch", s, ModelBState(**{**s.__dict__, "epoch": 2}))

        # Dynamic capacity updates: CapContract (B' < B) and CapExpand (B' > B) in {0,1,2,3}
        for b_new in (0, 1, 2, 3):
            if b_new < s.B:
                if contract_mode == "reject" and b_new < L_s:
                    # Reject contraction leaves state unchanged (skip self-loop)
                    continue
                _push(
                    "T_gov_mod",
                    "CapContract",
                    s,
                    ModelBState(**{**s.__dict__, "B": b_new, "drain": L_s > b_new}),
                )
            elif b_new > s.B:
                _push(
                    "T_gov_mod",
                    "CapExpand",
                    s,
                    ModelBState(**{**s.__dict__, "B": b_new, "drain": L_s > b_new}),
                )

    return {
        "contract_mode": contract_mode,
        "mutant": mutant or "clean",
        "states_explored": len(visited),
        "transitions_checked": transitions_checked,
        "transition_class_counts": class_counts,
        "violations_count": len(violations),
        "sample_violations": violations[:3],
        "passed": len(violations) == 0,
    }


def run_distributed_composition_verification() -> dict[str, Any]:
    """Run Model A + 5 mutants and Model B (reject + drain) + 3 mutants."""
    model_a_clean = _explore_model_a(mutant=None)
    model_a_mutants = {}
    for m_name in (
        "M1_async_revoke_no_barrier",
        "M2_fence_only_no_val_binding",
        "M3_reissue_without_fence",
        "M4_non_atomic_single_use",
        "M5_lost_barrier_pending_on_crash",
        "M6_unlocked_split_store_revoke_race",
    ):
        res = _explore_model_a(mutant=m_name)
        model_a_mutants[m_name] = {
            "caught": not res["passed"],
            "violations_count": res["violations_count"],
            "first_invariant_violated": (
                res["sample_violations"][0]["invariant"] if res["sample_violations"] else None
            ),
            "first_transition": (
                res["sample_violations"][0]["transition"] if res["sample_violations"] else None
            ),
        }

    model_b_reject = _explore_model_b(contract_mode="reject", mutant=None)
    model_b_drain = _explore_model_b(contract_mode="drain", mutant=None)
    model_b_mutants = {}
    for m_name in (
        "GM1_unverified_recover",
        "GM2_drain_admits_reserve",
        "GM3_unmediated_effect_bypass",
    ):
        res = _explore_model_b(contract_mode="drain", mutant=m_name)
        model_b_mutants[m_name] = {
            "caught": not res["passed"],
            "violations_count": res["violations_count"],
            "first_error": (
                res["sample_violations"][0]["errors"][0] if res["sample_violations"] else None
            ),
        }

    a_caught = sum(1 for v in model_a_mutants.values() if v["caught"])
    b_caught = sum(1 for v in model_b_mutants.values() if v["caught"])

    return {
        "schema_version": "acac-distributed-composition-bmc/1.0",
        "verification_method": "exhaustive_bounded_explicit_state_bfs",
        "scope_disclosure": (
            "Exhaustive finite-domain explicit-state BFS model checking with mutation controls; "
            "unbounded mechanized proofs in Lean or TLA+ remain deferred."
        ),
        "model_a_option_a_split_store": {
            "clean": model_a_clean,
            "mutants": model_a_mutants,
            "mutants_caught": a_caught,
            "mutants_total": len(model_a_mutants),
        },
        "model_b_global_mode_indexed_safety": {
            "clean_reject_mode": model_b_reject,
            "clean_drain_mode": model_b_drain,
            "mutants": model_b_mutants,
            "mutants_caught": b_caught,
            "mutants_total": len(model_b_mutants),
        },
        "all_clean_passed": (
            model_a_clean["passed"]
            and model_b_reject["passed"]
            and model_b_drain["passed"]
            and a_caught == len(model_a_mutants)
            and b_caught == len(model_b_mutants)
        ),
    }


if __name__ == "__main__":
    import json

    out = run_distributed_composition_verification()
    print(json.dumps(out, indent=2))
    raise SystemExit(0 if out["all_clean_passed"] else 1)
