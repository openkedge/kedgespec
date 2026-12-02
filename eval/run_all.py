"""Reproduce the bounded Revision 5 evaluation against the historical M7 pin."""

from __future__ import annotations

import argparse
import json
import unittest
from datetime import UTC, datetime
from pathlib import Path

from pin_loader import PINNED_COMMIT, dependency_versions, local_provenance, sha256, verify_snapshot, write_env_manifest

HERE = Path(__file__).resolve().parent
PROTOCOL = "acac-evaluation/revision7.1-submission-freeze"


def write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, allow_nan=False, indent=2) + "\n")


def validate_results(results: dict) -> dict:
    from jsonschema import Draft202012Validator

    schema = json.loads((HERE / "result-schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(results)
    r, e1, e2, e3, e4 = (results[key] for key in ("refinement", "e1", "e2", "e3", "e4"))
    expected = {"formal": 6144, "native": 6144, "e1": 7 * 64,
                "e2": 72, "e3": 30, "e4": 100}
    counts1 = {(m["complete_total"], m["partial_total"]) for m in e1["configurations"].values()}
    counts2 = {(m["complete_total"], m["partial_total"]) for m in e2["configurations"].values()}
    if counts1 != {(336, 112)} or counts2 != {(60, 12)}:
        raise ValueError(f"Unexpected per-configuration candidate counts: E1 {counts1}, E2 {counts2}")
    observed = {"formal": r["domain_size"], "native": r["native_differential_checks"],
                "e1": sum(next(iter(counts1))), "e2": sum(next(iter(counts2))),
                "e3": len(e3["workload_manifest"]), "e4": e4["graphs_evaluated"]}
    if expected != observed:
        raise ValueError(f"Experiment counts differ: {observed}; expected {expected}")
    cases = list(r["cases"].values())
    if (r["native_differential_mismatches"] or
        sum(case["equivalent_on_bounded_domain"] for case in cases) != 1 or
        any(case["minimal_counterexample"] and not case["minimal_counterexample"]["native_confirmed"]
            for case in cases)):
        raise ValueError("Bounded Cedar refinement or mutation control failed")
    if [len(x["configurations"]) for x in (e1, e2)] != [5, 4] or len(e4["summary"]) != 5:
        raise ValueError("Missing comparison configurations")
    if (e1["drift_clean_status"], e1["drift_after_tamper_status"]) != ("IN_SYNC", "DRIFT"):
        raise ValueError("E1 actual lifecycle drift check failed")

    for category in ("coordinated_trials", "independent_coordinated_trials", "uncoordinated_trials"):
        coordinated = category != "uncoordinated_trials"
        for workload, trial in zip(e3["workload_manifest"], e3[category], strict=True):
            rounds = workload["rounds"]
            requests = [r for rd in rounds for r in rd["requests"]]
            if (trial["trial_id"] != workload["trial_id"] or trial["total_requests"] != len(requests)
                or trial["requested_units"] != sum(r["quantity"] for r in requests)
                or [f["operation"] for f in trial["faults"]] != [rd["drop_ack_of"] for rd in rounds if rd["drop_ack_of"]]
                or [f["operation"] for f in trial["expiry"]] != [rd["expiry_probe"]["id"] for rd in rounds if rd["expiry_probe"]]):
                raise ValueError(f"Unpaired E3 trial {category} {trial['trial_id']}")
            if coordinated and (
                len(trial["observations"]) != 3 * len(rounds)
                or any(max(s["committed"] + s["reserved"], s["physical"]) > trial["budget"]
                       for s in trial["observations"])
                or trial["incorrect_releases"] or trial["duplicate_consumptions"]
                or any(f["eligible"] != f["injected"] or
                       (f["injected"] and f.get("reconciliation") not in ("COMMITTED", "RECONCILED"))
                       for f in trial["faults"])
            ):
                raise ValueError(f"E3 safety regression: {category} {trial['trial_id']}")
    if "e6" in results:
        e6_cp = results["e6"].get("campaigns", {})
        for cname, cdata in e6_cp.items():
            failed_bools = [k for k, v in cdata.items() if isinstance(v, bool) and not v]
            if failed_bools:
                raise ValueError(f"E6 campaign {cname} failed checks: {failed_bools}")
        for viol_key, cname in (
            ("unauthorized_commits", "F1_revocation_and_linearization"),
            ("stale_governance_commits", "F2_governance_rollover"),
            ("violation_rounds", "F3_concurrent_burst_dropped_acks"),
            ("duplicate_commits", "F3_concurrent_burst_dropped_acks"),
            ("ghost_commits", "F4_terminal_non_commit_fencing"),
            ("double_admits", "F5_durable_single_use"),
        ):
            if e6_cp.get(cname, {}).get(viol_key, 0) != 0:
                raise ValueError(f"E6 safety violation in {cname}.{viol_key}")
    return {"expected": expected, "executed": observed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--implementation-commit", default=PINNED_COMMIT)
    options = parser.parse_args()
    local_provenance(options.implementation_commit)
    dependency_versions()
    output = options.output.resolve()
    if output.is_relative_to(HERE):
        parser.error("Choose an output directory outside eval/ to protect retained evidence")
    output.mkdir(parents=True)
    (output / "results").mkdir()
    manifest = {
        "protocol": PROTOCOL,
        "manuscript_revision": "Revision 7.1 (Final Assurance Patch and Submission Freeze)",
        "specification_version": "acac-spec/0.8-draft",
        "started_at": datetime.now(UTC).isoformat(),
        "llm_study": "REPLAYED_FROM_HISTORICAL_97ecd67b",
        "qualification": "FAILED",
        "limitations": [
            "Bounded Cedar fragment (6,144 states) and finite workload only",
            "E3 samples authoritative state; scheduling winners and timing vary across runs",
            "E4 synthetic assurance labels are not provider attestations",
            "E6 qualifies single-host 4-process loopback RPC under Option A barrier using trusted experimental workload observations, operation-bound target recovery receipts (modeled recovery semantics), strict positive integral quantities (1..2^62-1), terminal-hold non-reuse with 9-field duplicate binding, Control recovery, equal-epoch ACK, and 7-field replay binding (Classification 2); logical evidence/obligation clocks; adversarial telemetry acquisition, OS non-bypassability, real-world clock skew, cross-host single-use dedup, and geo-distributed multi-writer consensus deferred",
            "Live E5/E5b episodes (720 total) were recorded against historical 0.8.0a3 (97ecd67b) and replayed unaltered from retained raw JSONs (Level B reproducibility; Codex CLI historical tokens relabeled as wrapper-reported token proxy; unequal sensitivity subsets interpreted descriptively)",
        ],
    }
    try:
        manifest["environment"] = write_env_manifest(output / "env_manifest.json")
        from llm_study import run as run_study, substitute
        from process_results import build_historical_llm_integrity_and_sensitivity, process_all
        from protected_restart_scenarios import run as protected_restarts
        from run_e1_evolution import run_e1
        from run_e2_modality import run_e2
        from run_e3_aggregate import SEEDS as e3_seeds, run_e3
        from run_e4_reasoning import SEEDS as e4_seeds, run_e4
        from run_e6_distributed_rpc import run_e6
        from test_adversarial_witnesses import (
            run_adversarial_witness_matrix_28,
            run_theorem1_10_proof_regression_vectors,
        )
        from oracles import verify_proposition3_bounded_oracle
        from verify_cedar_refinement import run_refinement_verification

        suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_*.py")
        checks = unittest.TextTestRunner(verbosity=1).run(suite)
        manifest["tests"] = {"executed": checks.testsRun, "failures": len(checks.failures),
                             "errors": len(checks.errors), "skipped": len(checks.skipped)}
        if not checks.wasSuccessful() or checks.skipped:
            raise RuntimeError("Research conformance suite failed or skipped cases")
        manifest["seeds"] = {"E3": e3_seeds, "E4": e4_seeds}
        results = {}
        for name, run in (("refinement", run_refinement_verification), ("e1", run_e1),
                          ("e2", run_e2), ("e3", run_e3), ("e4", run_e4), ("e6", run_e6)):
            results[name] = run()
            write(output / "results" / f"{name}_raw.json", results[name])
            print(f"{name} complete", flush=True)
        write(output / "results" / "adversarial_witness_matrix.json", run_adversarial_witness_matrix_28())
        write(output / "results" / "proof_regression_vectors.json", run_theorem1_10_proof_regression_vectors())
        write(output / "results" / "prop3_model_check.json", verify_proposition3_bounded_oracle())
        write(output / "results" / "protected_restart_raw.json", protected_restarts())
        study = run_study(substitute, "deterministic-substitute", 202, {}, live=False)
        if len(study["trials"]) != 24 or study["study_status"] != "NOT_EXECUTED":
            raise ValueError("LLM harness did not exercise every matched fixture")
        write(output / "results" / "llm_harness_validation.json", study)
        workload_file = output / "e3_workload.json"
        write(workload_file, results["e3"]["workload_manifest"])
        manifest["scenario_manifest_sha256"] = sha256(workload_file)
        manifest["result_schema_sha256"] = sha256(HERE / "result-schema.json")
        manifest["scenario_counts"] = validate_results(results)
        verify_snapshot()
        process_all(output)
        hist_manifest = build_historical_llm_integrity_and_sensitivity(HERE, output)
        manifest["historical_llm_integrity"] = {
            "manifest_file": "historical_llm_manifest.json",
            "total_live_episodes": hist_manifest["total_live_episodes"],
            "raw_files_verified": 7,
            "generated_tables_verified": 2,
        }
        manifest["qualification"] = "PASSED_BOUNDED_RESEARCH"
    except Exception as exc:
        manifest["failure"] = str(exc)
        raise
    finally:
        manifest["files_sha256"] = {
            str(p.relative_to(output)): sha256(p)
            for p in sorted(output.rglob("*")) if p.is_file()
        }
        write(output / "manifest.json", manifest)
    print(f"Manifest written to {output / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
