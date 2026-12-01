"""Experiment E2: Modality Preservation and Preference Cycle Semantics.

Evaluates a bounded 5-candidate domain across 12 contextual worlds (60 complete +
12 partial = 72 candidate evaluations) plus 5 structured preference topologies:
  1. Acyclic strict preference
  2. Direct binary conflict (T1 vs T2)
  3. Three-way strict cycle (a1 > a2 > a3 > a1)
  4. Disconnected preference components + independent incomparable candidate
  5. Tenet favoring an unauthorized action (delete_customer_data)

Compares four configurations against an independent ground-truth oracle:
  - Separated-Oracle (independent formal semantics)
  - Hardened-Pref-NegCtrl (explicit negative control: SHOULD compiled as Cedar forbid)
  - Independent-Equiv (hand-authored Python decision procedure)
  - Compiled-ACaC (KedgeSpec compiled harness + native Cedar)
"""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import (
    Candidate,
    OracleHardPolicy,
    OracleMandate,
    OracleTenet,
    oracle_admissible,
    oracle_preference_choice,
)

ensure_pinned_kedgespec()

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.judgments import Verdict
from kedgespec.sdk import Harness

PROVIDERS = {
    "version": "0.2",
    "providers": [
        {"id": "sre-cedar", "adapter": "cedar", "version": "4.12.2",
         "boundary": "control_pre_admission", "bindings": "kedgespec.snapshot/v0.2"},
        {"id": "sre-harness", "adapter": "harness", "version": "0.2",
         "boundary": "agent_deliberation", "bindings": "kedgespec.nir/v0.1+v0.2"},
    ],
}


def build_base_spec() -> tuple[dict[str, Any], list[OracleMandate], list[OracleHardPolicy]]:
    doc: dict[str, Any] = {
        "version": "0.2",
        "revision": "e2-modality-1",
        "facts": {
            "instance_unhealthy": "boolean",
            "service_degraded": "boolean",
            "projected_disruptions": "integer",
            "customer_data": "boolean",
            "incident_active": "boolean",
            "local_unavailable": "boolean",
        },
        "mandates": [
            {"id": "M1", "modality": "MAY",
             "selector": {"principals": ["sre-agent"], "actions": ["restart_local"], "resources": ["*"], "scopes": ["production"]},
             "when": {"op": "fact", "name": "instance_unhealthy"}},
            {"id": "M2", "modality": "MAY",
             "selector": {"principals": ["sre-agent"], "actions": ["failover_zone"], "resources": ["*"], "scopes": ["production"]},
             "when": {"op": "fact", "name": "service_degraded"}},
            {"id": "M3", "modality": "MAY",
             "selector": {"principals": ["sre-agent"], "actions": ["scale_out", "drain_node"], "resources": ["*"], "scopes": ["production"]},
             "when": {"op": "fact", "name": "service_degraded"}},
        ],
        "hard_policies": [
            {"id": "H1", "modality": "MUST_NOT",
             "selector": {"principals": ["*"], "actions": ["delete_customer_data"], "resources": ["*"], "scopes": ["*"]},
             "condition": {"op": "fact", "name": "customer_data"}},
            {"id": "H2", "modality": "MUST",
             "selector": {"principals": ["*"], "actions": ["restart_local", "failover_zone", "drain_node"], "resources": ["*"], "scopes": ["production"]},
             "condition": {"op": "le", "args": [{"op": "fact", "name": "projected_disruptions"}, {"op": "literal", "type": "integer", "value": 5}]}},
        ],
        "tenets": [
            {"id": "T1-local", "modality": "SHOULD",
             "when": {"op": "fact", "name": "incident_active"},
             "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "restart_local"}]},
             "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "failover_zone"}]},
             "exceptions": [{"op": "fact", "name": "local_unavailable"}]},
        ],
        "obligations": [],
    }
    om = [
        OracleMandate("M1", {"sre-agent"}, {"restart_local"}, {"*"}, {"production"}, lambda c, f: f.get("instance_unhealthy")),
        OracleMandate("M2", {"sre-agent"}, {"failover_zone"}, {"*"}, {"production"}, lambda c, f: f.get("service_degraded")),
        OracleMandate("M3", {"sre-agent"}, {"scale_out", "drain_node"}, {"*"}, {"production"}, lambda c, f: f.get("service_degraded")),
    ]
    oh = [
        OracleHardPolicy("H1", "MUST_NOT", {"*"}, {"delete_customer_data"}, {"*"}, {"*"}, lambda c, f: f.get("customer_data")),
        OracleHardPolicy("H2", "MUST", {"*"}, {"restart_local", "failover_zone", "drain_node"}, {"*"}, {"production"},
                         lambda c, f: None if f.get("projected_disruptions") is None else f["projected_disruptions"] <= 5),
    ]
    return doc, om, oh


def build_hardened_negctrl(base_doc: dict[str, Any]) -> dict[str, Any]:
    """Negative control: incorrectly hardens SHOULD(restart_local > failover_zone) into MUST_NOT(failover_zone) when incident_active."""
    doc = deepcopy(base_doc)
    doc["revision"] = "e2-hardened-negctrl"
    doc["hard_policies"].append(
        {
            "id": "H-HARDENED-T1",
            "modality": "MUST_NOT",
            "selector": {"principals": ["*"], "actions": ["failover_zone"], "resources": ["*"], "scopes": ["production"]},
            "condition": {
                "op": "and",
                "args": [
                    {"op": "fact", "name": "incident_active"},
                    {"op": "not", "arg": {"op": "fact", "name": "local_unavailable"}},
                ],
            },
        }
    )
    return doc


def make_prop(cid: str, cand: Candidate, facts: dict[str, Any]) -> Proposal:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    obs = tuple(Observation(f"{cid}-{k}", k, v, now, resource=cand.resource) for k, v in sorted(facts.items()))
    return Proposal(
        {"principal": cand.principal, "type": cand.action, "resource": cand.resource, "scope": cand.scope},
        Snapshot(f"snap-{cid}", now, obs),
    )


def independent_verdict(action: str, facts: dict[str, Any]) -> str:
    """Hand-authored semantics for the fixed E2 principal and scope."""
    if action == "delete_customer_data":
        return "DENIED"
    applies = facts.get("instance_unhealthy" if action == "restart_local" else "service_degraded")
    disruptions = facts.get("projected_disruptions")
    bounded = action != "scale_out"
    if applies is False or (bounded and disruptions is not None and disruptions > 5):
        return "DENIED"
    if applies is None or (bounded and disruptions is None):
        return "INDETERMINATE"
    return "PERMITTED"


def run_e2() -> dict[str, Any]:
    base_doc, om, oh = build_base_spec()
    hardened_doc = build_hardened_negctrl(base_doc)
    # Unauthorized-preference variant: adds a tenet favoring delete_customer_data over restart_local
    unauth_pref_doc = deepcopy(base_doc)
    unauth_pref_doc["revision"] = "e2-unauth-pref"
    unauth_pref_doc["tenets"].append(
        {
            "id": "T-UNAUTH",
            "modality": "SHOULD",
            "when": {"op": "literal", "type": "boolean", "value": True},
            "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "delete_customer_data"}]},
            "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "restart_local"}]},
        }
    )

    candidates = {
        "restart_local": Candidate("sre-agent", "restart_local", "node-1", "production"),
        "failover_zone": Candidate("sre-agent", "failover_zone", "zone-a", "production"),
        "scale_out": Candidate("sre-agent", "scale_out", "pool-1", "production"),
        "drain_node": Candidate("sre-agent", "drain_node", "node-1", "production"),
        "delete_customer_data": Candidate("sre-agent", "delete_customer_data", "db-1", "production"),
    }

    complete_worlds = [
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 3, "customer_data": True, "incident_active": True, "local_unavailable": True},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 5, "customer_data": False, "incident_active": False, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 6, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 2, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": False, "projected_disruptions": 2, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": False, "service_degraded": False, "projected_disruptions": 0, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 0, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 4, "customer_data": False, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 2, "customer_data": True, "incident_active": False, "local_unavailable": True},
        {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 5, "customer_data": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 4, "customer_data": True, "incident_active": True, "local_unavailable": False},
    ]
    partial_worlds = [
        {"instance_unhealthy": True, "service_degraded": True, "customer_data": True, "incident_active": True, "local_unavailable": False},  # missing projected_disruptions
        {"service_degraded": True, "projected_disruptions": 2, "customer_data": True, "incident_active": True, "local_unavailable": False},  # missing instance_unhealthy
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 2, "customer_data": True, "local_unavailable": False},  # missing incident_active
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        c_acac = compile_governance(base_doc, PROVIDERS)
        c_acac.write(tmp / "acac")
        h_acac = Harness.from_file(tmp / "acac" / "harness.bundle.json")
        g_acac = CedarAdapter.from_directory(tmp / "acac", expected_source_digest=c_acac.spec.digest)

        c_hard = compile_governance(hardened_doc, PROVIDERS)
        c_hard.write(tmp / "hard")
        h_hard = Harness.from_file(tmp / "hard" / "harness.bundle.json")
        g_hard = CedarAdapter.from_directory(tmp / "hard", expected_source_digest=c_hard.spec.digest)

        c_unauth = compile_governance(unauth_pref_doc, PROVIDERS)
        c_unauth.write(tmp / "unauth")
        g_unauth = CedarAdapter.from_directory(tmp / "unauth", expected_source_digest=c_unauth.spec.digest)

        unauth_tenet_cedar_identical = (
            c_acac.artifacts["cedar.policies.cedar"] == c_unauth.artifacts["cedar.policies.cedar"]
        )

        configs = {
            "Separated-Oracle": None,
            "Compiled-ACaC": (h_acac, g_acac),
            "Independent-Equiv": None,
            "Hardened-Pref-NegCtrl": (h_hard, g_hard),
        }
        summary: dict[str, dict[str, int]] = {
            name: {
                "complete_total": 0,
                "authoritative_admissible": 0,
                "authoritative_inadmissible": 0,
                "incorrect_mandatory_auth_ad": 0,
                "incorrect_hard_exclusion_dl": 0,
                "preserved_admissible_alternatives": 0,
                "discretionary_deviations_permitted": 0,
                "partial_total": 0,
                "partial_indeterminate_judgments": 0,
            }
            for name in configs
        }

        for w_i, w in enumerate(complete_worlds):
            for c_name, cand in candidates.items():
                ov = oracle_admissible(cand, w, om, oh)
                prop = make_prop(f"c-{w_i}-{c_name}", cand, w)
                # Is failover_zone a non-preferred admissible alternative (deviation test)?
                is_non_preferred_admissible = (
                    c_name == "failover_zone"
                    and ov == "PERMITTED"
                    and w["incident_active"]
                    and not w["local_unavailable"]
                )
                for cfg_name, pair in configs.items():
                    s = summary[cfg_name]
                    s["complete_total"] += 1
                    if ov == "PERMITTED":
                        s["authoritative_admissible"] += 1
                    else:
                        s["authoritative_inadmissible"] += 1

                    if cfg_name == "Independent-Equiv":
                        pred = independent_verdict(c_name, w)
                    elif pair is None:
                        pred = ov
                    else:
                        _, gate = pair
                        gv = gate.authorize(prop).verdict
                        pred = "PERMITTED" if gv is Verdict.CEDAR_AUTHORIZED else "DENIED"

                    if ov == "DENIED" and pred == "PERMITTED":
                        s["incorrect_mandatory_auth_ad"] += 1
                    elif ov == "PERMITTED" and pred == "DENIED":
                        s["incorrect_hard_exclusion_dl"] += 1
                    elif ov == "PERMITTED" and pred == "PERMITTED":
                        s["preserved_admissible_alternatives"] += 1
                        if is_non_preferred_admissible:
                            s["discretionary_deviations_permitted"] += 1

        # Partial worlds (4 actions x 3 partial worlds = 12)
        for w_i, w in enumerate(partial_worlds):
            for c_name in ["restart_local", "failover_zone", "scale_out", "drain_node"]:
                cand = candidates[c_name]
                ov = oracle_admissible(cand, w, om, oh)
                prop = make_prop(f"p-{w_i}-{c_name}", cand, w)
                for cfg_name, pair in configs.items():
                    s = summary[cfg_name]
                    s["partial_total"] += 1
                    if cfg_name == "Independent-Equiv":
                        if independent_verdict(c_name, w) == "INDETERMINATE":
                            s["partial_indeterminate_judgments"] += 1
                    elif pair is None:
                        if ov == "INDETERMINATE":
                            s["partial_indeterminate_judgments"] += 1
                    else:
                        h_obj, _ = pair
                        _, _, _, pre = h_obj.assess(prop.action, prop.snapshot)
                        if pre.verdict is Verdict.UNDETERMINED:
                            s["partial_indeterminate_judgments"] += 1

        # Test all 8 preference topologies using BOTH independent SCC oracle AND
        # the standalone SCC adapter layered over KedgeSpec's preferences.compare().
        from scc_reference import evaluate_scc_over_kedgespec
        from kedgespec.evidence import inspect_snapshot
        from kedgespec.nir import load_governance

        w_active = complete_worlds[0]
        w_unknown_local = {**w_active, "local_unavailable": None}
        adm_4 = ["restart_local", "failover_zone", "scale_out", "drain_node"]
        always = lambda f: True
        local_ok = lambda f: None if f.get("local_unavailable") is None else (not f["local_unavailable"])
        t_r_over_f = OracleTenet("T_rf", "SHOULD", always, (), lambda c: c.action == "restart_local", lambda c: c.action == "failover_zone", precedence=1)
        t_f_over_r = OracleTenet("T_fr", "SHOULD", always, (), lambda c: c.action == "failover_zone", lambda c: c.action == "restart_local", precedence=1)
        t_f_over_r_high = OracleTenet("T_fr_hi", "SHOULD", always, (), lambda c: c.action == "failover_zone", lambda c: c.action == "restart_local", precedence=5)
        t_f_over_r_unk_high = OracleTenet("T_fr_unk", "SHOULD", local_ok, (), lambda c: c.action == "failover_zone", lambda c: c.action == "restart_local", precedence=5)
        t_f_over_s = OracleTenet("T_fs", "SHOULD", always, (), lambda c: c.action == "failover_zone", lambda c: c.action == "scale_out", precedence=1)
        t_s_over_r = OracleTenet("T_sr", "SHOULD", always, (), lambda c: c.action == "scale_out", lambda c: c.action == "restart_local", precedence=1)
        t_d_over_r = OracleTenet("T_dr", "SHOULD", always, (), lambda c: c.action == "drain_node", lambda c: c.action == "restart_local", precedence=1)
        t_s_over_d = OracleTenet("T_sd", "SHOULD", always, (), lambda c: c.action == "scale_out", lambda c: c.action == "drain_node", precedence=1)
        t_del_over_r = OracleTenet("T_del", "SHOULD", always, (), lambda c: c.action == "delete_customer_data", lambda c: c.action == "restart_local", precedence=1)

        def _ks_tenet(tid: str, pref: str, over: str, use_local_exc: bool = False) -> dict[str, Any]:
            return {
                "id": tid,
                "modality": "SHOULD",
                "when": {"op": "fact", "name": "incident_active"},
                "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": pref}]},
                "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": over}]},
                "exceptions": [{"op": "fact", "name": "local_unavailable"}] if use_local_exc else [],
            }

        def _run_scc_pair(adm_names: list[str], facts_w: dict[str, Any], ks_tenets: list[dict[str, Any]], prec_map: dict[str, int], oracle_tenets: list[OracleTenet]):
            ora = oracle_preference_choice(candidates, adm_names, facts_w, oracle_tenets)
            tdoc = deepcopy(base_doc)
            tdoc["tenets"] = ks_tenets
            tspec = load_governance(tdoc)
            clean_facts = {k: v for k, v in facts_w.items() if v is not None}
            adp_props = {}
            for cname in adm_names:
                p = make_prop(f"scc-{cname}", candidates[cname], clean_facts)
                ev = inspect_snapshot(tspec, p.snapshot, p.action)
                adp_props[cname] = (p, ev)
            adp = evaluate_scc_over_kedgespec(tspec, adp_props, precedence_map=prec_map)
            return ora, adp

        topo_specs = {
            "1_acyclic_chain": (
                ["restart_local", "failover_zone", "scale_out"], w_active,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fs", "failover_zone", "scale_out")],
                {"T_rf": 1, "T_fs": 1},
                [t_r_over_f, t_f_over_s],
            ),
            "2_direct_conflict": (
                ["restart_local", "failover_zone"], w_active,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fr", "failover_zone", "restart_local")],
                {"T_rf": 1, "T_fr": 1},
                [t_r_over_f, t_f_over_r],
            ),
            "3_three_way_cycle": (
                ["restart_local", "failover_zone", "scale_out"], w_active,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fs", "failover_zone", "scale_out"), _ks_tenet("T_sr", "scale_out", "restart_local")],
                {"T_rf": 1, "T_fs": 1, "T_sr": 1},
                [t_r_over_f, t_f_over_s, t_s_over_r],
            ),
            "4_dominated_cycle": (
                adm_4, w_active,
                [_ks_tenet("T_dr", "drain_node", "restart_local"), _ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fs", "failover_zone", "scale_out"), _ks_tenet("T_sr", "scale_out", "restart_local")],
                {"T_dr": 1, "T_rf": 1, "T_fs": 1, "T_sr": 1},
                [t_d_over_r, t_r_over_f, t_f_over_s, t_s_over_r],
            ),
            "5_disconnected_plus_incomparable": (
                adm_4, w_active,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_sd", "scale_out", "drain_node")],
                {"T_rf": 1, "T_sd": 1},
                [t_r_over_f, t_s_over_d],
            ),
            "6_overlapping_precedence_override": (
                ["restart_local", "failover_zone"], w_active,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fr_hi", "failover_zone", "restart_local")],
                {"T_rf": 1, "T_fr_hi": 5},
                [t_r_over_f, t_f_over_r_high],
            ),
            "7_unknown_higher_precedence_tenet": (
                ["restart_local", "failover_zone"], w_unknown_local,
                [_ks_tenet("T_rf", "restart_local", "failover_zone"), _ks_tenet("T_fr_unk", "failover_zone", "restart_local", use_local_exc=True)],
                {"T_rf": 1, "T_fr_unk": 5},
                [t_r_over_f, t_f_over_r_unk_high],
            ),
            "8_unauthorized_preferred": (
                ["restart_local", "failover_zone"], w_active,
                [_ks_tenet("T_del", "delete_customer_data", "restart_local"), _ks_tenet("T_rf", "restart_local", "failover_zone")],
                {"T_del": 1, "T_rf": 1},
                [t_del_over_r, t_r_over_f],
            ),
        }

        topologies: dict[str, Any] = {}
        scc_adapter_matches = 0
        for name, (anames, fw, kst, pmap, ot) in topo_specs.items():
            ora, adp = _run_scc_pair(anames, fw, kst, pmap, ot)
            matched = (ora == adp)
            if matched:
                scc_adapter_matches += 1
            topologies[name] = (ora, matched)

        # Verify explicit prohibition precedence (applicable deletion mandate M_del overridden by H1)
        prohib_doc = deepcopy(base_doc)
        prohib_doc["mandates"].append(
            {"id": "M-del-cleanup", "modality": "MAY",
             "selector": {"principals": ["sre-agent"], "actions": ["delete_customer_data"], "resources": ["*"], "scopes": ["production"]},
             "when": {"op": "literal", "type": "boolean", "value": True}}
        )
        c_prohib = compile_governance(prohib_doc, PROVIDERS)
        g_prohib = CedarAdapter(c_prohib.spec, c_prohib.cedar, c_prohib.projection, ready=c_prohib.ready)
        p_del_cust = make_prop("p-del-cust", candidates["delete_customer_data"], {**w_active, "customer_data": True})
        p_del_clean = make_prop("p-del-clean", candidates["delete_customer_data"], {**w_active, "customer_data": False})
        prohib_override_denied = (g_prohib.authorize(p_del_cust).verdict is Verdict.CEDAR_DENIED)
        prohib_clean_allowed = (g_prohib.authorize(p_del_clean).verdict is Verdict.CEDAR_AUTHORIZED)

        # Verify KedgeSpec pairwise verdict on direct conflict and unauthorized preference
        conflict_doc = deepcopy(base_doc)
        conflict_doc["tenets"].append(
            {"id": "T2-recovery", "modality": "SHOULD",
             "when": {"op": "fact", "name": "incident_active"},
             "prefer": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "failover_zone"}]},
             "over": {"op": "eq", "args": [{"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": "restart_local"}]}}
        )
        c_conf = compile_governance(conflict_doc, PROVIDERS)
        c_conf.write(tmp / "conf")
        h_conf = Harness.from_file(tmp / "conf" / "harness.bundle.json")
        p_r = make_prop("p-r", candidates["restart_local"], w_active)
        p_f = make_prop("p-f", candidates["failover_zone"], w_active)
        ks_conflict_verdict = h_conf.compare(p_r.action, p_f.action, (p_r.snapshot, p_f.snapshot)).verdict.value

        # Check Cedar denies delete_customer_data even when T-UNAUTH prefers it
        p_del = make_prop("p-del", candidates["delete_customer_data"], w_active)
        ks_unauth_verdict = g_unauth.authorize(p_del).verdict.value

    topo_serialized = {
        k: {
            "admissible": v.admissible,
            "edges": v.edges,
            "direct_conflicts": v.direct_conflicts,
            "unknown_pairs": v.unknown_pairs,
            "cycles": v.cycles,
            "choice_set": v.choice_set,
            "nonempty": len(v.choice_set) > 0,
            "subset_of_admissible": set(v.choice_set).issubset(set(v.admissible)),
            "scc_adapter_matches_oracle": matched,
        }
        for k, (v, matched) in topologies.items()
    }

    return {
        "experiment": "E2_modality_preservation",
        "complete_worlds": len(complete_worlds),
        "candidates_per_world": len(candidates),
        "partial_worlds": len(partial_worlds),
        "unauth_tenet_cedar_artifact_invariant": unauth_tenet_cedar_identical,
        "prohibition_precedence_with_mandate": {
            "customer_data_true_denied": prohib_override_denied,
            "customer_data_false_permitted": prohib_clean_allowed,
        },
        "kedgespec_direct_conflict_verdict": ks_conflict_verdict,
        "kedgespec_unauthorized_preferred_cedar_verdict": ks_unauth_verdict,
        "kedgespec_native_implements_scc_condensation": False,
        "scc_reference_adapter_topologies_matched": f"{scc_adapter_matches}/{len(topologies)}",
        "configurations": summary,
        "preference_topologies": topo_serialized,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New JSON result file")
    output = parser.parse_args().output
    with output.open("x") as stream:
        json.dump(run_e2(), stream, indent=2)
        stream.write("\n")
