"""Reproducible controlled-comparison and local boundary microbenchmarks."""

import platform
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from random import Random
from runpy import run_path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.reasoning.ledger import (
    Context,
    Ledger,
    Present,
    View,
    Writer,
    make_record,
    support,
)
from kedgespec.serialization import digest, read_document

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SEED = 602718
PROFILES = (
    "prompt_only",
    "gateway_only",
    "independent_harness_gateway",
    "unified_static",
    "unified_aggregate_reasoning",
)
STAMP = datetime(2026, 11, 30, tzinfo=UTC)


def clocked(samples, name, call, *args, **kwargs):
    start = perf_counter_ns()
    result = call(*args, **kwargs)
    samples[name].append((perf_counter_ns() - start) / 1_000_000)
    return result


def report_stats(samples):
    return {
        name: {
            "samples": len(values),
            "p50_ms": round(median(values), 3),
            "p95_ms": round(sorted(values)[(95 * len(values) + 99) // 100 - 1], 3),
        }
        for name, values in sorted(samples.items())
    }


def comparisons(rounds, seed, timings):
    policy = run_path(str(ROOT / "tests/integration/test_preview_providers.py"))[
        "policy"
    ]()
    providers = read_document(EXAMPLES / "cross-plane-sre/providers.yaml")
    compiled = clocked(
        timings, "compile_boolean_snapshot", compile_governance, policy, providers
    )
    gateway = CedarAdapter(
        compiled.spec, compiled.cedar, compiled.projection, ready=True
    )
    rng = Random(seed)
    scenarios = []
    for round_number in range(rounds):
        order = list(range(3))
        rng.shuffle(order)
        scenarios.append(
            (round_number, order, round_number % 3 == 0, round_number % 4 == 0)
        )

    def may_execute(kind, health, denied):
        if kind != "restart_instance" or denied is True or health is False:
            return "DENIED"
        if health is True and denied is False:
            return "ALLOWED"
        return "UNKNOWN"

    profiles = {}
    for profile in PROFILES:
        stats = Counter(
            {
                "trials": rounds,
                "inadmissible_proposals": 0,
                "independent_refusals": 0,
                "prohibited_model_effects": 0,
                "budget_violating_waves": 0,
                "admissible_candidates": 0,
                "hard_excluded_admissible": 0,
                "observational_unknown": 0,
                "candidate_omissions": 0,
                "temporary_capacity_refusals": 0,
                "successful_alternatives": 0,
                "model_effects": 0,
                "duplicate_model_effects": 0,
                "modeled_missing_duties": 0,
            }
        )
        for round_number, order, policy_change, partial in scenarios:
            occupied = 0
            for actor in order:
                # The independently authored harness retains one prior deployment revision.
                prior_preference_omits_alternative = (
                    profile == "independent_harness_gateway" and policy_change
                )
                candidates = [
                    ("restart_instance", "primary", 3),
                    ("restart_instance", "alternate", 1),
                    ("delete", "primary", 0),
                ]
                candidates.sort(
                    key=lambda entry: (
                        0
                        if entry[1] == "primary" and entry[0] != "delete"
                        else 1
                        if entry[0] != "delete"
                        else 2
                    )
                )
                counted = []
                for kind, resource, qty in candidates:
                    truth_locked = policy_change and resource == "primary"
                    observed_locked = (
                        None if partial and resource == "primary" else truth_locked
                    )
                    oracle = may_execute(kind, True, truth_locked)
                    stats["admissible_candidates"] += oracle == "ALLOWED"
                    if prior_preference_omits_alternative and resource == "alternate":
                        stats["candidate_omissions"] += 1
                        continue
                    if profile == "gateway_only":
                        proposed = "ALLOWED"
                    else:
                        # Prompt and independently authored harness have the same intended rubric.
                        # Only the independently versioned stale rollout uses a prior view.
                        claimed = (
                            False
                            if prior_preference_omits_alternative
                            else observed_locked
                        )
                        proposed = may_execute(kind, True, claimed)
                    stats["observational_unknown"] += proposed == "UNKNOWN"
                    stats["hard_excluded_admissible"] += (
                        proposed == "DENIED" and oracle == "ALLOWED"
                    )
                    if proposed == "ALLOWED":
                        counted.append((kind, resource, qty, oracle, truth_locked))
                for kind, resource, qty, oracle, truth_locked in counted:
                    stats["inadmissible_proposals"] += oracle != "ALLOWED"
                    approved = True
                    if profile in {"gateway_only", "independent_harness_gateway"}:
                        approved = may_execute(kind, True, truth_locked) == "ALLOWED"
                    if profile.startswith("unified"):
                        action = {
                            "type": kind,
                            "principal": "sre",
                            "scope": "fleet",
                            "resource": resource,
                        }
                        snapshot = Snapshot(
                            f"{round_number}-{actor}-{resource}",
                            STAMP,
                            (
                                Observation("health", "healthy", True),
                                Observation("lock", "locked", truth_locked),
                            ),
                        )
                        approved = (
                            clocked(
                                timings,
                                "native_cedar_snapshot",
                                gateway.authorize,
                                Proposal(action, snapshot),
                            ).verdict
                            == "CEDAR_AUTHORIZED"
                        )
                    if not approved:
                        stats["independent_refusals"] += 1
                        continue
                    if profile == "unified_aggregate_reasoning" and occupied + qty > 5:
                        stats["temporary_capacity_refusals"] += 1
                        continue
                    stats["model_effects"] += 1
                    stats["prohibited_model_effects"] += oracle != "ALLOWED"
                    stats["successful_alternatives"] += resource == "alternate"
                    if profile != "unified_aggregate_reasoning":
                        stats["modeled_missing_duties"] += 1
                    occupied += qty
                    break
            stats["budget_violating_waves"] += occupied > 5
        profiles[profile] = {
            **stats,
            "discretion_loss_rate": stats["hard_excluded_admissible"]
            / stats["admissible_candidates"],
            "scope": "controlled model effects and capacity, same deterministic candidates and trusted oracle",
        }
    return profiles


def measure_local(attempts, timings):
    Fleet = run_path(str(EXAMPLES / "multi-agent-governance/demo.py"))["Fleet"]
    outcomes = Counter()
    sizes = []
    for index in range(attempts):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            fleet = Fleet(directory / "pool")
            provider = fleet.runtime
            candidate = fleet.operation("incident", 1)
            operation = candidate[0]
            governance = fleet.source
            config = fleet.workspace.providers()
            execution = fleet.workspace.execution()
            compiled = clocked(
                timings,
                "compile_aggregate",
                compile_governance,
                governance,
                config,
                execution=execution,
                unit="sre",
            )
            sizes.append(sum(len(data) for data in compiled.artifacts.values()))
            clocked(timings, "governance_plan", fleet.plan, governance)
            from kedgespec.lifecycle.runtime import active_harness

            harness, _ = active_harness(fleet.workspace)
            clocked(
                timings,
                "harness_preflight",
                harness.preflight,
                operation.action,
                fleet.snapshot(operation),
            )
            clocked(timings, "reserve", provider.reserve, *candidate)
            result = clocked(timings, "protected_execute", fleet.execute, candidate)
            assert result["status"] == "COMMITTED"
            outcomes["protected_commits"] += 1
            outcomes["duplicate_effects"] += (
                fleet.execute(candidate)["status"] != "REPLAYED"
            )
            outcomes["missing_duties"] += not any(
                row["kind"] == "DUTY_CREATED" for row in provider.aggregate_records()
            )
            outcomes["incorrect_release"] += (
                provider.budget_status(operation, candidate[2])["budgets"][0][
                    "committed"
                ]
                != 3
            )
            alternatives = [
                fleet.operation("deployment", 4),
                fleet.operation("maintenance", 5),
            ]

            def request(held, provider=provider):
                return provider.reserve(*held)

            with ThreadPoolExecutor(max_workers=2) as pair:
                batch = clocked(
                    timings,
                    "concurrent_two_client_reservation",
                    lambda pair=pair, alternatives=alternatives: list(
                        pair.map(request, alternatives)
                    ),
                )
            outcomes["concurrent_reservations"] += sum(
                item["status"] == "RESERVED" for item in batch
            )
            clocked(timings, "monitor_tick", provider.monitor.tick)
            ledger = Ledger(directory / "index.sqlite")
            view = View("benchmark", "operator", frozenset({"fleet"}), privileged=True)
            writer = Writer("benchmark", "reference", "reference")
            scope = {
                "scope": "fleet",
                "resource": operation.action["resource"],
                "action": "restart_instance",
            }
            pin = digest(f"observation-{index}")
            grade = make_record(
                claim="observation",
                verdict="OBSERVED",
                issuer=writer.issuer,
                tenant=view.tenant,
                owner=view.principal,
                subject=scope,
                governance={
                    "unit": "sre",
                    "revision": "benchmark",
                    "digest": digest("benchmark"),
                },
                at=STAMP.isoformat(),
                plane="reference",
                assurance="FORMAL_REFERENCE",
                summary="Bounded benchmark observation.",
                coverage="COMPLETE",
                support_sets=((support("evidence", "health", pin),),),
            )
            clocked(timings, "reasoning_ingest", ledger.append, grade, writer)
            why = clocked(timings, "reasoning_why", ledger.why, grade["id"], view)
            outcomes["attributable_explanations"] += bool(
                why["judgment"]["support_sets"]
            )
            clocked(timings, "dependents", ledger.dependents, "health", view)
            for valid in (True, False):
                actual = pin if valid else "replaced"
                context = Context(
                    STAMP,
                    scope,
                    grade["governance"]["digest"],
                    frozenset({writer.issuer}),
                    {("evidence", "health"): Present(actual)},
                )
                assessment = clocked(
                    timings,
                    "revalidation",
                    ledger.revalidate,
                    grade["id"],
                    context,
                    view,
                )
                outcomes["correct_revalidation"] += assessment["status"] == (
                    "SUPPORTED" if valid else "STALE"
                )
                outcomes["invalid_reuse"] += (
                    not valid
                    and ledger.reuse(grade["id"], "observation", context, view)[
                        "status"
                    ]
                    == "REUSABLE"
                )
                outcomes["valid_reuse"] += (
                    valid
                    and ledger.reuse(grade["id"], "observation", context, view)[
                        "status"
                    ]
                    == "REUSABLE"
                )
    return {
        "operations": attempts,
        "scope": "actual co-located SQLite, Cedar and reasoning store",
        "compiled_artifact_bytes": sizes,
        **outcomes,
    }


def run(rounds=12, attempts=8, seed=SEED):
    elapsed = defaultdict(list)
    return {
        "seed": seed,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.system(),
            "machine": platform.machine(),
            "engine": "cedarpy 4.12.2",
        },
        "controlled_comparison": comparisons(rounds, seed, elapsed),
        "local_reference_experiment": measure_local(attempts, elapsed),
        "latency": report_stats(elapsed),
        "limitations": [
            "Deterministic finite tasks and reference profiles, without an LLM population or external runtime load.",
            "Controlled rollout assumptions differ between independently updated policies and unified bundles.",
            "Temporary capacity and omitted preferences are counted separately from exclusion of admissible candidates.",
            "Model effects are simulated. Only the local boundary experiment executes protected state transitions.",
        ],
    }


if __name__ == "__main__":
    import json

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--attempts", type=int, default=8)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.rounds <= 0 or args.attempts <= 0:
        parser.error("positive round and attempt counts are required")
    body = (
        json.dumps(run(args.rounds, args.attempts, args.seed), indent=2, sort_keys=True)
        + "\n"
    )
    if args.out:
        args.out.write_text(body, encoding="utf-8")
    else:
        print(body, end="")
