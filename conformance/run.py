"""Run portable ACaC vectors against an external JSON process."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_suite():
    spec = json.loads((HERE / "specification-version.json").read_text())
    vectors = json.loads((HERE / "vectors.json").read_text())
    requirements = set()
    ids = set()
    profiles = spec["profiles"]
    for vector in vectors:
        profile = vector["profile"]
        ident = vector["id"]
        trace = vector["requirements"]
        if (ident in ids or profile not in profiles or not trace
            or any(not r.startswith(profile + "-") for r in trace)
            or not vector["expected"] or not vector["input"].get("scenario")):
            raise ValueError(f"Invalid or duplicate vector: {ident}")
        ids.add(ident)
        requirements.update(trace)
    return spec, vectors, requirements


def closure(profiles, claimed):
    pending = list(claimed)
    selected = set()
    while pending:
        profile = pending.pop()
        if profile not in selected:
            selected.add(profile)
            pending.extend(profiles[profile])
    return selected


def execute(command, vector, protocol, timeout):
    request = {k: vector[k] for k in ("id", "profile", "requirements", "input")}
    request["protocol"] = protocol
    try:
        proc = subprocess.run(command, input=json.dumps(request), text=True, capture_output=True,
                              timeout=timeout, check=False)
        if proc.returncode:
            return "FAILED", {"reason": f"Adapter exited {proc.returncode}", "stderr": proc.stderr[:1000]}
        result = json.loads(proc.stdout)
        if not isinstance(result, dict):
            return "FAILED", {"reason": "Adapter output must be an object"}
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return "FAILED", {"reason": str(exc)}
    status = result.get("status")
    if status in ("UNSUPPORTED", "SKIPPED"):
        return status, {"reason": result.get("reason", "")}
    if status != "OK" or not isinstance(observed := result.get("observed"), dict):
        return "FAILED", {"reason": "Expected status OK with typed observations"}
    differences = {}
    options = vector.get("allowed_variations", {})
    for key, expected in vector["expected"].items():
        actual = observed.get(key)
        values = options.get(key, [expected])
        if key not in observed or not any(type(actual) is type(value) and actual == value for value in values):
            differences[key] = {"expected": values, "observed": actual}
    if differences:
        return "FAILED", {"differences": differences}
    return "PASSED", {"observed": observed}


def run(spec, vectors, command, implementation, claims, timeout):
    selected = closure(spec["profiles"], claims)
    rows = []
    for v in vectors:
        row = {"id": v["id"], "profile": v["profile"], "requirements": v["requirements"]}
        if v["profile"] in selected:
            status, detail = execute(command, v, spec["protocol"], timeout)
        else:
            status, detail = "SKIPPED", {"reason": "profile outside claim and dependencies"}
        rows.append({**row, "status": status, **detail})

    profiles = {}
    for profile in selected:
        required = closure(spec["profiles"], [profile])
        matching = [r for r in rows if r["profile"] in required]
        has_all_profiles = {r["profile"] for r in matching} == required
        profiles[profile] = "PASSED" if has_all_profiles and all(r["status"] == "PASSED" for r in matching) else "FAILED"
    return {
        "specification_version": spec["version"], "protocol": spec["protocol"],
        "semantic_profile": spec["semantic_profile"],
        "semantic_profile_commit": spec["semantic_profile_commit"],
        "reference_specification": spec["reference_specification"],
        "claims_reference_specification_conformance": spec["claims_reference_specification_conformance"],
        "implementation": implementation, "claimed_profiles": claims, "profile_results": profiles,
        "counts": dict(Counter(r["status"] for r in rows)),
        "executed_vectors": sum(r["profile"] in selected for r in rows), "vectors": rows,
        "limitations": ["Finite behavioral vectors for the legacy semantic profile",
                        "Reference draft P1–P6 requirements have separate evidence",
                        "No independent security certification or deployment qualification"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--implementation", required=True)
    parser.add_argument("--profile", action="append", required=True, choices=load_suite()[0]["profiles"])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not command or options.timeout <= 0:
        parser.error("Provide an adapter command and a positive timeout")
    spec, vectors, _ = load_suite()
    report = run(spec, vectors, command, options.implementation, options.profile, options.timeout)
    with options.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report["profile_results"]))
    return 1 if "FAILED" in report["profile_results"].values() else 0


if __name__ == "__main__":
    sys.exit(main())
