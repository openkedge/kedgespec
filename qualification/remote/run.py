"""Run the M10 portable checks and the existing disposable native SQL fixture."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NATIVE = ROOT / "examples/external-protected-reservation/qualify.py"
CHECKS = (
    "tests.integration.test_portable_execution.PortableExecution",
    "tests.execution.test_protected_restart.RestartConformance.test_system_clock_rejects_future_and_expired_evidence_after_restart",
)
SOURCE_FILES = (
    "src/kedgespec/lifecycle/external.py",
    "tests/integration/test_portable_execution.py",
    "tests/execution/test_protected_restart.py",
    "examples/external-protected-reservation/qualify.py",
    "qualification/remote/profile.json",
    "qualification/remote/run.py",
)


class CampaignResult(unittest.TextTestResult):
    """Capture the case verdicts alongside the normal unittest diagnostics."""

    def __init__(self, *args):
        super().__init__(*args)
        self.passed: list[str] = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed.append(test.id())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_portable(output: Path) -> dict:
    sys.path.insert(0, str(ROOT))
    with (output / "portable.log").open("x") as log:
        result = unittest.TextTestRunner(
            stream=log, resultclass=CampaignResult, verbosity=2
        ).run(unittest.defaultTestLoader.loadTestsFromNames(CHECKS))
    return {
        "status": "PASSED"
        if result.wasSuccessful() and not result.skipped
        else "FAILED",
        "transport_scope": "native wire contract with controlled responses; no external provider claims",
        "cases_observed": result.testsRun,
        "passed": result.passed,
        "failures": [test.id() for test, _ in result.failures],
        "errors": [test.id() for test, _ in result.errors],
        "skipped": [test.id() for test, _ in result.skipped],
        "log_sha256": sha256(output / "portable.log"),
    }


def run_native(args: argparse.Namespace) -> dict:
    output = args.output / "native"
    command = [sys.executable, str(NATIVE), "--out", str(output)]
    for option, path in (
        ("--upstream", args.upstream),
        ("--postgres-bindir", args.postgres_bindir),
        ("--etcd", args.etcd),
    ):
        if path is not None:
            command.extend((option, str(path.resolve())))
    # Use only expected build/locale settings. Fixture credentials are enrolled by the native runner.
    keys = (
        "HOME",
        "PATH",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "CARGO_TARGET_DIR",
        "CARGO_PROFILE_DEV_DEBUG",
        "CARGO_INCREMENTAL",
        "CARGO_BUILD_JOBS",
    )
    environment = {name: os.environ[name] for name in keys if name in os.environ}
    with (args.output / "native-driver.log").open("x") as log:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
    summary_path = output / "qualification.json"
    summary = (
        json.loads(summary_path.read_text())
        if summary_path.is_file()
        else {"status": "QUALIFICATION_FAILED"}
    )
    valid = {
        "QUALIFIED_DISPOSABLE_FIXTURE": 0,
        "QUALIFICATION_FAILED": 1,
        "BLOCKED_ENVIRONMENT": 3,
    }
    if valid.get(summary["status"]) != completed.returncode:
        summary["status"] = "QUALIFICATION_FAILED"
    return {
        **summary,
        "driver_exit_code": completed.returncode,
        "driver_log_sha256": sha256(args.output / "native-driver.log"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New private evidence directory"
    )
    parser.add_argument(
        "--upstream", type=Path, help="Checkout of the exact KedgeFlow provider pin"
    )
    parser.add_argument("--postgres-bindir", type=Path)
    parser.add_argument("--etcd", type=Path)
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.mkdir(mode=0o700, parents=True)
    profile = json.loads((HERE / "profile.json").read_text())
    portable = run_portable(args.output)
    native = run_native(args)
    outcome = (
        "FAILED"
        if portable["status"] != "PASSED" or native["status"] == "QUALIFICATION_FAILED"
        else "Q1"
        if native["status"] == "QUALIFIED_DISPOSABLE_FIXTURE"
        else "Q0"
    )
    report = {
        "profile": profile["id"],
        "highest_level": outcome if outcome in profile["levels"] else None,
        "cross_host_status": "BLOCKED_REMOTE_ENVIRONMENT",
        "environment": {
            "system": platform.platform(),
            "python": platform.python_version(),
        },
        "source_sha256": {name: sha256(ROOT / name) for name in SOURCE_FILES},
        "portable": portable,
        "native": native,
        "readiness": profile["readiness"],
    }
    (args.output / "qualification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                key: report[key]
                for key in ("profile", "highest_level", "cross_host_status")
            },
            indent=2,
        )
    )
    return 1 if outcome == "FAILED" else 3 if outcome == "Q0" else 0


if __name__ == "__main__":
    sys.exit(main())
