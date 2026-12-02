"""Run a claimed subset of acac-portable/0.2 via JSON stdin/stdout."""

import argparse
import json
import math
import subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(directory=HERE):
    def read(name):
        return json.loads((directory / f"{name}.json").read_text())

    spec, requirements, vectors = read("profile"), read("requirements"), read("vectors")
    traced = {row["id"]: set(row["vectors"]) for row in requirements}
    identifiers = set()
    for row in vectors:
        key = row["id"]
        if (
            key in identifiers
            or row["profile"] not in spec["profiles"]
            or row["category"] not in spec["categories"]
            or not row["requirements"]
            or any(key not in traced.get(r, ()) for r in row["requirements"])
            or not row["input"].get("scenario")
            or not row["expected"]
            or not row.get("allowed_variations", {}).keys() <= row["expected"].keys()
        ):
            raise ValueError(f"Invalid current-generation vector: {key}")
        identifiers.add(key)
    for requirement, bindings in traced.items():
        if bindings != {
            row["id"] for row in vectors if requirement in row["requirements"]
        }:
            raise ValueError(f"Unresolved vector binding for {requirement}")
    for name, dependencies in spec["profiles"].items():
        if name in closure(spec, dependencies) or not any(
            v["profile"] == name for v in vectors
        ):
            raise ValueError(f"Invalid profile dependencies or empty profile: {name}")
    return spec, vectors


def closure(spec, requested):
    remaining = list(requested)
    selected = set()
    while remaining:
        name = remaining.pop()
        if name not in selected:
            selected.add(name)
            remaining.extend(spec["profiles"][name])
    return selected


def canonical(value):
    # Comparing the serialized value also checks nested Boolean/integer distinctions.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def execute(spec, vector, command, timeout):
    frame = {
        key: vector[key]
        for key in ("id", "profile", "category", "requirements", "input")
    }
    frame["protocol"] = spec["protocol"]
    try:
        child = subprocess.run(
            command,
            input=canonical(frame),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
        if child.returncode:
            return {
                "status": "FAILED",
                "reason": f"adapter exited {child.returncode}",
                "diagnostic": child.stderr[-800:],
            }
        reply = json.loads(child.stdout)
        if (
            not isinstance(reply, dict)
            or reply.get("protocol") != frame["protocol"]
            or reply.get("id") != frame["id"]
        ):
            raise ValueError("adapter response must match request protocol and ID")
        if reply.get("status") == "UNSUPPORTED":
            return {
                "status": "UNSUPPORTED",
                "reason": str(reply.get("reason", "unspecified")),
            }
        if reply.get("status") != "OK" or not isinstance(reply.get("observed"), dict):
            raise ValueError("expected typed observations")
        observed = reply["observed"]
        canonical(observed)
        differences = {}
        for key, expected in vector["expected"].items():
            variants = [expected, *vector.get("allowed_variations", {}).get(key, [])]
            if key not in observed or not any(
                canonical(observed[key]) == canonical(item) for item in variants
            ):
                differences[key] = {"expected": variants, "observed": observed.get(key)}
        return (
            {"status": "FAILED", "differences": differences}
            if differences
            else {
                "status": "PASSED",
                "observed": observed,
            }
        )
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "FAILED", "reason": str(exc)}


def run(spec, vectors, command, claims, implementation, timeout):
    selected = closure(spec, claims)
    rows = []
    for vector in vectors:
        profile = vector["profile"]
        result = (
            execute(spec, vector, command, timeout)
            if profile in selected
            else {"status": "UNCLAIMED"}
        )
        rows.append(
            {key: vector[key] for key in ("id", "profile", "category", "requirements")}
            | result
        )
    results = {
        name: "PASSED"
        if all(
            row["status"] == "PASSED"
            for row in rows
            if row["profile"] in closure(spec, [name])
        )
        else "FAILED"
        for name in sorted(selected)
    }
    return {
        "protocol": spec["protocol"],
        "semantic_profile": spec["semantic_profile"],
        "reference_specification": spec["reference_specification"],
        "implementation": implementation,
        "claimed_profiles": claims,
        "profile_results": results,
        "unclaimed_profiles": sorted(spec["profiles"].keys() - selected),
        "counts": dict(Counter(row["status"] for row in rows)),
        "unsupported_requirements": sorted(
            {
                r
                for row in rows
                if row["status"] == "UNSUPPORTED"
                for r in row["requirements"]
            }
        ),
        "operational_qualification": "NOT_ASSESSED",
        "vectors": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", action="append", required=True)
    parser.add_argument("--implementation", required=True)
    parser.add_argument(
        "--suite",
        type=Path,
        default=HERE,
        help="Use a separate portable profile and vector directory",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        spec, vectors = load(args.suite)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(f"cannot load portable suite: {exc}")
    unknown = set(args.profile) - spec["profiles"].keys()
    if unknown:
        parser.error(f"unknown profiles: {', '.join(sorted(unknown))}")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("an adapter and positive finite timeout are required")
    report = run(
        spec, vectors, command, args.profile, args.implementation, args.timeout
    )
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    print(canonical(report["profile_results"]))
    return int("FAILED" in report["profile_results"].values())


if __name__ == "__main__":
    raise SystemExit(main())
