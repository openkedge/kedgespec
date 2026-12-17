"""Exercise a trusted, extracted provider kit with both wheels installed in CI."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from tempfile import TemporaryDirectory

from smoke_public_release import (
    assure,
    cli,
    compile_policy,
    observe,
    require,
    run,
    sha256,
)


def check_guides(root: Path, wheel: Path) -> None:
    """Check the task guides in the extracted archive, away from the checkout."""
    guide = root / "docs/guides/provider-portability.md"
    require(wheel.name in guide.read_text(), "Provider guide names a different wheel")
    for path in (
        guide,
        root / "docs/guides/adoption/observe.md",
        root / "docs/guides/adoption/compile.md",
        root / "docs/guides/adoption/assure.md",
        root / "docs/adoption/design-partners/custom-provider.md",
        root / "examples/independent-provider-trial/README.md",
    ):
        for target in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if target.startswith(("#", "https://", "http://")):
                continue
            file = (path.parent / target.split("#")[0]).resolve()
            require(
                file.is_relative_to(root) and file.is_file(),
                f"Missing kit reference {target}",
            )


def check_lock(root: Path, work: Path, wheel: Path) -> dict:
    mirror = work / "mirror"
    mirror.mkdir()
    shutil.copyfile(wheel, mirror / wheel.name)
    os.environ["KEDGESPEC_MIRROR"] = str(mirror)
    evidence = json.loads(
        cli(
            root,
            "providers",
            "qualify",
            wheel.name,
            "--sha256",
            sha256(wheel.read_bytes()),
            "--module",
            "allocation_trial.conformance",
        )
    )
    registration = json.loads(
        run(
            root,
            "-I",
            "-m",
            "allocation_trial",
            "--composition",
            "--expected-version",
            metadata.version("kedgespec"),
            "plan",
        )
    )
    require(
        evidence["status"] == "PASSED_INSTALLED_SCENARIOS"
        and "lost_reply" in evidence["report"]["passed"]
        and evidence["report"]["pin"] == registration["pin"],
        "Installed provider did not qualify its reviewed registration",
    )
    workspace = work / "workspace"
    shutil.copytree(root / "examples/developer-adoption", workspace)
    lock = (
        "lock",
        "governance.yaml",
        "--providers",
        "providers.yaml",
        "--execution",
        "execution.yaml",
    )
    pinned = json.loads(cli(workspace, *lock, "--package-pin", evidence["id"]))
    require(
        pinned["packages"][0]["evidence"] == evidence["id"]
        and json.loads(cli(workspace, *lock)) == pinned,
        "Package evidence was lost on refresh",
    )
    plan = ("plan", "--workspace", ".", "--review")
    cli(workspace, *plan, "--out", "saved.json")
    saved = json.loads((workspace / "saved.json").read_bytes())
    require(saved["changes"]["dependency_lock"] == pinned["id"], "Plan lost the lock")
    cli(
        workspace, "approve", "saved.json", "--workspace", ".", "--plan-id", saved["id"]
    )

    # Only corrupt our disposable copy. A prior approval must not bypass revalidation.
    report = mirror / (evidence["id"].removeprefix("sha256:") + ".json")
    original = report.read_bytes()
    report.write_text("{}")
    apply = ("apply", "saved.json", "--workspace", ".")
    result = subprocess.run(
        [sys.executable, "-m", "kedgespec", *apply],
        cwd=workspace,
        check=False,
        capture_output=True,
        text=True,
    )
    refusal = json.loads(result.stdout)
    require(
        result.returncode == 4
        and refusal["status"] == "STALE_PLAN"
        and refusal["generation"] == 0
        and "provider evidence" in result.stdout,
        "Changed provider evidence did not stop the approved deployment",
    )
    report.write_bytes(original)
    deployed = json.loads(cli(workspace, *apply))
    clean = json.loads(cli(workspace, *plan))
    require(
        deployed["status"] == "DEPLOYED"
        and deployed["generation"] == 1
        and clean["disposition"] == "NO_CHANGES",
        "Restored package did not converge",
    )
    return {
        "wheel_sha256": evidence["package"]["sha256"],
        "evidence": evidence["id"],
        "scenarios": evidence["report"]["passed"],
        "altered_evidence": refusal["status"],
        "restored": deployed["status"],
        "next_plan": clean["disposition"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("wheel", type=Path)
    args = parser.parse_args()
    root = args.kit.resolve()
    require(not (root / ".git").exists(), "Use a freshly extracted kit")
    check_guides(root, args.wheel)
    os.environ.pop("PYTHONPATH", None)
    with TemporaryDirectory(prefix="kedgespec-provider-kit-") as temporary:
        work = Path(temporary)
        checks = {
            "scope": "maintainer fixture",
            "observe": observe(root, work),
            "compile": compile_policy(root, work),
            "assure": assure(root, work / "frameworks"),
            "package": check_lock(root, work, args.wheel.resolve()),
        }
        print(json.dumps(checks, indent=2))


if __name__ == "__main__":
    main()
