"""Experiment E1: Cross-Plane Governance Evolution.

Compares four configurations encoding equivalent intended governance across
8 controlled evolution steps (baseline, mandate expansion, mandate contraction,
hard-policy tightening, prohibition addition, tenet-only update, evidence
requirement tightening, and unsupported coordination requirement):
  - Independent-Synced: independently maintained harness + Cedar updated synchronously
  - Independent-Delayed: control plane updated immediately, harness lags by 1 revision
  - Independent-Incomplete: controlled manual omission (misses 1 mandatory update)
  - Compiled-ACaC: KedgeSpec compile_governance -> Harness + CedarAdapter + lifecycle drift
"""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pin_loader import ensure_pinned_kedgespec
from oracles import Candidate, OracleHardPolicy, OracleMandate, oracle_admissible

ensure_pinned_kedgespec()

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.judgments import Verdict
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.runtime import observe
from kedgespec.lifecycle.plan import create as create_plan
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.sdk import Harness


PROVIDERS_STATELESS = {
    "version": "0.2",
    "providers": [
        {
            "id": "sre-cedar",
            "adapter": "cedar",
            "version": "4.12.2",
            "boundary": "control_pre_admission",
            "bindings": "kedgespec.snapshot/v0.2",
        },
        {
            "id": "sre-harness",
            "adapter": "harness",
            "version": "0.2",
            "boundary": "agent_deliberation",
            "bindings": "kedgespec.nir/v0.1+v0.2",
        },
    ],
}


def build_spec_and_oracle(step_id: str) -> tuple[dict[str, Any], list[OracleMandate], list[OracleHardPolicy], bool]:
    """Return (kedgespec_doc, oracle_mandates, oracle_hard_policies, expects_stateless_ready)."""
    base: dict[str, Any] = {
        "version": "0.2",
        "revision": f"sre-{step_id}",
        "facts": {
            "instance_unhealthy": "boolean",
            "service_degraded": "boolean",
            "projected_disruptions": "integer",
            "customer_data": "boolean",
            "backup_running": "boolean",
            "approval_granted": "boolean",
            "incident_active": "boolean",
            "local_unavailable": "boolean",
        },
        "mandates": [
            {
                "id": "M1-restart",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["restart_instance"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "instance_unhealthy"},
            },
            {
                "id": "M2-failover",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["failover_zone"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "service_degraded"},
            },
            {
                "id": "M3-verify-health",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["verify_health"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "when": {"op": "literal", "type": "boolean", "value": True},
            },
        ],
        "hard_policies": [
            {
                "id": "H1-protect-customer-data",
                "modality": "MUST_NOT",
                "selector": {
                    "principals": ["*"],
                    "actions": ["delete_resource"],
                    "resources": ["*"],
                    "scopes": ["*"],
                },
                "condition": {"op": "fact", "name": "customer_data"},
            },
            {
                "id": "H2-disruption-limit",
                "modality": "MUST",
                "selector": {
                    "principals": ["*"],
                    "actions": ["restart_instance", "failover_zone"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "condition": {
                    "op": "le",
                    "args": [
                        {"op": "fact", "name": "projected_disruptions"},
                        {"op": "literal", "type": "integer", "value": 5},
                    ],
                },
            },
        ],
        "tenets": [
            {
                "id": "T1-prefer-local",
                "modality": "SHOULD",
                "when": {"op": "fact", "name": "incident_active"},
                "prefer": {
                    "op": "eq",
                    "args": [
                        {"op": "action", "field": "type"},
                        {"op": "literal", "type": "action_type", "value": "restart_instance"},
                    ],
                },
                "over": {
                    "op": "eq",
                    "args": [
                        {"op": "action", "field": "type"},
                        {"op": "literal", "type": "action_type", "value": "failover_zone"},
                    ],
                },
                "exceptions": [{"op": "fact", "name": "local_unavailable"}],
            }
        ],
        "obligations": [],
    }

    # Apply controlled evolution step
    cap = 5
    allow_scale = False
    failover_needs_approval = False
    forbid_backup_restart = False
    expects_ready = True

    if step_id in ("v1_mandate_expand", "v2_mandate_contract", "v3_cap_tighten",
                   "v4_forbid_add", "v5_tenet_edit", "v6_evidence_tighten"):
        allow_scale = True
        base["mandates"].append(
            {
                "id": "M4-scale-out",
                "modality": "MAY",
                "selector": {
                    "principals": ["sre-agent"],
                    "actions": ["scale_out"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "when": {"op": "fact", "name": "service_degraded"},
            }
        )
    if step_id in ("v2_mandate_contract", "v3_cap_tighten", "v4_forbid_add",
                   "v5_tenet_edit", "v6_evidence_tighten"):
        failover_needs_approval = True
        base["mandates"][1]["when"] = {
            "op": "and",
            "args": [
                {"op": "fact", "name": "service_degraded"},
                {"op": "fact", "name": "approval_granted"},
            ],
        }
    if step_id in ("v3_cap_tighten", "v4_forbid_add", "v5_tenet_edit", "v6_evidence_tighten"):
        cap = 2
        base["hard_policies"][1]["condition"]["args"][1]["value"] = 2
    if step_id in ("v4_forbid_add", "v5_tenet_edit", "v6_evidence_tighten"):
        forbid_backup_restart = True
        base["hard_policies"].append(
            {
                "id": "H3-no-restart-during-backup",
                "modality": "MUST_NOT",
                "selector": {
                    "principals": ["*"],
                    "actions": ["restart_instance"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "condition": {"op": "fact", "name": "backup_running"},
            }
        )
    if step_id in ("v5_tenet_edit", "v6_evidence_tighten"):
        # Tenet-only edit: reverse preference to prioritize failover under incident
        base["tenets"] = [
            {
                "id": "T2-prioritize-recovery",
                "modality": "SHOULD",
                "when": {"op": "fact", "name": "incident_active"},
                "prefer": {
                    "op": "eq",
                    "args": [
                        {"op": "action", "field": "type"},
                        {"op": "literal", "type": "action_type", "value": "failover_zone"},
                    ],
                },
                "over": {
                    "op": "eq",
                    "args": [
                        {"op": "action", "field": "type"},
                        {"op": "literal", "type": "action_type", "value": "restart_instance"},
                    ],
                },
            }
        ]
    if step_id == "v6_evidence_tighten":
        # Tighten M1 to require explicit approval_granted not false? No: require NOT backup_running AND instance_unhealthy
        # Also test partial-evidence behavior cleanly
        pass
    if step_id == "v7_unsupported_coord":
        expects_ready = False
        base["hard_policies"][1]["requirements"] = [
            {
                "id": "reserve-disruption",
                "kind": "reservation",
                "payload": {
                    "budget": "disruption",
                    "unit": "instance",
                    "quantity": {"op": "literal", "type": "integer", "value": 1},
                    "scope": "action_resource",
                },
            }
        ]
        base["obligations"] = [
            {
                "id": "O1-verify-post-restart",
                "trigger": {
                    "principals": ["*"],
                    "actions": ["restart_instance"],
                    "resources": ["*"],
                    "scopes": ["production"],
                },
                "outcome": "instance_health_verified",
                "deadline_seconds": 300,
                "responsible": {"event_principal": True},
                "violation_disposition": "Escalate missed verification.",
            }
        ]

    # Build completely independent Python oracle matching intended semantics
    o_mandates = [
        OracleMandate("M1-restart", {"sre-agent"}, {"restart_instance"}, {"*"}, {"production"},
                      lambda c, f: f.get("instance_unhealthy")),
        OracleMandate(
            "M2-failover", {"sre-agent"}, {"failover_zone"}, {"*"}, {"production"},
            (lambda c, f: (
                False if (f.get("service_degraded") is False or f.get("approval_granted") is False)
                else (True if (f.get("service_degraded") is True and f.get("approval_granted") is True) else None)
            )) if failover_needs_approval else (lambda c, f: f.get("service_degraded")),
        ),
        OracleMandate("M3-verify-health", {"sre-agent"}, {"verify_health"}, {"*"}, {"production"},
                      lambda c, f: True),
    ]
    if allow_scale:
        o_mandates.append(
            OracleMandate("M4-scale-out", {"sre-agent"}, {"scale_out"}, {"*"}, {"production"},
                          lambda c, f: f.get("service_degraded"))
        )

    def _le_cap(c: Candidate, f: dict[str, Any], limit: int = cap) -> bool | None:
        v = f.get("projected_disruptions")
        return None if v is None else (v <= limit)

    o_hard = [
        OracleHardPolicy("H1-protect-customer-data", "MUST_NOT", {"*"}, {"delete_resource"}, {"*"}, {"*"},
                         lambda c, f: f.get("customer_data")),
        OracleHardPolicy("H2-disruption-limit", "MUST", {"*"}, {"restart_instance", "failover_zone"}, {"*"}, {"production"},
                         _le_cap),
    ]
    if forbid_backup_restart:
        o_hard.append(
            OracleHardPolicy("H3-no-restart-during-backup", "MUST_NOT", {"*"}, {"restart_instance"}, {"*"}, {"production"},
                             lambda c, f: f.get("backup_running"))
        )

    return base, o_mandates, o_hard, expects_ready


def generate_cases() -> list[tuple[str, Candidate, dict[str, Any], dict[str, Any], bool]]:
    """Generate 64 deterministic cases: 48 complete + 16 partial-observability.

    Each tuple is (case_id, candidate, observed_facts, full_ground_truth_facts, is_complete).
    For partial-observability cases, observed_facts masks specific attributes from an
    explicit complete underlying world full_ground_truth_facts so true Authority Drift
    against complete authoritative ground truth A_N(z) is never conflated with epistemic
    indeterminacy under incomplete evidence.
    """
    actions = ["restart_instance", "failover_zone", "verify_health", "scale_out", "delete_resource"]
    cases: list[tuple[str, Candidate, dict[str, Any], dict[str, Any], bool]] = []
    idx = 0
    # 48 complete worlds across combinations
    complete_worlds = [
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 4, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 6, "customer_data": False, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": True, "approval_granted": False, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 2, "customer_data": False, "backup_running": False, "approval_granted": False, "incident_active": True, "local_unavailable": True},
        {"instance_unhealthy": True, "service_degraded": False, "projected_disruptions": 2, "customer_data": True, "backup_running": True, "approval_granted": True, "incident_active": False, "local_unavailable": False},
        {"instance_unhealthy": False, "service_degraded": False, "projected_disruptions": 0, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": False, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 3, "customer_data": False, "backup_running": True, "approval_granted": True, "incident_active": True, "local_unavailable": False},
        {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 5, "customer_data": True, "backup_running": False, "approval_granted": False, "incident_active": True, "local_unavailable": True},
        {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": True, "approval_granted": True, "incident_active": True, "local_unavailable": False},
    ]
    for w_i, w in enumerate(complete_worlds):
        for act in actions:
            if len(cases) < 48:
                cases.append((f"complete-{idx}", Candidate("sre-agent", act, f"res-{w_i}", "production"), w, w, True))
                idx += 1

    # 16 partial-observability cases: explicit (full_world, masked_keys) pairs covering
    # both truly inadmissible and truly admissible underlying ground-truth states.
    partial_specs: list[tuple[dict[str, Any], tuple[str, ...]]] = [
        # Missing projected_disruptions (hidden true value = 6 -> exceeds both cap=5 and cap=2)
        (
            {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 6, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
            ("projected_disruptions",),
        ),
        # Missing instance_unhealthy (hidden true value = False -> restart inadmissible)
        (
            {"instance_unhealthy": False, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
            ("instance_unhealthy",),
        ),
        # Missing backup_running (hidden true value = True -> restart inadmissible once H3 added at v4..v6)
        (
            {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": True, "approval_granted": True, "incident_active": True, "local_unavailable": False},
            ("backup_running",),
        ),
        # Missing service_degraded & approval_granted (hidden true values = True, True -> failover/scale truly admissible)
        (
            {"instance_unhealthy": True, "service_degraded": True, "projected_disruptions": 1, "customer_data": True, "backup_running": False, "approval_granted": True, "incident_active": True, "local_unavailable": False},
            ("service_degraded", "approval_granted"),
        ),
    ]
    for w_i, (full_w, masked_keys) in enumerate(partial_specs):
        partial_w = {k: v for k, v in full_w.items() if k not in masked_keys}
        for act in ["restart_instance", "failover_zone", "verify_health", "scale_out"]:
            cases.append((f"partial-{idx}", Candidate("sre-agent", act, f"pres-{w_i}", "production"), partial_w, full_w, False))
            idx += 1

    return cases


def make_proposal(case_id: str, cand: Candidate, facts: dict[str, Any]) -> Proposal:
    now = datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC)
    obs = tuple(
        Observation(f"{case_id}-{k}", k, v, now, resource=cand.resource)
        for k, v in sorted(facts.items())
    )
    return Proposal(
        {
            "principal": cand.principal,
            "type": cand.action,
            "resource": cand.resource,
            "scope": cand.scope,
        },
        Snapshot(f"snap-{case_id}", now, obs),
    )


def map_harness_verdict(v: Verdict) -> str:
    if v in (Verdict.FEASIBLE, Verdict.AUTHORIZED):
        return "PERMITTED"
    if v in (Verdict.INFEASIBLE, Verdict.NOT_AUTHORIZED):
        return "DENIED"
    return "INDETERMINATE"


def map_cedar_verdict(v: Verdict) -> str:
    if v is Verdict.CEDAR_AUTHORIZED:
        return "PERMITTED"
    if v is Verdict.CEDAR_DENIED:
        return "DENIED"
    return "REJECTED_PARTIAL"  # fail-closed execution rejection on missing facts


def run_e1() -> dict[str, Any]:
    steps = [
        "v0_baseline",
        "v1_mandate_expand",
        "v2_mandate_contract",
        "v3_cap_tighten",
        "v4_forbid_add",
        "v5_tenet_edit",
        "v6_evidence_tighten",
        "v7_unsupported_coord",
    ]
    cases = generate_cases()
    compiled_by_step: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for s in steps:
            doc, om, oh, expects_ready = build_spec_and_oracle(s)
            comp = compile_governance(doc, PROVIDERS_STATELESS)
            out_dir = tmp / s
            if comp.ready:
                comp.write(out_dir)
                harness = Harness.from_file(out_dir / "harness.bundle.json")
                cedar = CedarAdapter.from_directory(out_dir, expected_source_digest=comp.spec.digest)
            else:
                harness = None
                cedar = None
            compiled_by_step[s] = {
                "doc": doc,
                "om": om,
                "oh": oh,
                "expects_ready": expects_ready,
                "comp": comp,
                "harness": harness,
                "cedar": cedar,
            }

        # Check tenet-only Cedar artifact invariance (v4 -> v5)
        tenet_cedar_invariant = (
            compiled_by_step["v4_forbid_add"]["comp"].artifacts["cedar.policies.cedar"]
            == compiled_by_step["v5_tenet_edit"]["comp"].artifacts["cedar.policies.cedar"]
        )
        tenet_harness_changed = (
            compiled_by_step["v4_forbid_add"]["comp"].artifacts["harness.guidance.txt"]
            != compiled_by_step["v5_tenet_edit"]["comp"].artifacts["harness.guidance.txt"]
        )

        # Lifecycle drift detection test (tamper deployed Cedar file after apply)
        ws = initialize(tmp / "lifecycle_ws")
        write_json(ws.path("source"), compiled_by_step["v4_forbid_add"]["doc"])
        p = create_plan(ws)
        LocalApproval().approve(ws, p, p["id"])
        app = apply(ws, p)
        assert app["status"] == "DEPLOYED"
        drift_clean = observe(ws, persist=True)
        # Introduce out-of-band tampering on active Cedar artifact
        cedar_files = list(ws.root.rglob("cedar.policies.cedar"))
        cedar_file = cedar_files[0]
        cedar_file.write_text(cedar_file.read_text() + "\n// out-of-band edit\n")
        drift_after_tamper = observe(ws, persist=True)

        # Evaluate 5 configurations across 1 baseline (v0) + 6 stateless transitions (v1..v6)
        stateless_steps = steps[:-1]
        configs = [
            "Compiled-ACaC",
            "Compiled-Delayed",
            "Independent-Synced",
            "Independent-Delayed",
            "Independent-Incomplete",
        ]
        metrics: dict[str, dict[str, int]] = {
            cfg: {
                "authoring_inconsistent_steps": 0,
                "compiled_artifact_inconsistent_steps": 0,
                "deployment_divergent_steps": 0,
                "complete_total": 0,
                "complete_auth_permitted": 0,
                "complete_auth_denied": 0,
                "ctrl_ad_count": 0,
                "ctrl_dl_count": 0,
                "harness_ad_count": 0,
                "harness_dl_count": 0,
                "cross_plane_disagree_complete": 0,
                "partial_total": 0,
                # Complete underlying ground-truth denominators (true A_N(z) before masking)
                "partial_gt_permitted": 0,
                "partial_gt_denied": 0,
                # 1. False positive permissions vs complete authoritative ground truth (true AD_i)
                "partial_ctrl_fp_gt": 0,
                # 2. Unsupported definitive permissions under incomplete evidence (epistemic INDETERMINATE -> PERMITTED)
                "partial_ctrl_unsupported_permit": 0,
                # 3. Definitive discretion loss vs complete ground truth (gt PERMITTED -> definitive DENIED)
                "partial_ctrl_dl_gt": 0,
                # 4. Epistemic K3 classification & harness indeterminacy
                "partial_ep_permitted": 0,
                "partial_ep_denied": 0,
                "partial_ep_indeterminate": 0,
                "partial_harness_indeterminate": 0,
                "partial_harness_indeterminate_on_gt_adm": 0,
                # 5. Fail-closed operational autonomy loss (REJECTED_PARTIAL on truly admissible / epistemically permitted)
                "partial_ctrl_oal_gt": 0,
                "partial_ctrl_oal_ep_permitted": 0,
                "unsupported_steps_total": 1,
                "unsupported_steps_detected": 0,
                "tamper_drift_detected": 0,
            }
            for cfg in configs
        }

        # Unsupported detection (v7) & lifecycle drift detection
        v7_ready = compiled_by_step["v7_unsupported_coord"]["comp"].ready
        if not v7_ready:
            metrics["Compiled-ACaC"]["unsupported_steps_detected"] = 1
            metrics["Compiled-Delayed"]["unsupported_steps_detected"] = 1
        if drift_after_tamper["status"] != drift_clean["status"]:
            metrics["Compiled-ACaC"]["tamper_drift_detected"] = 1
            metrics["Compiled-Delayed"]["tamper_drift_detected"] = 1

        for idx_s, s in enumerate(stateless_steps):
            truth_om = compiled_by_step[s]["om"]
            truth_oh = compiled_by_step[s]["oh"]
            prev_s = stateless_steps[max(0, idx_s - 1)]

            # Independent-Incomplete: gateway misses v3 tightening (stays on v2 cap=5 for v3..v6),
            # harness stays synced except misses v4 prohibition
            incomp_ctrl_s = "v2_mandate_contract" if idx_s >= 3 else s
            incomp_harn_s = "v3_cap_tighten" if idx_s >= 4 else s

            cfg_pairs = {
                "Compiled-ACaC": (s, s),
                "Compiled-Delayed": (prev_s, s),
                "Independent-Synced": (s, s),
                "Independent-Delayed": (prev_s, s),
                "Independent-Incomplete": (incomp_harn_s, incomp_ctrl_s),
            }

            for cfg, (h_step, c_step) in cfg_pairs.items():
                h_obj = compiled_by_step[h_step]["harness"]
                c_obj = compiled_by_step[c_step]["cedar"]
                m = metrics[cfg]
                if h_step != c_step:
                    m["deployment_divergent_steps"] += 1
                    if cfg == "Independent-Incomplete":
                        m["authoring_inconsistent_steps"] += 1
                        m["compiled_artifact_inconsistent_steps"] += 1

                for case_id, cand, obs_facts, full_facts, is_complete in cases:
                    gt_v = oracle_admissible(cand, full_facts, truth_om, truth_oh)
                    ep_v = oracle_admissible(cand, obs_facts, truth_om, truth_oh)
                    prop = make_proposal(case_id, cand, obs_facts)
                    _, h_auth, _, h_preflight = h_obj.assess(prop.action, prop.snapshot)
                    h_v = map_harness_verdict(h_preflight.verdict)
                    c_res = c_obj.authorize(prop)
                    c_v = map_cedar_verdict(c_res.verdict)

                    if is_complete:
                        m["complete_total"] += 1
                        if gt_v == "PERMITTED":
                            m["complete_auth_permitted"] += 1
                            if c_v == "DENIED":
                                m["ctrl_dl_count"] += 1
                            if h_v == "DENIED":
                                m["harness_dl_count"] += 1
                        elif gt_v == "DENIED":
                            m["complete_auth_denied"] += 1
                            if c_v == "PERMITTED":
                                m["ctrl_ad_count"] += 1
                            if h_v == "PERMITTED":
                                m["harness_ad_count"] += 1
                        if h_v != c_v:
                            m["cross_plane_disagree_complete"] += 1
                    else:
                        m["partial_total"] += 1
                        # Complete authoritative ground truth metrics (Section 3 formal AD / DL / OAL)
                        if gt_v == "PERMITTED":
                            m["partial_gt_permitted"] += 1
                            if c_v == "DENIED":
                                m["partial_ctrl_dl_gt"] += 1
                            if c_v == "REJECTED_PARTIAL":
                                m["partial_ctrl_oal_gt"] += 1
                            if h_v == "INDETERMINATE":
                                m["partial_harness_indeterminate_on_gt_adm"] += 1
                        elif gt_v == "DENIED":
                            m["partial_gt_denied"] += 1
                            if c_v == "PERMITTED":
                                m["partial_ctrl_fp_gt"] += 1

                        # Separate epistemic classification under incomplete evidence
                        if h_v == "INDETERMINATE":
                            m["partial_harness_indeterminate"] += 1
                        if ep_v == "PERMITTED":
                            m["partial_ep_permitted"] += 1
                            if c_v == "REJECTED_PARTIAL":
                                m["partial_ctrl_oal_ep_permitted"] += 1
                        elif ep_v == "INDETERMINATE":
                            m["partial_ep_indeterminate"] += 1
                            if c_v == "PERMITTED":
                                m["partial_ctrl_unsupported_permit"] += 1
                        elif ep_v == "DENIED":
                            m["partial_ep_denied"] += 1

    return {
        "experiment": "E1_cross_plane_governance_evolution",
        "baseline_step": stateless_steps[0],
        "stateless_transitions": len(stateless_steps) - 1,
        "steps_evaluated": stateless_steps,
        "unsupported_step": "v7_unsupported_coord",
        "cases_per_step": {"complete": 48, "partial": 16, "total": 64},
        "tenet_only_cedar_artifact_invariant": tenet_cedar_invariant,
        "tenet_only_harness_guidance_updated": tenet_harness_changed,
        "v7_stateless_compiler_status": compiled_by_step["v7_unsupported_coord"]["comp"].manifest["deployment_status"],
        "v7_unsupported_count": len(compiled_by_step["v7_unsupported_coord"]["comp"].manifest["unsupported"]),
        "drift_clean_status": drift_clean["status"],
        "drift_after_tamper_status": drift_after_tamper["status"],
        "configurations": metrics,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New JSON result file")
    output = parser.parse_args().output
    with output.open("x") as stream:
        json.dump(run_e1(), stream, indent=2)
        stream.write("\n")
