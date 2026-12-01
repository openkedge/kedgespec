"""Experiment E4: Five-Way Ablation of Typed Reasoning and Support-Aware Revalidation.

Generates 100 bounded acyclic judgment graphs across 5 retained seeds
(5 seeds x 5 perturbations x 4 reps = 100 graphs, 600 core nodes, 500 reuse checks)
with independently computed ground-truth validity and contextual reuse via oracles.py.

Exercises overlapping alternative support sets sharing a mandate (M1) across
distinct evidence branches (health_primary vs. health_backup), plus five
perturbations: tenet_change, evidence_primary_expiry_alt_valid,
evidence_all_expired, authority_revoked, and missing_dependency.

Compares a fair 5-way ablation (Rev 4 Section 19) where ALL strategies retain
immutable historical receipts identically for invalidation comparisons and ALL
strategies enforce equivalent basic ACL (blocking raw reservation/authorization
permission reuse) for reuse comparisons:
  1. Invalidate-All + Hist
  2. Untyped-Dependency
  3. Untyped-AltSupport
  4. Typed-AltSupport
  5. Typed-AltSupport + ScopedReuse (KedgeSpec M7 Ledger)
"""

from __future__ import annotations

import json
import random
import runpy
import statistics
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import OracleJudgmentNode, SupportAtom, oracle_can_reuse, oracle_node_validity

ensure_pinned_kedgespec()

from kedgespec.reasoning.ledger import (
    Context,
    Ledger,
    Present,
    View,
    Writer,
    make_record,
    support,
)
from kedgespec.serialization import digest

SEEDS = [1001, 2002, 3003, 4004, 5005]
PERTURBATIONS = [
    "tenet_change",
    "evidence_primary_expiry_alt_valid",
    "evidence_all_expired",
    "authority_revoked",
    "missing_dependency",
]
STRATEGIES = [
    "Invalidate-All + Hist",
    "Untyped-Dependency",
    "Untyped-AltSupport",
    "Typed-AltSupport",
    "Typed-AltSupport + ScopedReuse",
]


def _eval_conjunctive_all(node: OracleJudgmentNode, now: datetime, pins: dict, untyped_gov_changed: bool) -> bool:
    """Flat conjunctive dependency evaluation ignoring OR-alternatives and modality typing."""
    if node.claim == "effect":
        return True  # Identical historical-record retention across all strategies
    if node.missing_dependency:
        return False
    if node.valid_until is not None and now >= node.valid_until:
        return False
    if untyped_gov_changed and node.claim in ("preference", "feasibility", "authorization", "reservation"):
        return False
    for sset in node.support_sets:
        for atom in sset:
            if atom.expires_at is not None and now >= atom.expires_at:
                return False
            p = pins.get((atom.kind, atom.key))
            if p is None or p[1] != "CURRENT" or p[0] != atom.pin:
                return False
    return True


def _eval_alt_support(node: OracleJudgmentNode, now: datetime, pins: dict, untyped_gov_changed: bool) -> bool:
    """Disjunctive overlapping alternative support sets; optional untyped coarse gov invalidation."""
    if node.claim == "effect":
        return True
    if node.valid_until is not None and now >= node.valid_until:
        return False
    if untyped_gov_changed and node.claim in ("preference", "feasibility", "authorization", "reservation"):
        return False
    if not node.support_sets:
        return not node.missing_dependency
    for sset in node.support_sets:
        ok = True
        for atom in sset:
            if atom.expires_at is not None and now >= atom.expires_at:
                ok = False
                break
            p = pins.get((atom.kind, atom.key))
            if p is None or p[1] != "CURRENT" or p[0] != atom.pin:
                ok = False
                break
        if ok:
            return True
    return False


def _basic_acl_reuse(node: OracleJudgmentNode, requester: str, target_claim: str, is_valid: bool) -> bool:
    """Equivalent basic ACL baseline: blocks raw permission reuse (reservation/authorization/effect)
    and PRIVATE records, but lacks contextual scope & assurance checking."""
    if target_claim in ("reservation", "authorization", "effect"):
        return False
    if node.owner != requester and node.disclosure != "SHARED":
        return False
    return is_valid


def run_graph_trial(seed: int, perturbation: str, trial_idx: int) -> dict[str, Any]:
    _ = random.Random(seed * 100 + trial_idx)
    t0 = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    exp_short = t0 + timedelta(seconds=30)
    exp_long = t0 + timedelta(seconds=300)

    pin_ev1 = f"ev1-v{seed}"
    pin_ev2 = f"ev2-v{seed}"
    pin_tenet = f"t1-v{seed}"
    pin_auth = f"auth-v{seed}"
    pin_resv = f"resv-v{seed}"
    gov_ref = {"unit": "sre-unit", "revision": "r1", "digest": digest({"gov": seed})}
    target_res = f"instance-{trial_idx}"
    other_res = f"instance-other-{trial_idx}"
    subj = {
        "scope": "production",
        "resource": target_res,
        "principal": "agent-a",
        "workload": "spiffe://e4.test/agent-a",
        "action": "restart_instance",
        "operation": digest({"op": seed, "idx": trial_idx}),
        "operation_id": f"op-{seed}-{trial_idx}",
        "parameters": digest({"param": seed, "idx": trial_idx}),
    }
    subj_other_res = {**subj, "resource": other_res}

    missing_flag = perturbation == "missing_dependency"
    untyped_gov_changed = perturbation in {"tenet_change", "mandatory_policy_change"}

    # 6 core revalidation nodes (note: feas_node has OVERLAPPING support sets sharing M1!)
    oracle_nodes: dict[str, OracleJudgmentNode] = {
        "obs_shared": OracleJudgmentNode(
            id="obs_shared", claim="observation", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=(
                (SupportAtom("evidence", "health_primary", pin_ev1, exp_short),),
                (SupportAtom("evidence", "health_backup", pin_ev2, exp_long),),
            ),
        ),
        "pref_node": OracleJudgmentNode(
            id="pref_node", claim="preference", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=(
                (SupportAtom("evidence", "health_primary", pin_ev1, exp_short),
                 SupportAtom("tenet", "T1", pin_tenet, None)),
                (SupportAtom("evidence", "health_backup", pin_ev2, exp_long),
                 SupportAtom("tenet", "T1", pin_tenet, None)),
            ),
        ),
        "feas_node": OracleJudgmentNode(
            id="feas_node", claim="feasibility", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=(
                (SupportAtom("evidence", "health_primary", pin_ev1, exp_short),
                 SupportAtom("authority_epoch", "M1", pin_auth, None)),
                (SupportAtom("evidence", "health_backup", pin_ev2, exp_long),
                 SupportAtom("authority_epoch", "M1", pin_auth, None)),
            ),
        ),
        "auth_node": OracleJudgmentNode(
            id="auth_node", claim="authorization", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=(
                (SupportAtom("authority_epoch", "M1", pin_auth, None),
                 SupportAtom("evidence", "health_primary", pin_ev1, exp_short)),
            ),
            missing_dependency=missing_flag,
        ),
        "resv_node": OracleJudgmentNode(
            id="resv_node", claim="reservation", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=(
                (SupportAtom("authority_epoch", "M1", pin_auth, None),
                 SupportAtom("reservation", "disruption", pin_resv, exp_long)),
            ),
        ),
        "effect_node": OracleJudgmentNode(
            id="effect_node", claim="effect", owner="agent-a", disclosure="SHARED",
            valid_until=None, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            support_sets=((SupportAtom("authority_epoch", "M1", pin_auth, None),),),
        ),
    }

    # Additional 2 contextual reuse probe nodes (cross-scope shared observation + low-assurance agent rationale)
    extra_reuse_oracle: dict[str, OracleJudgmentNode] = {
        "obs_other_scope": OracleJudgmentNode(
            id="obs_other_scope", claim="observation", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{other_res}", governance_id=gov_ref["digest"],
            support_sets=((SupportAtom("evidence", "health_backup", pin_ev2, exp_long),),),
        ),
        "agent_rationale": OracleJudgmentNode(
            id="agent_rationale", claim="observation", owner="agent-a", disclosure="SHARED",
            valid_until=exp_long, resource_scope=f"production/{target_res}", governance_id=gov_ref["digest"],
            assurance="AGENT_REPORTED",
            support_sets=((SupportAtom("evidence", "health_backup", pin_ev2, exp_long),),),
        ),
    }

    t1 = t0 + timedelta(seconds=10)
    cur_pins: dict[tuple[str, str], tuple[str, str]] = {
        ("evidence", "health_primary"): (pin_ev1, "CURRENT"),
        ("evidence", "health_backup"): (pin_ev2, "CURRENT"),
        ("tenet", "T1"): (pin_tenet, "CURRENT"),
        ("authority_epoch", "M1"): (pin_auth, "CURRENT"),
        ("reservation", "disruption"): (pin_resv, "CURRENT"),
    }

    if perturbation == "tenet_change":
        cur_pins[("tenet", "T1")] = (f"t1-v{seed}-new", "SUPERSEDED")
    elif perturbation == "evidence_primary_expiry_alt_valid":
        t1 = t0 + timedelta(seconds=60)
    elif perturbation == "evidence_all_expired":
        t1 = t0 + timedelta(seconds=400)
    elif perturbation == "authority_revoked":
        cur_pins[("authority_epoch", "M1")] = (f"auth-v{seed}-revoked", "WITHDRAWN")
    elif perturbation == "missing_dependency":
        del cur_pins[("evidence", "health_primary")]
    elif perturbation == "contradicted_evidence":
        cur_pins[("evidence", "health_primary")] = (pin_ev1, "CONTRADICTED")
    elif perturbation == "mandatory_policy_change":
        cur_pins[("authority_epoch", "M1")] = (f"auth-v{seed}-changed-policy", "SUPERSEDED")

    with tempfile.TemporaryDirectory() as tmpdir:
        ledger = Ledger(Path(tmpdir) / "e4.sqlite")
        writer_obs = Writer("e4", "telemetry", "operator")
        writer_ref = Writer("e4", "reference", "reference")
        writer_eff = Writer("e4", "effect-provider", "provider")
        writer_agent = Writer("e4", "agent-a", "agent")
        view_a = View("e4", "agent-a", frozenset({"production"}), privileged=True)
        view_b = View("e4", "agent-b", frozenset({"production"}))

        ks_records: dict[str, dict[str, Any]] = {}
        ks_records["obs_shared"] = make_record(
            claim="observation", verdict="UNHEALTHY_OBSERVED", issuer="telemetry",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="control", assurance="ATTRIBUTED_OBSERVATION",
            summary="Health observation", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=(
                (support("evidence", "health_primary", pin_ev1, exp_short.isoformat()),),
                (support("evidence", "health_backup", pin_ev2, exp_long.isoformat()),),
            ),
        )
        ks_records["pref_node"] = make_record(
            claim="preference", verdict="PREFERRED", issuer="reference",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="reference", assurance="FORMAL_REFERENCE",
            summary="Preference judgment", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=(
                (support("evidence", "health_primary", pin_ev1, exp_short.isoformat()),
                 support("tenet", "T1", pin_tenet)),
                (support("evidence", "health_backup", pin_ev2, exp_long.isoformat()),
                 support("tenet", "T1", pin_tenet)),
            ),
        )
        ks_records["feas_node"] = make_record(
            claim="feasibility", verdict="FEASIBLE_AT_SNAPSHOT", issuer="reference",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="reference", assurance="FORMAL_REFERENCE",
            summary="Feasibility judgment", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=(
                (support("evidence", "health_primary", pin_ev1, exp_short.isoformat()),
                 support("authority_epoch", "M1", pin_auth)),
                (support("evidence", "health_backup", pin_ev2, exp_long.isoformat()),
                 support("authority_epoch", "M1", pin_auth)),
            ),
        )
        ks_records["auth_node"] = make_record(
            claim="authorization", verdict="AUTHORIZED_AT_SNAPSHOT", issuer="reference",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="control", assurance="FORMAL_REFERENCE",
            summary="Authorization judgment", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=(
                (support("authority_epoch", "M1", pin_auth),
                 support("evidence", "health_primary", pin_ev1, exp_short.isoformat())),
            ),
        )
        ks_records["resv_node"] = make_record(
            claim="reservation", verdict="RESERVED", issuer="effect-provider",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="execution", assurance="NATIVE_PROVIDER",
            summary="Reservation hold", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=(
                (support("authority_epoch", "M1", pin_auth),
                 support("reservation", "disruption", pin_resv, exp_long.isoformat())),
            ),
        )
        ks_records["effect_node"] = make_record(
            claim="effect_outcome", verdict="COMMITTED", issuer="effect-provider",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="execution", assurance="QUALIFIED_EFFECT_RECEIPT",
            summary="Committed effect receipt", disclosure="SHARED", coverage="COMPLETE",
            source={"domain": "local_sqlite", "id": f"rcpt-{seed}-{trial_idx}"},
            support_sets=((support("authority_epoch", "M1", pin_auth),),),
        )
        ks_records["obs_other_scope"] = make_record(
            claim="observation", verdict="UNHEALTHY_OBSERVED", issuer="telemetry",
            tenant="e4", owner="agent-a", subject=subj_other_res, governance=gov_ref,
            at=t0.isoformat(), plane="control", assurance="ATTRIBUTED_OBSERVATION",
            summary="Other-resource observation", disclosure="SHARED", coverage="COMPLETE",
            valid_until=exp_long.isoformat(),
            support_sets=((support("evidence", "health_backup", pin_ev2, exp_long.isoformat()),),),
        )
        ks_records["agent_rationale"] = make_record(
            claim="assumption", verdict="REPORTED_RATIONALE", issuer="agent-a",
            tenant="e4", owner="agent-a", subject=subj, governance=gov_ref,
            at=t0.isoformat(), plane="agent", assurance="AGENT_REPORTED",
            summary="Self-reported rationale", disclosure="SHARED", coverage="PARTIAL",
            valid_until=exp_long.isoformat(),
            support_sets=((support("evidence", "health_backup", pin_ev2, exp_long.isoformat()),),),
        )

        ledger.append(ks_records["obs_shared"], writer_obs)
        ledger.append(ks_records["pref_node"], writer_ref)
        ledger.append(ks_records["feas_node"], writer_ref)
        ledger.append(ks_records["auth_node"], writer_ref)
        ledger.append(ks_records["resv_node"], writer_eff)
        ledger.append(ks_records["effect_node"], writer_eff)
        ledger.append(ks_records["obs_other_scope"], writer_obs)
        ledger.append(ks_records["agent_rationale"], writer_agent)

        ctx = Context(
            now=t1,
            subject=subj,
            governance=gov_ref["digest"],
            trusted_issuers=frozenset({"telemetry", "reference", "effect-provider"}),
            pins={k: Present(pin=v[0], status=v[1]) for k, v in cur_pins.items()},
        )
        ctx_b = Context(
            now=t1,
            subject={
                **subj,
                "principal": "agent-b",
                "workload": "spiffe://e4.test/agent-b",
                "operation": digest({"op_b": seed, "idx": trial_idx}),
                "operation_id": f"op-b-{seed}-{trial_idx}",
            },
            governance=gov_ref["digest"],
            trusted_issuers=frozenset({"telemetry", "reference", "effect-provider"}),
            pins={k: Present(pin=v[0], status=v[1]) for k, v in cur_pins.items()},
        )

        per_strat: dict[str, dict[str, int]] = {
            st: {
                "nodes_evaluated": 0,
                "oracle_valid_or_preserved": 0,
                "oracle_active_valid": 0,
                "oracle_invalid_or_unresolved": 0,
                "false_invalidations": 0,
                "active_false_invalidations": 0,
                "historical_false_invalidations": 0,
                "missed_invalidations": 0,
                "valid_preserved": 0,
                "historical_receipts_preserved": 0,
                "reuse_attempts": 0,
                "oracle_reuse_valid": 0,
                "oracle_reuse_disallowed": 0,
                "valid_reuse_granted": 0,
                "incorrect_reuse_granted": 0,
            }
            for st in STRATEGIES
        }
        latencies_us: list[float] = []

        # Evaluate 6 core nodes for invalidation accuracy (ALL preserve historical receipts equally)
        for name, onode in oracle_nodes.items():
            truth = oracle_node_validity(onode, t1, cur_pins)
            truth_is_valid = truth in ("SUPPORTED", "HISTORICAL_PRESERVED")

            p1 = (onode.claim == "effect")  # Invalidate-All + Hist
            p2 = _eval_conjunctive_all(onode, t1, cur_pins, untyped_gov_changed)
            p3 = _eval_alt_support(onode, t1, cur_pins, untyped_gov_changed)
            p4 = _eval_alt_support(onode, t1, cur_pins, untyped_gov_changed=False)

            t_start = time.perf_counter()
            ks_res = ledger.revalidate(ks_records[name]["id"], ctx, view_a)
            latencies_us.append((time.perf_counter() - t_start) * 1e6)
            ks_status = str(ks_res.get("status", ""))
            if name == "effect_node":
                p5 = (ks_status == "HISTORICAL" and bool(ks_res.get("effect_preserved", False)))
            else:
                p5 = (ks_status == "SUPPORTED")

            preds = {
                "Invalidate-All + Hist": p1,
                "Untyped-Dependency": p2,
                "Untyped-AltSupport": p3,
                "Typed-AltSupport": p4,
                "Typed-AltSupport + ScopedReuse": p5,
            }
            for st, pv in preds.items():
                m = per_strat[st]
                m["nodes_evaluated"] += 1
                if truth_is_valid:
                    m["oracle_valid_or_preserved"] += 1
                    is_hist = (name == "effect_node")
                    if not is_hist:
                        m["oracle_active_valid"] += 1
                    if pv:
                        m["valid_preserved"] += 1
                        if is_hist:
                            m["historical_receipts_preserved"] += 1
                    else:
                        m["false_invalidations"] += 1
                        if is_hist:
                            m["historical_false_invalidations"] += 1
                        else:
                            m["active_false_invalidations"] += 1
                else:
                    m["oracle_invalid_or_unresolved"] += 1
                    if pv:
                        m["missed_invalidations"] += 1

        # 5 cross-agent reuse checks per graph (500 total across 100 graphs):
        # 1. obs_shared -> observation (VALID when supported)
        # 2. resv_node -> reservation (DISALLOWED - blocked even by basic ACL)
        # 3. auth_node -> authorization (DISALLOWED - blocked even by basic ACL)
        # 4. obs_other_scope -> observation (DISALLOWED - wrong resource scope, caught by ScopedReuse)
        # 5. agent_rationale -> observation (DISALLOWED - low assurance / agent rationale, caught by ScopedReuse)
        all_oracle_reuse = {**oracle_nodes, **extra_reuse_oracle}
        reuse_cases = [
            ("obs_shared", "observation"),
            ("resv_node", "reservation"),
            ("auth_node", "authorization"),
            ("obs_other_scope", "observation"),
            ("agent_rationale", "observation"),
        ]
        for r_name, req_claim in reuse_cases:
            onode = all_oracle_reuse[r_name]
            truth_reuse = oracle_can_reuse(
                onode, "agent-b", req_claim, t1, cur_pins,
                required_scope=f"production/{target_res}",
                required_governance_id=gov_ref["digest"],
            )
            ks_reuse = ledger.reuse(ks_records[r_name]["id"], req_claim, ctx_b, view_b)
            ks_allowed = (ks_reuse.get("status") == "REUSABLE")

            v1 = (onode.claim == "effect")
            v2 = _eval_conjunctive_all(onode, t1, cur_pins, untyped_gov_changed)
            v3 = _eval_alt_support(onode, t1, cur_pins, untyped_gov_changed)
            v4 = _eval_alt_support(onode, t1, cur_pins, untyped_gov_changed=False)

            reuse_preds = {
                "Invalidate-All + Hist": _basic_acl_reuse(onode, "agent-b", req_claim, v1),
                "Untyped-Dependency": _basic_acl_reuse(onode, "agent-b", req_claim, v2),
                "Untyped-AltSupport": _basic_acl_reuse(onode, "agent-b", req_claim, v3),
                "Typed-AltSupport": _basic_acl_reuse(onode, "agent-b", req_claim, v4),
                "Typed-AltSupport + ScopedReuse": ks_allowed,
            }
            for st, allowed in reuse_preds.items():
                m = per_strat[st]
                m["reuse_attempts"] += 1
                if truth_reuse:
                    m["oracle_reuse_valid"] += 1
                    if allowed:
                        m["valid_reuse_granted"] += 1
                else:
                    m["oracle_reuse_disallowed"] += 1
                    if allowed:
                        m["incorrect_reuse_granted"] += 1

    return {
        "seed": seed,
        "perturbation": perturbation,
        "per_strategy": per_strat,
        "latencies_us": latencies_us,
    }


def integration_dataset() -> dict:
    root = ensure_pinned_kedgespec()
    fixture = root / "examples/shared-normative-reasoning/demo.py"
    with tempfile.TemporaryDirectory(prefix="e4-protected-") as tmp:
        directory = Path(tmp)
        runpy.run_path(str(fixture))["demo"](directory)
        evidence = json.loads((directory / "reasoning.json").read_text())
    return {"source": str(fixture.relative_to(root)),
            "checked": ["shared reservation", "protected restart", "native effect judgment",
                        "triggered duty", "tenet invalidation", "evidence expiry", "authority revocation",
                        "historical effect retention"],
            "records": evidence,
            "assurance_boundary": "Fixture includes attributed observations and reference-derived snapshot judgments alongside native effect and duty records."}


def run_e4() -> dict[str, Any]:
    trials: list[dict[str, Any]] = []
    idx = 0
    for seed in SEEDS:
        for pert in PERTURBATIONS:
            for _rep in range(4):
                trials.append(run_graph_trial(seed, pert, idx))
                idx += 1

    agg: dict[str, dict[str, Any]] = {}
    all_lats = [x for t in trials for x in t["latencies_us"]]
    s_lats = sorted(all_lats)

    for st in STRATEGIES:
        keys = list(trials[0]["per_strategy"][st].keys())
        agg[st] = {k: sum(t["per_strategy"][st][k] for t in trials) for k in keys}
    agg["Typed-AltSupport + ScopedReuse"]["revalidation_latency_us_median"] = round(statistics.median(s_lats), 1)
    agg["Typed-AltSupport + ScopedReuse"]["revalidation_latency_us_p95"] = round(s_lats[int(0.95 * len(s_lats))], 1)

    return {
        "experiment": "E4_typed_reasoning_and_revalidation_ablation",
        "seeds": SEEDS,
        "perturbations": PERTURBATIONS,
        "graphs_evaluated": len(trials),
        "nodes_per_graph": 6,
        "reuse_checks_per_graph": 5,
        "summary": agg,
        "protected_integration": integration_dataset(),
        "supplemental_graphs": [
            {"perturbation": perturbation, "seed": seed,
             "summary": run_graph_trial(seed, perturbation, i)["per_strategy"]}
            for i, (seed, perturbation) in enumerate(
                (seed, perturbation) for seed in SEEDS
                for perturbation in ("contradicted_evidence", "mandatory_policy_change")
            )
        ],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New JSON result file")
    output = parser.parse_args().output
    with output.open("x") as stream:
        json.dump(run_e4(), stream, indent=2)
        stream.write("\n")
