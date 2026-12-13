"""Assemble a locally reviewed prerelease manifest and its evidence attachments."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

from verify_public_release import WORKFLOWS, require, sha256


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--control-commit", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    source, control, version = args.commit, args.control_commit, args.version
    require(
        all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (source, control)),
        "Provide exact Git commits",
    )
    root = Path(__file__).resolve().parents[1]
    checkout = subprocess.check_output(
        ["git", "-C", root, "rev-parse", "HEAD"], text=True
    ).strip()
    require(
        checkout == control, "Release control checkout differs from the supplied commit"
    )
    sources = {
        "RELEASE-NOTES.md": root / f"docs/releases/{version}.md",
        "INSTALL.md": root / "docs/guides/adoption/README.md",
    }
    subprocess.run(
        ["git", "-C", root, "diff", "--quiet", control, "--", *sources.values()],
        check=True,
    )

    directory, evidence = args.directory, args.evidence
    ci, audit, research = (
        read(evidence / name)
        for name in ("ci-gates.json", "distribution-audit.json", "research.json")
    )
    require(
        ci["status"] == "PASSED"
        and ci["source_commit"] == source
        and {row["path"] for row in ci["gates"]}
        == {f".github/workflows/{name}" for name in WORKFLOWS}
        and all(row["passed"] and row["head_sha"] == source for row in ci["gates"]),
        "Required GitHub workflows have not all passed on the exact release revision",
    )
    require(
        audit["status"] == "PASSED"
        and audit["source_commit"] == source
        and audit["version"] == version
        and audit["reproduced"]
        and all(
            sha256((directory / name).read_bytes()) == digest
            for name, digest in audit["hashes"].items()
        ),
        "Verified reproducible distributions do not match the release directory",
    )
    require(
        research["revision_71"]["status"] == "BOUND_REFERENCES_VERIFIED"
        and research["revision_8"]["status"] == "EXTENSION_INPUTS_ATTRIBUTED",
        "Research references have not been verified",
    )
    hash_files = audit["hashes"]
    expected_hashes = "".join(
        f"{digest}  {name}\n" for name, digest in sorted(hash_files.items())
    )
    require(
        (directory / "SHA256SUMS").read_text() == expected_hashes,
        "Source checksums differ",
    )

    reports = []
    core_checks = {"observe", "compile", "custom_provider", "composition"}
    if version != "0.9.0a2":
        core_checks.update({"starter", "consumer"})
    for kind in ("wheel", "sdist"):
        artifact = f"kedgespec-{version}" + (
            "-py3-none-any.whl" if kind == "wheel" else ".tar.gz"
        )
        for python in ("3.11", "3.12", "3.13"):
            cases = (
                ("install", False, core_checks),
                ("install-assure", True, {"assure"}),
            )
            for prefix, frameworks, checks in cases:
                name = f"{prefix}-{kind}-{python}.json"
                report = read(evidence / name)
                require(
                    report["status"] == "PASSED"
                    and report["version"] == version
                    and report["distribution"] == kind
                    and report["python"].startswith(f"{python}.")
                    and report["frameworks_installed"] is frameworks
                    and report["artifact_sha256"] == hash_files[artifact]
                    and set(report["checks"]) == checks,
                    f"Clean installation verification is incomplete: {name}",
                )
                reports.append(name)
    records = (
        "ci-gates.json",
        "distribution-audit.json",
        "research.json",
        "frozen-publication.log",
        "twine-check.log",
        *reports,
    )
    if version == "0.9.0a5":
        require(
            (evidence / "native-tests.log").read_text().strip().endswith("\nOK"),
            "native tests failed or skipped",
        )
        records += ("native-tests.log", "compatibility.md")
    for name in records:
        shutil.copyfile(evidence / name, directory / name)

    for name, path in sources.items():
        shutil.copyfile(path, directory / name)

    names = {*hash_files, "SHA256SUMS", *sources, *records}
    index = {
        "format": "kedgespec-public-release/1",
        "status": "READY_FOR_PUBLIC_PRERELEASE",
        "version": version,
        "source_commit": source,
        "release_control_commit": control,
        "intended_tag": f"v{version}",
        "qualification": {
            "ci": "ci-gates.json",
            "distributions": "distribution-audit.json",
            "distribution_metadata": "twine-check.log",
            "research": "research.json",
            "frozen_publication": "frozen-publication.log",
            "installations": reports,
        },
        "assets": {
            name: {
                "sha256": sha256((directory / name).read_bytes()),
                "size_bytes": (directory / name).stat().st_size,
            }
            for name in sorted(names)
        },
    }
    manifest = directory / "public-release-manifest.json"
    manifest.write_text(json.dumps(index, indent=2) + "\n")
    checksums = {name: value["sha256"] for name, value in index["assets"].items()}
    checksums[manifest.name] = sha256(manifest.read_bytes())
    (directory / "PUBLIC-SHA256SUMS").write_text(
        "".join(f"{digest}  {name}\n" for name, digest in sorted(checksums.items()))
    )


if __name__ == "__main__":
    main()
