#!/usr/bin/env python3
"""Run bounded TLC model checks and the unbounded-integer Z3 refinement checks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

FORMAL = Path(__file__).resolve().parent
TLA = FORMAL / "tla"
TLC_VERSION = "1.7.4"
TLC_URL = (
    f"https://github.com/tlaplus/tlaplus/releases/download/v{TLC_VERSION}/tla2tools.jar"
)
TLC_SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
TLC_SUCCESS = "Model checking completed. No error has been found."
TLC_INVARIANT = re.compile(r"^Error: Invariant (\w+) is violated\.$", re.MULTILINE)
TLC_STATES = re.compile(r"([\d,]+) distinct states found, 0 states left on queue\.")
TIMEOUT = 180

MUTANTS = {
    "AtomicRequirementComposition_Mutant_BypassApproval": "AllMandatoryAtCommit",
    "AtomicRequirementComposition_Mutant_StaleEvidence": "AllMandatoryAtCommit",
    "AtomicRequirementComposition_Mutant_PrematureRelease": "LiabilityPreserved",
    "AtomicRequirementComposition_Mutant_NonAtomicConsumption": "AtomicOutcome",
    "ExternalEffectDelivery_Mutant_EarlyAck": "AckRequiresDuty",
    "ExternalEffectDelivery_Mutant_ObservationDeadline": "EventTimeDeadline",
    "RegisteredComposition_Mutant_PromoteCapability": "ReviewedReadiness",
    "RegisteredComposition_Mutant_SplitStore": "CommonWriter",
    "RegisteredComposition_Mutant_Misbound": "ExactOriginal",
    "RegisteredComposition_Mutant_MissingDuty": "CompleteEffect",
    "ReservationDraining_Mutant_AdmitWhileDraining": "AdmitSafety",
    "ReservationDraining_Mutant_UnverifiedRecovery": "DrainingModeBound",
    "ReservationDraining_Mutant_UnfencedRelease": "UnknownReleaseRequiresFence",
    "SplitStoreRecovery_Mutant_ReissueWithoutFence": "LogicalIntentAtMostOnce",
    "SplitStoreRecovery_Mutant_UnlockedSplitStore": "NoStaleEpochCommit",
}


@dataclass(frozen=True)
class Result:
    name: str
    passed: bool
    detail: str
    expected_invariant: str | None = None
    observed_invariants: tuple[str, ...] = ()
    states: int | None = None
    counterexample: str | None = None


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def download_jar(path):
    try:
        with (
            urllib.request.urlopen(TLC_URL, timeout=45) as response,
            path.open("wb") as output,
        ):
            shutil.copyfileobj(response, output)
    except urllib.error.URLError as exc:
        # Some Python installations lack their own CA bundle even though curl
        # can verify the connection with the operating system's trust store.
        curl = shutil.which("curl")
        if not isinstance(exc.reason, ssl.SSLCertVerificationError) or not curl:
            raise
        result = subprocess.run(
            [
                curl,
                "--fail",
                "--location",
                "--silent",
                "--show-error",
                "--max-time",
                "45",
                "--output",
                str(path),
                TLC_URL,
            ],
            check=False,
        )
        if result.returncode:
            raise OSError(
                f"TLC download failed (curl exit {result.returncode})"
            ) from exc


def locate_jar(explicit):
    if explicit:
        jar = Path(explicit).expanduser().resolve()
        if not jar.is_file():
            raise FileNotFoundError(f"Cannot find TLC jar at {jar}")
        if sha256(jar) != TLC_SHA256:
            raise ValueError(
                f"Externally supplied TLC jar does not match pinned {TLC_VERSION} SHA-256"
            )
        return jar

    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")).expanduser()
    jar = cache / "kedgespec" / "formal" / f"tla2tools-{TLC_VERSION}.jar"
    if jar.is_file() and sha256(jar) == TLC_SHA256:
        return jar.resolve()

    jar.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=jar.parent) as staging:
        download = Path(staging) / jar.name
        print(f"Downloading TLC {TLC_VERSION} to {jar}", flush=True)
        download_jar(download)
        if sha256(download) != TLC_SHA256:
            raise ValueError(f"SHA-256 mismatch for TLC {TLC_VERSION}")
        download.replace(jar)
    return jar.resolve()


def configurations():
    configs = {path.stem: path for path in TLA.glob("*.cfg")}
    modules = sorted((path.stem for path in TLA.glob("*.tla")), key=len, reverse=True)
    if not modules:
        raise ValueError("No TLA+ modules found")
    missing = (MUTANTS.keys() | set(modules)) - configs.keys()
    if missing:
        raise ValueError(f"Missing TLC configurations: {', '.join(sorted(missing))}")

    for name, path in sorted(configs.items()):
        module = next(
            (mod for mod in modules if name == mod or name.startswith(mod + "_")), None
        )
        if module is None or ("_Mutant_" in name and name not in MUTANTS):
            raise ValueError(f"No expected model check registered for {path.name}")
        yield module, path, MUTANTS.get(name)


def run_tlc(java, jar, module, config, expected, workdir, verbose):
    command = [
        java,
        "-XX:+UseParallelGC",
        "-Xmx1g",
        "-cp",
        str(jar),
        "tlc2.TLC",
        "-workers",
        "1",
        "-metadir",
        str(workdir / config.stem),
        "-config",
        config.name,
        module,
    ]
    try:
        check = subprocess.run(
            command,
            cwd=TLA,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        print((exc.stdout or b"").decode(errors="replace"), end="")
        return Result(config.stem, False, f"TLC timed out after {TIMEOUT}s")

    violations = TLC_INVARIANT.findall(check.stdout)
    if expected:
        passed = (
            check.returncode > 0
            and violations == [expected]
            and TLC_SUCCESS not in check.stdout
        )
        detail = (
            f"Caught {expected}"
            if passed
            else f"Expected {expected} (exit {check.returncode})"
        )
    else:
        states = TLC_STATES.search(check.stdout)
        passed = (
            check.returncode == 0
            and TLC_SUCCESS in check.stdout
            and bool(states)
            and not violations
        )
        detail = (
            f"{states[1]} states, 0 violations"
            if passed
            else f"Expected exhaustive success (exit {check.returncode})"
        )

    if verbose or not passed:
        print(f"\n{config.stem}\n{check.stdout}", end="")
    states = TLC_STATES.search(check.stdout)
    trace = check.stdout.split("Error: The behavior up to this point is:", 1)
    return Result(
        config.stem,
        passed,
        detail,
        expected,
        tuple(violations),
        int(states[1].replace(",", "")) if states else None,
        trace[1].split("Finished in", 1)[0].strip() if len(trace) == 2 else None,
    )


def run_smt():
    try:
        check = subprocess.run(
            [sys.executable, str(FORMAL / "smt" / "verify_nir_refinement_z3.py")],
            cwd=FORMAL.parent,
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Result(
            "NIR / Cedar (Z3)", False, f"Z3 verifier timed out after {TIMEOUT}s"
        )
    print(check.stdout, end="")
    if check.stderr:
        print(check.stderr, end="", file=sys.stderr)
    if check.returncode:
        return Result(
            "NIR / Cedar (Z3)", False, f"Unexpected verifier exit {check.returncode}"
        )
    return Result(
        "NIR / Cedar (Z3)",
        True,
        "2 unsat, 5 sat controls, tenet edit identical",
        counterexample=check.stdout,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tla-jar", default=os.environ.get("TLA_JAR"), help="Path to a local TLC jar"
    )
    parser.add_argument(
        "--verbose", action="store_true", help="Show TLC logs and counterexample traces"
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="Write machine-readable tool, model and outcome evidence",
    )
    parser.add_argument(
        "--bounded-composition",
        action="store_true",
        help="Also execute the separate finite-state composition model",
    )
    args = parser.parse_args()

    results = []
    toolchain = {}
    try:
        checks = list(configurations())
        java = shutil.which("java")
        if java is None:
            raise FileNotFoundError("Java is required to run TLC")
        jar = locate_jar(args.tla_jar)
        resolved_java = Path(java).resolve()
        java_version = subprocess.run(
            [java, "-version"], text=True, capture_output=True, check=True, timeout=15
        )
        toolchain.update(
            java={
                "sha256": sha256(resolved_java),
                "version": (java_version.stderr or java_version.stdout).strip(),
            },
            tlc={"distribution": TLC_VERSION, "sha256": sha256(jar)},
        )
        with tempfile.TemporaryDirectory(prefix="kedgespec-tlc-") as metadata:
            for module, config, expected in checks:
                print(f"Checking {config.stem}", flush=True)
                results.append(
                    run_tlc(
                        java,
                        jar,
                        module,
                        config,
                        expected,
                        Path(metadata),
                        args.verbose,
                    )
                )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        results.append(Result("TLC setup", False, str(exc)))

    print("Checking NIR / Cedar refinement", flush=True)
    results.append(run_smt())
    try:
        toolchain["z3"] = version("z3-solver")
    except PackageNotFoundError:
        toolchain["z3"] = None
    bmc = None
    bmc_source = FORMAL.parent / "eval/verify_distributed_composition.py"
    if args.bounded_composition:
        try:
            result = subprocess.run(
                [sys.executable, str(bmc_source)],
                capture_output=True,
                text=True,
                timeout=TIMEOUT,
                check=False,
            )
            bmc = json.loads(result.stdout)
            valid = result.returncode == 0 and bmc.get("all_clean_passed") is True
            results.append(
                Result("Bounded composition", valid, "Finite-state models A and B")
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            results.append(Result("Bounded composition", False, str(exc)))
    if args.report:
        inputs = [
            *TLA.glob("*.tla"),
            *TLA.glob("*.cfg"),
            *list((FORMAL / "smt").glob("*.py")),
        ]
        if args.bounded_composition and bmc_source.exists():
            inputs.append(bmc_source)
        evidence = {
            "version": "acac-formal-evidence/1",
            "toolchain": toolchain,
            "inputs": {
                str(path.relative_to(FORMAL.parent)): sha256(path)
                for path in sorted(inputs)
            },
            "checks": [asdict(result) for result in results],
            "bounded_composition": bmc,
            "status": "PASSED"
            if all(result.passed for result in results)
            else "FAILED",
        }
        args.report.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    width = max(len(result.name) for result in results)
    print(f"\n{'Check':<{width}}  Result  Detail")
    print(f"{'-' * width}  ------  ------")
    for result in results:
        status = "PASS" if result.passed else "FAIL"
        print(f"{result.name:<{width}}  {status:6}  {result.detail}")
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
