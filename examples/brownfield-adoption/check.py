"""Run a disposable, timed brownfield scenario through the public CLI."""

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from kedgespec.serialization import bytes_digest, read_document

HERE = Path(__file__).resolve().parent
INCUMBENT = HERE.parent / "governance-lifecycle"


def run(output, opa):
    output.mkdir(parents=True)
    elapsed = {}
    workspace = output / "work"
    incumbent_policy = INCUMBENT / "existing.cedar"
    incumbent_tools = HERE / "existing-tools.yaml"
    providers = workspace / "providers.yaml"
    source = workspace / "governance.yaml"
    plan_file = output / "plan.json"
    initial_hashes = {
        path: bytes_digest(path.read_bytes())
        for path in (incumbent_policy, incumbent_tools)
    }

    def command(label, *args, code=0, filename=None):
        start = perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "kedgespec", *map(str, args)],
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed[label] = round(perf_counter() - start, 6)
        if proc.returncode != code:
            raise RuntimeError(
                f"{label}: exit {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
            )
        if filename:
            (output / filename).write_text(proc.stdout, encoding="utf-8")
        return proc.stdout

    def import_pair(prefix, policy, tool_file, policy_type="cedar"):
        policy_path, tool_path = (
            output / f"{prefix}-{kind}.json" for kind in ("policy", "tools")
        )
        command(
            prefix + "_policy",
            "import",
            policy_type,
            policy,
            "--bindings",
            INCUMBENT / "bindings.yaml",
            filename=policy_path.name,
        )
        command(
            prefix + "_tools", "import", "harness", tool_file, filename=tool_path.name
        )
        return policy_path, tool_path

    command("init", "init", "--workspace", workspace, "--unit", "brownfield")
    policy_report, tool_report = import_pair(
        "incumbent", incumbent_policy, incumbent_tools
    )
    assessed = json.loads(
        command(
            "assessment",
            "analyze",
            policy_report,
            tool_report,
            "--inventory",
            HERE / "inventory.json",
            "--intended",
            HERE / "intended.yaml",
            "--providers",
            providers,
            filename="assessment.json",
        )
    )
    assert assessed["status"] == "COMPARED_FINITE_DOMAIN"
    assert assessed["reported_tool_approvals"][0]["mode"] == "always"

    if opa:
        rego_report, _ = import_pair(
            "rego", HERE / "policy.rego", incumbent_tools, "rego"
        )
        result = json.loads(
            command(
                "rego_assessment",
                "analyze",
                rego_report,
                tool_report,
                "--opa-binary",
                opa,
                filename="rego-assessment.json",
            )
        )
        assert (
            result["cases"] == assessed["cases"]
            and result["status"] == assessed["status"]
        )

    # Reconcile one withdrawal in separately maintained copies.
    update_cedar = output / "reviewed-existing.cedar"
    update_cedar.write_text(
        "\n\n".join(
            block
            for block in incumbent_policy.read_text().split("\n\n")
            if '@id("gateway-restart")' not in block
        ),
        encoding="utf-8",
    )
    update_tools = output / "reviewed-tools.json"
    tools = read_document(incumbent_tools)
    tools["tools"] = [
        tool for tool in tools["tools"] if tool["action"] != "restart_instance"
    ]
    update_tools.write_text(json.dumps(tools), encoding="utf-8")
    reviewed_policy, reviewed_tools = import_pair(
        "reviewed", update_cedar, update_tools
    )
    reviewed = json.loads(
        command("independent_update_review", "analyze", reviewed_policy, reviewed_tools)
    )
    assert not any(
        item.get("action", {}).get("type") == "restart_instance"
        for item in reviewed["findings"]
    )

    # Install the reviewed declaration only in the new workspace after exact-plan approval.
    source.write_bytes((HERE / "intended.yaml").read_bytes())
    command("validate", "validate", source)
    command(
        "compile",
        "compile",
        source,
        "--providers",
        providers,
        "--out",
        output / "compiled",
    )
    plan = json.loads(
        command(
            "plan", "plan", "--workspace", workspace, "--out", plan_file, "--finite"
        )
    )
    refused = json.loads(
        command(
            "apply_without_approval",
            "apply",
            plan_file,
            "--workspace",
            workspace,
            code=4,
        )
    )
    assert refused["status"] == "APPROVAL_REQUIRED", refused
    command(
        "approve",
        "approve",
        plan_file,
        "--workspace",
        workspace,
        "--plan-id",
        plan["id"],
    )
    command("apply", "apply", plan_file, "--workspace", workspace)
    command("drift", "drift", "--workspace", workspace)
    before = json.loads(
        command(
            "authorize_before",
            "authorize",
            HERE / "restart.json",
            "--workspace",
            workspace,
        )
    )
    assert before["judgments"][0]["verdict"] == "CEDAR_AUTHORIZED", before

    change = read_document(source)
    change["revision"] = "withdraw-restart"
    change["mandates"] = [
        rule for rule in change["mandates"] if rule["id"] != "gateway-restart"
    ]
    source.write_text(json.dumps(change), encoding="utf-8")
    plan = json.loads(
        command(
            "plan_withdrawal",
            "plan",
            "--workspace",
            workspace,
            "--out",
            plan_file,
            "--finite",
            filename="withdrawal.json",
        )
    )
    witnesses = plan["changes"]["authority"]["witnesses"]
    assert any(witness["direction"] == "CONTRACTION" for witness in witnesses)
    command(
        "approve_withdrawal",
        "approve",
        plan_file,
        "--workspace",
        workspace,
        "--plan-id",
        plan["id"],
    )
    command("apply_withdrawal", "apply", plan_file, "--workspace", workspace)
    command("drift_after", "drift", "--workspace", workspace)
    after = json.loads(
        command(
            "authorize_after",
            "authorize",
            HERE / "restart.json",
            "--workspace",
            workspace,
            filename="denial.json",
        )
    )
    assert after["judgments"][0]["verdict"] == "CEDAR_DENIED", after
    command(
        "explain_denial",
        "explain",
        output / "denial.json",
        filename="denial-explanation.txt",
    )
    assert initial_hashes == {
        path: bytes_digest(path.read_bytes()) for path in initial_hashes
    }
    return {
        "scope": "single scripted fixture on one workstation; no participant observations",
        "environment": {
            "system": platform.platform(),
            "python": platform.python_version(),
        },
        "incumbent_input_digests": {
            path.name: digest for path, digest in initial_hashes.items()
        },
        "incumbent_policy_rule_representations": len(
            read_document(policy_report)["provenance"]
        ),
        "incumbent_tool_representations": len(read_document(tool_report)["tools"]),
        "assessment_cases": assessed["cases"],
        "assessment_findings": assessed["findings"],
        "independent_update_authored_artifacts": 2,
        "unified_update_authored_declarations": 1,
        "baseline_source_files_modified": 0,
        "unified_witness_count": len(witnesses),
        "verified_verdicts": ["CEDAR_AUTHORIZED", "CEDAR_DENIED"],
        "elapsed_seconds": elapsed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--opa", type=Path, help="also analyze the native OPA 1.23.0 fixture"
    )
    args = parser.parse_args()
    result = run(args.out, args.opa)
    text = json.dumps(result, indent=2) + "\n"
    (args.out / "evaluation.json").write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
