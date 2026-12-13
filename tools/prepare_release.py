"""Build a local developer release candidate from a clean committed checkout."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import platform
import runpy
import sqlite3
import subprocess
import sys
import tarfile
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(paths):
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *paths], cwd=ROOT)
    return [ROOT / os.fsdecode(path) for path in tracked.split(b"\0") if path]


def archive(destination: Path, sources, epoch: int) -> None:
    with (
        destination.open("xb") as stream,
        gzip.GzipFile(
            filename="", mode="wb", fileobj=stream, mtime=epoch
        ) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as output,
    ):
        for path in sorted(set(sources)):
            if path.is_symlink():
                raise ValueError(f"Release inputs must be regular files: {path}")
            member = output.gettarinfo(str(path), path.relative_to(ROOT).as_posix())
            member.mtime = epoch
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.mode = 0o644
            with path.open("rb") as content:
                output.addfile(member, content)


def normalize_sdist(path: Path, epoch: int) -> None:
    """Normalize archive metadata while preserving the backend's file contents."""
    temporary = path.with_suffix(".tmp")
    with (
        tarfile.open(path, "r:gz") as original,
        temporary.open("xb") as stream,
        gzip.GzipFile(
            filename="", mode="wb", fileobj=stream, mtime=epoch
        ) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as output,
    ):
        for member in sorted(original.getmembers(), key=lambda entry: entry.name):
            if not (member.isfile() or member.isdir()):
                raise ValueError(f"Unexpected sdist member type: {member.name}")
            info = tarfile.TarInfo(member.name)
            info.type = member.type
            info.size = member.size
            info.mode = member.mode & 0o777
            info.mtime = epoch
            if member.isfile():
                source = original.extractfile(member)
                if source is None:
                    raise ValueError(f"Cannot read sdist member: {member.name}")
                with source:
                    output.addfile(info, source)
            else:
                output.addfile(info)
    temporary.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, required=True, help="New output directory"
    )
    parser.add_argument(
        "--no-isolation",
        action="store_true",
        help="Use the caller's installed build backend",
    )
    args = parser.parse_args()
    commit = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--untracked-files=normal"):
        parser.error("the developer release must come from a clean checkout")
    output = args.output.resolve()
    output.mkdir(parents=True)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    version = project["project"]["version"]
    epoch = int(
        os.environ.get("SOURCE_DATE_EPOCH", git("show", "-s", "--format=%ct", commit))
    )
    env = {**os.environ, "SOURCE_DATE_EPOCH": str(epoch)}
    build = [sys.executable, "-m", "build", "--outdir", str(output)]
    if args.no_isolation:
        build.append("--no-isolation")
    subprocess.run(build, cwd=ROOT, env=env, check=True)
    normalize_sdist(output / f"kedgespec-{version}.tar.gz", epoch)

    reference = [
        "LICENSE",
        "SPEC.md",
        "spec",
        "schemas",
        "docs/interoperability/normative-decisions.md",
        "docs/interoperability/registered-execution.md",
    ]
    portable = [
        "conformance",
        "examples/independent-core",
        "schemas/conformance-report-v0.1.schema.json",
    ]
    kit = (
        reference
        + portable
        + [
            "docs/interoperability",
            "examples/provider-scaffold",
            "examples/independent-provider-trial",
            "examples/multi-agent-governance",
            "examples/interoperable-agent-governance",
            "examples/extensible-governed-execution",
            "examples/operational-governance",
            "examples/compositional-governance",
            "docs/releases",
            "docs/adoption",
            "docs/guides",
            "examples/cross-plane-sre/providers.yaml",
            "docs/milestones/14-extensible-governed-execution.md",
            "docs/milestones/15-operational-governance.md",
            "docs/qualification/16-security-review.md",
            "docs/guides/upgrade-0.9.md",
            "tests/integration/test_extensible_execution.py",
            "docs/milestones/12a-portable-conformance.md",
            "docs/milestones/12c-agent-framework-integration.md",
            "docs/qualification/external-execution-plan.md",
            "SECURITY.md",
            "tests/integration/test_governed_frameworks.py",
            "tests/integration/test_preview_providers.py",
            "tests/execution/test_protected_restart.py",
            "tests/execution/test_compositional_execution.py",
            "docs/qualification/m11-agents-observation.json",
        ]
    )
    bundles = {
        "acac-reference-0.8-draft": reference,
        "acac-portable-0.1-and-0.2": [
            "LICENSE",
            "conformance/README.md",
            "conformance/current",
            "conformance/run.py",
            "conformance/kedgespec_adapter.py",
            "conformance/requirements.json",
            "conformance/specification-version.json",
            "conformance/traceability.md",
            "conformance/vectors.json",
            "examples/independent-core",
            "schemas/conformance-report-v0.1.schema.json",
        ],
        "acac-registered-0.1": [
            "LICENSE",
            "conformance/registered",
            "conformance/current/run.py",
            "examples/independent-core/registered.mjs",
            "examples/extensible-governed-execution",
            "examples/operational-governance",
            "examples/multi-agent-governance",
            "examples/cross-plane-sre/providers.yaml",
        ],
        f"kedgespec-reference-deployment-{version}": [
            "LICENSE",
            "SECURITY.md",
            "examples/operational-governance",
            "examples/compositional-governance",
            "docs/interoperability/compositional-execution.md",
            "examples/extensible-governed-execution",
            "examples/multi-agent-governance",
            "examples/cross-plane-sre/providers.yaml",
            "examples/interoperable-agent-governance",
            "docs/guides/upgrade-0.9.md",
            "docs/qualification/15-upstream-contract-gaps.md",
            "docs/qualification/16-security-review.md",
        ],
        f"kedgespec-provider-kit-{version}": kit,
        f"kedgespec-examples-{version}": ["LICENSE", "examples", "docs/guides"],
    }
    for name, paths in bundles.items():
        archive(output / f"{name}.tar.gz", inputs(paths), epoch)
    inventory = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "sqlite": sqlite3.sqlite_version,
        "build_isolation": not args.no_isolation,
        "declared_build_requirements": project["build-system"]["requires"],
        "declared_runtime_requirements": project["project"]["dependencies"],
        "declared_extras": project["project"]["optional-dependencies"],
        "builder_environment": dict(
            sorted(
                {
                    package.metadata["Name"]: package.version
                    for package in metadata.distributions()
                    if package.metadata["Name"]
                }.items()
            )
        ),
        "native_and_framework_profiles": json.loads(
            (ROOT / "docs/interoperability/integrations.json").read_text()
        ),
    }
    (output / "dependencies.json").write_text(
        json.dumps(inventory, indent=2, sort_keys=True) + "\n"
    )
    artifacts = {
        p.name: {"sha256": sha256(p), "size_bytes": p.stat().st_size}
        for p in sorted(output.iterdir())
        if p.is_file()
    }
    manifest = {
        "package": "kedgespec",
        "version": version,
        "source_commit": commit,
        "working_tree_changes": False,
        "reference_specification": "acac-spec/0.8-draft",
        "portable_profiles": [
            "acac-portable/0.1",
            "acac-portable/0.2",
            "acac-registered/0.1",
        ],
        "interchange_protocols": ["acac-interchange/1", "acac-decisions/1"],
        "frozen_publication_commit": "0fed0b8731ba176b49dc7684e24e3f224c323ca7",
        "revision_71_snapshot": "286180400f581a3c76bbc908d6f82a87d1842c16",
        "qualification_scope": "Disposable single-host reference. External deployment acceptance remains separate.",
        "execution_compositions": {
            "local_atomic_approval": "QUALIFIED_ATOMIC_COMPOSITION",
            "registered_local_atomic": "REQUIRES_EXACT_PROVIDER_QUALIFICATION",
            "qualified_split_store_profiles": [],
        },
        "build_timestamp_epoch": epoch,
        "artifacts": artifacts,
    }
    matrix = runpy.run_path(str(ROOT / "src/kedgespec/release.py"))["matrix"]
    manifest["provider_matrix"] = matrix(
        version, commit, artifacts[f"kedgespec-{version}-py3-none-any.whl"]["sha256"]
    )
    manifest_path = output / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    files = {
        **{k: v["sha256"] for k, v in artifacts.items()},
        manifest_path.name: sha256(manifest_path),
    }
    (output / "SHA256SUMS").write_text(
        "".join(f"{h}  {name}\n" for name, h in sorted(files.items()))
    )


if __name__ == "__main__":
    main()
