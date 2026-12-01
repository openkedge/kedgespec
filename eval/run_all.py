"""Run bounded refinement verification, conformance tests, and E1-E4 against pinned KedgeSpec."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from pin_loader import write_env_manifest
from verify_cedar_refinement import run_refinement_verification
from run_e1_evolution import run_e1
from run_e2_modality import run_e2
from run_e3_aggregate import SEEDS as E3_SEEDS, run_e3
from run_e4_reasoning import SEEDS as E4_SEEDS, run_e4
from process_results import process_all


def main() -> None:
    results_dir = HERE / "results"
    results_dir.mkdir(parents=True, exist_ok=True)

    env = write_env_manifest(HERE / "env_manifest.json")
    seeds = {
        "bounded_cedar_refinement": "exhaustive_finite_domain (6,144 states + 384 native checks)",
        "E1_cross_plane_governance_evolution": "deterministic_enumerative (no RNG)",
        "E2_modality_preservation": "deterministic_enumerative (no RNG)",
        "E3_aggregate_safety_and_utilization": E3_SEEDS,
        "E4_typed_reasoning_and_revalidation_ablation": E4_SEEDS,
    }
    (HERE / "seed_manifest.json").write_text(json.dumps(seeds, indent=2) + "\n")
    print(f"Pinned KedgeSpec commit: {env['evaluated_commit']} (v{env['evaluated_package_version']})")

    # 1. Bounded Cedar refinement verifier
    ref = run_refinement_verification()
    print(f"Bounded Cedar refinement finished ({ref['domain_size']} states, {ref['native_differential_checks']} native checks).")

    # 2. Revision 4 conformance suite
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_conformance.py")
    runner = unittest.TextTestRunner(verbosity=1)
    test_res = runner.run(suite)
    if not test_res.wasSuccessful():
        sys.exit(1)

    # 3. Controlled experiments E1-E4
    e1 = run_e1()
    (results_dir / "e1_raw.json").write_text(json.dumps(e1, indent=2) + "\n")
    print("E1 finished.")

    e2 = run_e2()
    (results_dir / "e2_raw.json").write_text(json.dumps(e2, indent=2) + "\n")
    print("E2 finished.")

    e3 = run_e3()
    (results_dir / "e3_raw.json").write_text(json.dumps(e3, indent=2) + "\n")
    print("E3 finished.")

    e4 = run_e4()
    (results_dir / "e4_raw.json").write_text(json.dumps(e4, indent=2) + "\n")
    print("E4 finished.")

    summary = process_all()
    print("Processed summary and generated LaTeX tables -> eval/generated/eval_tables.tex")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
