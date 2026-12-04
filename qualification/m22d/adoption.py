#!/usr/bin/env python3
"""Repeat the maintainer-run M21 separate consumer from an installed wheel."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
M21_PIN = "sha256:8d4cf0047c0ba2ff53d7396e9fcc77cfccc87475211d7575b5b3bee1629dc562"
M21_COMPOSITION = (
    "sha256:8947153ec039e720855b8cb1fef85f3a7b0bfa492048baff2c65eaa0a96f90e6"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=5)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir()
    executable = args.python.absolute()
    env = {key: val for key, val in os.environ.items() if key != "PYTHONPATH"}
    consumer = args.out / "consumer"
    shutil.copytree(ROOT / "examples/independent-provider-trial", consumer)
    installed, version = json.loads(
        subprocess.check_output(
            [
                executable,
                "-c",
                (
                    "import json,kedgespec; from importlib.metadata import version; "
                    "print(json.dumps([kedgespec.__file__,version('kedgespec')]))"
                ),
            ],
            cwd=consumer,
            env=env,
            text=True,
        )
    )
    assert Path(installed).is_relative_to(executable.parent.parent)
    assert version in args.wheel.name
    site_packages = Path(installed).parent.parent
    with ZipFile(args.wheel) as artifact:
        for name in artifact.namelist():
            if name.startswith("kedgespec/") and not name.endswith("/"):
                assert (site_packages / name).read_bytes() == artifact.read(name), name
    command = [
        executable,
        "-m",
        "allocation_trial",
        "--composition",
        "--expected-version",
        version,
    ]
    runs = []
    for index in range(args.repetitions):
        start = time.perf_counter_ns()
        review = json.loads(
            subprocess.check_output(
                [*command, "plan"], cwd=consumer, env=env, text=True
            )
        )
        plan_ms = (time.perf_counter_ns() - start) / 1e6
        assert (
            review["pin"] == M21_PIN
            and review["qualification"]["composition"]["id"] == M21_COMPOSITION
        )
        output = args.out / f"run-{index + 1}"
        start = time.perf_counter_ns()
        result = json.loads(
            subprocess.check_output(
                [
                    *command,
                    "run",
                    "--approved-pin",
                    review["pin"],
                    "--reviewed-composition",
                    review["qualification"]["composition"]["id"],
                    "--out",
                    output,
                ],
                cwd=consumer,
                env=env,
                text=True,
            )
        )
        elapsed = (time.perf_counter_ns() - start) / 1e6
        runs.append(
            {"plan_process_ms": plan_ms, "run_process_ms": elapsed, "result": result}
        )
    with args.wheel.open("rb") as stream:
        wheel_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    report = {
        "status": "MAINTAINER_REPLAY",
        "candidate": {
            "version": version,
            "wheel": args.wheel.name,
            "sha256": wheel_hash,
        },
        "independent_participants": 0,
        "application_code_changes": 0,
        "review_steps": [
            "inspect the plan",
            "review the installation pin",
            "review the composition identity",
        ],
        "runs": runs,
    }
    (args.out / "adoption.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
