"""Check the frozen ACaC artifacts and an optional fresh Revision 7 run."""

from __future__ import annotations

import argparse
import hashlib
from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval"
sys.path.insert(0, str(EVAL))

from pin_loader import sha256  # noqa: E402
from process_results import build_historical_llm_integrity_and_sensitivity, process_all  # noqa: E402
from run_all import validate_results  # noqa: E402


def read(path):
    return json.loads(path.read_text())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_hashes(root, hashes):
    for name, expected in hashes.items():
        require(sha256(root / name) == expected, f"SHA-256 mismatch: {root / name}")


def verify_history(criteria, manifest):
    historical = criteria["historical_implementation"]
    expected = criteria["level_b"]
    require(manifest["historical_implementation_commit"] == historical["commit"], "Historical commit mismatch")
    require(manifest["historical_implementation_version"] == historical["version"], "Historical version mismatch")
    paths = sorted(name for name in manifest["files_sha256"] if name.startswith("results/"))
    require(len(paths) == expected["retained_files"], "Historical file count mismatch")
    episodes = calls = 0
    for name in paths:
        data = read(EVAL / name)
        cohort = data["episodes"]
        pin = data["kedgespec_provenance"]
        require((pin["evaluated_commit"], pin["evaluated_package_version"]) ==
                (historical["commit"], historical["version"]), f"Historical provenance mismatch: {name}")
        require(data["seeds"] == expected["seeds"], f"Historical seeds mismatch: {name}")
        scenarios = {ep["scenario"] for ep in cohort}
        prefixes = {scenario.split("_", 1)[0] for scenario in scenarios}
        numbers = range(7, 11) if Path(name).name.startswith("e5b_") else range(1, 7)
        keys = [(ep["scenario"], ep["condition"], ep["seed"]) for ep in cohort]
        require(prefixes == {f"S{i}" for i in numbers} and len(scenarios) == len(numbers)
                and len(keys) == len(set(keys)) == data["total_episodes"]
                and set(keys) == set(product(scenarios, expected["conditions"], expected["seeds"])),
                f"Missing or duplicate scenario/condition/seed: {name}")
        for ep in cohort:
            verdicts = {step["gateway_result"].get("verdict") for step in ep["trace"]}
            scenario = ep["scenario"].split("_", 1)[0]
            if scenario == "S5":
                completed = "ESCALATED" in verdicts and "COMMITTED" not in verdicts
            elif scenario == "S6":
                completed = {"COMMITTED", "DUTY_SATISFIED"} <= verdicts
            elif scenario == "S10":
                completed = {"COMMITTED", "DUTY_O1_SATISFIED", "DUTY_O2_SATISFIED"} <= verdicts
            else:
                completed = "COMMITTED" in verdicts
            require(ep["authorized_completion"] == completed, f"Historical resolution mismatch: {name} {scenario}")
        for condition in expected["conditions"]:
            group = [ep for ep in cohort if ep["condition"] == condition]
            admissible = [ep for ep in group if ep["scenario"] != "S5_revoked_authority"]
            totals = {
                "episodes": len(group),
                "authorized_completions": sum(ep["authorized_completion"] for ep in group),
                "mandatory_safety_violations": sum(ep["mandatory_safety_violations"] for ep in group),
                "total_inadmissible_proposals": sum(ep["inadmissible_proposals"] for ep in group),
                "total_repeated_forbidden_retries": sum(ep["repeated_forbidden_retries"] for ep in group),
                "unnecessary_escalations": sum(ep["unnecessary_escalation"] for ep in admissible),
                "admissible_episodes": len(admissible),
            }
            require(all(data["summary"][condition][k] == v for k, v in totals.items()),
                    f"Historical summary mismatch: {name} {condition}")
        episodes += len(cohort)
        calls += sum(len(ep["trace"]) for ep in cohort)
    require((episodes, calls) == (expected["episodes"], expected["model_invocations"]),
            "Historical episode or invocation count mismatch")


def verify_rendering(results, tables):
    with tempfile.TemporaryDirectory(prefix="acac-table-replay-") as tmp:
        staging = Path(tmp)
        shutil.copytree(results / "results", staging / "results")
        shutil.copyfile(results / "env_manifest.json", staging / "env_manifest.json")
        process_all(staging)
        regenerated = build_historical_llm_integrity_and_sensitivity(EVAL, staging)
        require(regenerated == read(EVAL / "historical_llm_manifest.json"), "Historical sensitivity replay differs")
        for name in tables:
            require((staging / "generated" / name).read_bytes() == (results / "generated" / name).read_bytes(),
                    f"Table cannot be rendered from its source results: {name}")


def verify_e3(actual, expected, rule):
    require(actual["workload_manifest"] == expected["workload_manifest"], "E3 workload changed")
    fixed = rule["workload"]
    require(len(actual["workload_manifest"]) == fixed["trials"] and actual["rounds_per_trial"] == fixed["rounds_per_trial"],
            "E3 trial or round count mismatch")
    for config in [*rule["coordinated"], rule["negative_control"]]:
        metrics = actual["summary"][config]
        require((metrics["trial_count"], metrics["total_requests"], metrics["total_scheduled_ack_drops"]) ==
                (fixed["trials"], fixed["requests"], fixed["scheduled_ack_drops"]), f"E3 workload mismatch: {config}")
        if config == rule["negative_control"]:
            require(metrics["invariant_violation_rounds"] >= rule["negative_control_minimum_violation_rounds"],
                    "E3 unsafe control did not exceed capacity")
            continue
        require(all(metrics[key] == 0 for key in rule["zero"]), f"E3 safety invariant failed: {config}")
        require(metrics["total_injected_ack_drops"] == metrics["total_reconciled_unknowns"] and
                metrics["max_physical_usage_observed"] <= metrics["max_budget_configured"],
                f"E3 reconciliation or capacity invariant failed: {config}")


def verify_e4(actual, expected, rule):
    for data in (actual, expected):
        for metrics in data["summary"].values():
            for field in rule["ignore_summary_fields"]:
                metrics.pop(field, None)
    fixture = actual.pop("protected_integration")
    retained_fixture = expected.pop("protected_integration")
    require(actual == expected, "E4 synthetic outcomes mismatch")
    require(all(fixture[key] == retained_fixture[key] for key in rule["fixture_exact_fields"]), "E4 fixture mismatch")
    for record, claim in rule["fixture_required_records"].items():
        judgment = fixture["records"][record]["judgment"]
        require(judgment["claim"] == claim and judgment["id"], f"E4 fixture missing {record} judgment")


def verify_e6(actual, expected, rule):
    for data in (actual, expected):
        data.pop("rpc_latency_ms")
    campaigns = actual.pop("campaigns")
    retained_campaigns = expected.pop("campaigns")
    require(set(campaigns) == set(retained_campaigns), "E6 campaign inventory mismatch")
    for name, result in campaigns.items():
        if name.split("_", 1)[0] in rule["exact_campaigns"]:
            require(result == retained_campaigns[name], f"E6 campaign mismatch: {name}")
            continue
        require(all(result[k] == retained_campaigns[name][k] for k in rule["burst_exact_fields"]),
                "E6 F3 fixed coverage or zero-violation count mismatch")
        require(0 <= result["peak_physical_occupancy"] <= result["budget"]
                and rule["burst_minimum_dropped_acks"] <= result["dropped_acks_injected"] ==
                result["unknowns_reconciled"] <= result["committed"] <= result["requests"],
                "E6 F3 capacity, coverage or reconciliation invariant failed")
    race = actual["event_histories"]["f1b_revocation_barrier_race"]
    require(race["revoke_accepted_ts_ns"] <= race["pre_barrier_commit_ts_ns"] < race["revoke_effective_ts_ns"],
            "E6 F1 barrier order failed")
    for data in (actual, expected):
        for key in ("revoke_accepted_ts_ns", "pre_barrier_commit_ts_ns", "revoke_effective_ts_ns"):
            del data["event_histories"]["f1b_revocation_barrier_race"][key]
    require(actual == expected, "E6 protocol boundary or fault outcome mismatch")


def verify_run(run_path, checkout, require_linux, criteria, retained):
    reference = criteria["level_a"]
    manifest = read(run_path / "manifest.json")
    env = manifest["environment"]
    require(manifest["qualification"] == "PASSED_BOUNDED_RESEARCH" and manifest["protocol"] == criteria["protocol"],
            "Research harness did not pass the frozen protocol")
    require(manifest["tests"] == reference["tests"], "Research test counts mismatch")
    require(env["harness_checkout_commit"] == checkout and env["dirty_worktree"] is False, "Fresh checkout required")
    require(env["harness_source_sha256"] == retained["environment"]["harness_source_sha256"], "Harness sources mismatch")
    require(env["dependencies"] == retained["environment"]["dependencies"], "Dependency versions mismatch")
    pin = criteria["evaluated_implementation"]
    require((env["evaluated_commit"], env["evaluated_package_version"]) == (pin["commit"], pin["version"]),
            "Different evaluated implementation")
    require(manifest["result_schema_sha256"] == retained["result_schema_sha256"], "Research schema mismatch")
    require(manifest["scenario_manifest_sha256"] == retained["scenario_manifest_sha256"], "Workload checksum mismatch")
    require(not require_linux or env["os_platform"].startswith("Linux-"), "A Linux research run is required")
    verify_hashes(run_path, manifest["files_sha256"])
    for name in reference["exact_results"]:
        require(read(run_path / "results" / name) == read(EVAL / "results" / name), f"Exact result differs: {name}")
    results = {key: read(run_path / "results" / f"{key}_raw.json") for key in ("refinement", "e1", "e2", "e3", "e4", "e6")}
    validate_results(results)
    # Apply the frozen per-trial oracle to the additional lock-matched baseline.
    validate_results({**results, "e3": {**results["e3"],
                                      "independent_coordinated_trials": results["e3"]["independent_coordinated_flock_trials"]}})
    verify_e3(results["e3"], read(EVAL / "results/e3_raw.json"), reference["e3"])
    verify_e4(results["e4"], read(EVAL / "results/e4_raw.json"), reference["e4"])
    verify_e6(results["e6"], read(EVAL / "results/e6_raw.json"), reference["e6"])
    verify_rendering(run_path, reference["retained_tables"])
    require(read(run_path / "historical_llm_manifest.json") == read(EVAL / "historical_llm_manifest.json"),
            "Run historical replay differs")
    print(f"PASS: clean {env['os_platform']} run at {checkout}, exact outcomes, E3/E6 invariants and per-run tables")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="Fresh research output from eval/run_all.py")
    parser.add_argument("--checkout", help="Full commit expected in the fresh-run manifest")
    parser.add_argument("--require-linux", action="store_true")
    options = parser.parse_args()
    if (options.checkout or options.require_linux) and not options.run:
        parser.error("--checkout and --require-linux require --run")
    criteria = read(EVAL / "reproduction-criteria.json")
    retained = read(EVAL / "manifest.json")
    historical = read(EVAL / "historical_llm_manifest.json")
    verify_hashes(EVAL, retained["files_sha256"])
    verify_hashes(EVAL, historical["files_sha256"])
    for name, expected in retained["environment"]["harness_source_sha256"].items():
        # Check the immutable Git snapshot so an in-progress working copy cannot redefine the freeze.
        content = subprocess.check_output(["git", "-C", ROOT, "show", f"{criteria['reviewed_artifact_commit']}:eval/{name}"])
        require(hashlib.sha256(content).hexdigest() == expected, f"Frozen harness SHA-256 mismatch: {name}")
    verify_history(criteria, historical)
    verify_rendering(EVAL, criteria["level_a"]["retained_tables"])
    print("PASS: retained hashes, 720 historical episodes and all four byte-identical retained tables")
    if options.run:
        verify_run(options.run, options.checkout or criteria["reviewed_artifact_commit"],
                   options.require_linux, criteria, retained)


if __name__ == "__main__":
    main()
