"""Run public examples with an installed wheel or source distribution."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import subprocess
import sys
from importlib import metadata, util
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import url2pathname

from verify_public_release import require, sha256


def run(root: Path, *arguments: str) -> str:
    return subprocess.check_output([sys.executable, *arguments], cwd=root, text=True)


def cli(root: Path, *arguments: str) -> str:
    return run(root, "-m", "kedgespec", *arguments)


def starter(root: Path, work: Path) -> str:
    workspace, plan = work / "starter", work / "starter.plan.json"
    require(json.loads(cli(root, "doctor"))["status"] == "READY", "Install diagnostics failed")
    cli(root, "init", "--workspace", str(workspace))
    cli(root, "plan", "--workspace", str(workspace), "--out", str(plan))
    require(plan.is_file() and json.loads(plan.read_text()), "Starter plan missing")
    return "READY; initialized a workspace and wrote a plan"


def consumer(root: Path, work: Path, version: str) -> str:
    trial = root / "examples/independent-provider-trial"
    command = ("-m", "allocation_trial", "--expected-version", version)
    review = json.loads(run(trial, *command, "plan"))
    report = json.loads(run(trial, *command, "run", "--approved-pin", review["pin"],
                            "--out", str(work / "consumer")))
    require(report["built_in_action_changes"] == 0 and report["reconciled"] and report["release"],
            "Separate consumer did not retain the original outcome and release capacity")
    return "separate allocation consumer recovered an original receipt and verified release"


def observe(root: Path, work: Path) -> str:
    policy = work / "policy.json"
    tools = work / "tools.json"
    existing = "examples/governance-lifecycle"
    sample = "examples/brownfield-adoption"
    policy.write_text(
        cli(
            root,
            "import",
            "cedar",
            f"{existing}/existing.cedar",
            "--bindings",
            f"{existing}/bindings.yaml",
        )
    )
    tools.write_text(cli(root, "import", "harness", f"{sample}/existing-tools.yaml"))
    assessment = json.loads(
        cli(
            root,
            "analyze",
            str(policy),
            str(tools),
            "--inventory",
            f"{sample}/inventory.json",
        )
    )
    require(
        any(
            row["kind"] == "AUTHORITY_DRIFT"
            and row["gateway"]["decision"] == "DENY"
            and row["harness"]["visible"]
            for row in assessment["findings"]
        ),
        "Observe did not report the expected native Cedar denial and visible tool",
    )
    return "AUTHORITY_DRIFT: DENY, tool visible"


def compile_policy(root: Path, work: Path) -> str:
    declaration = "examples/developer-adoption/governance.yaml"
    options = (
        "--providers",
        "examples/cross-plane-sre/providers.yaml",
        "--execution",
        "examples/governed-execution/provider.yaml",
        "--unit",
        "restart-adoption",
    )
    cli(root, "validate", declaration)
    require(
        json.loads(cli(root, "normalize", declaration))["artifact"]["version"] == "0.6",
        "Unexpected normalized profile",
    )
    report = json.loads(
        cli(root, "compile", declaration, *options, "--out", str(work / "compiled"))
    )
    require(
        report["deployment_status"] == "READY_FOR_EFFECT_ADMISSION",
        "Compile did not produce effect-ready output",
    )
    updated = work / "next.yaml"
    updated.write_text(
        (root / declaration)
        .read_text()
        .replace("revision: restart-1", "revision: restart-2")
        .replace(
            "resources: instance-console", "resources: [instance-console, instance-b]"
        )
    )
    changed = json.loads(
        cli(root, "plan", declaration, str(updated), *options, "--finite", "--review")
    )
    review = changed["review"]
    require(
        review["authority"]["contraction"] == "WITNESSED"
        and review["authority"]["expansion"] == "UNKNOWN"
        and any(row["rule"] == "protect-console" for row in review["rules"]),
        "Compile did not identify the expected hard-policy change",
    )
    return "READY_FOR_EFFECT_ADMISSION; contraction WITNESSED"


def provider(root: Path) -> str:
    report = json.loads(run(root, "examples/extensible-governed-execution/demo.py"))
    require(
        report["missing_approval"] == "REQUIREMENT_OUTSTANDING"
        and report["lost_ack"] == "OUTCOME_UNKNOWN"
        and report["reconciled"]["phase"] == "HISTORICAL_RESULT"
        and report["resource"]["version"] == 1
        and report["resource"]["value"] == "test-only",
        "Registered provider did not preserve its exact original effect",
    )
    return "REQUIREMENT_OUTSTANDING; HISTORICAL_RESULT; target version 1"


def composed(root: Path) -> str:
    result = json.loads(run(root, "examples/compositional-governance/demo.py"))
    require(
        result["composition"]["status"] == "QUALIFIED_ATOMIC_COMPOSITION"
        and result["preferred"] == "REQUIREMENT_OUTSTANDING"
        and result["alternative"] == "EFFECT_COMMITTED"
        and result["revoked"] == "APPROVAL_REVOKED"
        and sorted(result["concurrent_reservations"])
        == ["REFUSED", "REFUSED", "RESERVED"]
        and result["unsupported"] == "UNSUPPORTED_OR_UNRESOLVED"
        and bool(result["reconciled_receipt"] and result["duty"])
        and sum(row["restart_count"] for row in result["observed_target"].values())
        == 2,
        "Composed demo did not observe the expected effects, refusal and recovery",
    )
    return "QUALIFIED_ATOMIC_COMPOSITION; one winning hold, two observed restarts"


def assure(root: Path, work: Path) -> str:
    cli(root, "doctor", "--integration", "agents", "--integration", "langgraph")
    report = json.loads(
        run(root, "examples/interoperable-agent-governance/demo.py", "--out", str(work))
    )
    require(
        set(report["frameworks"]) == {"langgraph", "openai-agents"},
        "Expected both native frameworks",
    )
    for result in report["frameworks"].values():
        require(
            (
                result["denied"]["code"],
                result["preference"],
                result["less_preferred"]["status"],
                result["restart_count"],
            )
            == ("RESERVATION_INELIGIBLE", "RIGHT_PREFERRED", "COMMITTED", 1),
            "The governed framework did not independently refuse and commit the expected calls",
        )
    duties = json.loads(
        cli(
            root,
            "obligations",
            "--workspace",
            str(work / "sdk"),
            "list",
            "--status",
            "pending",
        )
    )
    require(
        len(duties["obligations"]) == 1
        and duties["obligations"][0]["state"] == "PENDING",
        "Expected one persisted pending duty",
    )
    return "LangGraph and OpenAI Agents SDK: RESERVATION_INELIGIBLE, COMMITTED, one restart each"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", type=Path, required=True)
    parser.add_argument("--distribution", choices=("wheel", "sdist"), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frameworks", action="store_true")
    args = parser.parse_args()
    root = args.examples.resolve()
    require(not (root / ".git").exists(), "Run against an extracted public bundle")
    require(
        cli(root, "--version").strip() == f"kedgespec {args.version}",
        "Installed version differs",
    )
    origin = json.loads(
        metadata.distribution("kedgespec").read_text("direct_url.json") or "{}"
    )
    url = urlsplit(origin.get("url", ""))
    require(
        url.scheme == "file" and "archive_info" in origin,
        "Install from a local release archive",
    )
    archive = Path(url2pathname(url.path))
    suffix = "-py3-none-any.whl" if args.distribution == "wheel" else ".tar.gz"
    require(
        archive.name == f"kedgespec-{args.version}{suffix}",
        "Installed artifact file has an unexpected name",
    )
    framework_modules = ("agents", "langgraph")
    for module in framework_modules:
        require(
            (util.find_spec(module) is not None) == args.frameworks,
            f"{module} must be present only for the optional framework check",
        )
    with TemporaryDirectory(prefix="kedgespec-release-smoke-") as temporary:
        work = Path(temporary)
        checks = (
            {"assure": assure(root, work / "frameworks")}
            if args.frameworks
            else {
                "observe": observe(root, work),
                "compile": compile_policy(root, work),
                "custom_provider": provider(root),
                "composition": composed(root),
                **({"starter": starter(root, work), "consumer": consumer(root, work, args.version)}
                   if args.version != "0.9.0a2" else {}),
            }
        )
    report = {
        "status": "PASSED",
        "version": args.version,
        "distribution": args.distribution,
        "artifact_sha256": sha256(archive.read_bytes()),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "frameworks_installed": args.frameworks,
        "installed_dependencies": dict(
            sorted(
                (entry.metadata["Name"], entry.version)
                for entry in metadata.distributions()
            )
        ),
        "checks": checks,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
