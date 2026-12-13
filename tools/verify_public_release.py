"""Verify exact-source GitHub gates and developer release archive provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import tarfile
import tomllib
import zipfile
from datetime import UTC, datetime
from email import message_from_bytes
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

WORKFLOWS = (
    "ci.yml",
    "specification-conformance.yml",
    "interchange.yml",
    "governed-frameworks.yml",
    "extensible-execution.yml",
    "operational-governance.yml",
    "formal-verification.yml",
    "kedgeflow-qualification.yml",
)
BUILD_TOOLS = {
    "build": "1.6.1",
    "packaging": "26.4",
    "pip": "26.3",
    "pyproject_hooks": "1.3.3",
    "setuptools": "84.1.0",
    "wheel": "0.48.0",
}
REPOSITORY = "openkedge/kedgespec"


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def github(path: str) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "KedgeSpec-release-verifier",
    }
    if token := os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = Request(
        f"https://api.github.com/repos/{REPOSITORY}/{path}", headers=headers
    )
    with urlopen(request, timeout=45) as response:
        return json.load(response)


def verify_ci(commit: str) -> dict:
    query = urlencode({"head_sha": commit, "per_page": 100})
    gates = []
    for workflow in WORKFLOWS:
        path = f".github/workflows/{workflow}"
        runs = github(f"actions/workflows/{workflow}/runs?{query}")["workflow_runs"]
        exact_runs = [
            run
            for run in runs
            if run["head_sha"] == commit
            and run["event"] in {"push", "workflow_dispatch"}
            and run["path"] == path
        ]
        if not exact_runs:
            gates.append(
                {"path": path, "head_sha": commit, "status": "missing", "passed": False}
            )
            continue
        run = max(exact_runs, key=lambda row: (row["run_number"], row["id"]))
        payload = github(f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
        jobs = [
            {
                key: job[key]
                for key in ("id", "name", "status", "conclusion", "html_url")
            }
            for job in payload["jobs"]
        ]
        gates.append(
            {
                "path": path,
                "name": run["name"],
                "id": run["id"],
                "attempt": run["run_attempt"],
                "head_sha": run["head_sha"],
                "event": run["event"],
                "status": run["status"],
                "conclusion": run["conclusion"],
                "html_url": run["html_url"],
                "jobs": jobs,
                "passed": run["status"] == "completed"
                and run["conclusion"] == "success"
                and len(jobs) == payload["total_count"] > 0
                and all(
                    job["status"] == "completed" and job["conclusion"] == "success"
                    for job in jobs
                ),
            }
        )
    return {
        "repository": REPOSITORY,
        "source_commit": commit,
        "checked_at": datetime.now(UTC).isoformat(),
        "status": "PASSED" if all(gate["passed"] for gate in gates) else "BLOCKED_CI",
        "gates": gates,
    }


def tar_contents(archive: Path) -> dict[str, bytes]:
    with tarfile.open(archive, "r:gz") as content:
        return {
            member.name: content.extractfile(member).read()
            for member in content
            if member.isfile()
        }


def dependency_record(requirement: str) -> tuple[str, str, tuple[str, ...]]:
    value, _, marker = requirement.partition(";")
    match = re.fullmatch(r"([\w.-]+)\s*(.*)", value.strip())
    require(match is not None, f"Malformed dependency: {requirement}")
    return (
        marker.strip(),
        match[1].lower(),
        tuple(sorted(part.replace(" ", "") for part in match[2].split(","))),
    )


def verify_distributions(
    directory: Path, source: Path, commit: str, version: str, rebuild: Path
) -> dict:
    manifest_bytes = (directory / "release-manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    require(
        manifest["source_commit"] == commit and not manifest["working_tree_changes"],
        "Manifest must name the exact clean release revision",
    )
    require(
        manifest["package"] == "kedgespec" and manifest["version"] == version,
        "Manifest package or version differs",
    )
    checkout = subprocess.check_output(
        ["git", "-C", source, "rev-parse", "HEAD"], text=True
    ).strip()
    require(checkout == commit, "The source checkout differs from the requested commit")
    project = tomllib.loads((source / "pyproject.toml").read_text())["project"]
    require(project["version"] == version, "Source version differs")

    wheel_name = f"kedgespec-{version}-py3-none-any.whl"
    sdist_name = f"kedgespec-{version}.tar.gz"
    extras = {
        "acac-portable-0.1-and-0.2.tar.gz": (
            "conformance/vectors.json",
            "conformance/current/vectors.json",
            "examples/independent-core/current.mjs",
        ),
        "acac-registered-0.1.tar.gz": (
            "conformance/registered/vectors.json",
            "examples/independent-core/registered.mjs",
        ),
        "acac-reference-0.8-draft.tar.gz": ("SPEC.md", "spec/normative-semantics.md"),
        f"kedgespec-examples-{version}.tar.gz": (
            "examples/brownfield-adoption/inventory.json",
            "examples/developer-adoption/governance.yaml",
            "examples/interoperable-agent-governance/demo.py",
            "examples/compositional-governance/demo.py",
            "docs/guides/adoption/README.md",
        ),
        f"kedgespec-provider-kit-{version}.tar.gz": (
            "examples/provider-scaffold/README.md",
            "examples/extensible-governed-execution/README.md",
            "examples/extensible-governed-execution/provider.py",
            "docs/interoperability/registered-execution.md",
            "docs/adoption/design-partners/custom-provider.md",
            "docs/guides/upgrade-0.9.md",
        ),
        f"kedgespec-reference-deployment-{version}.tar.gz": (
            "examples/operational-governance/demo.py",
            "docs/interoperability/compositional-execution.md",
        ),
    }
    artifacts = manifest["artifacts"]
    require(
        set(artifacts) == {wheel_name, sdist_name, "dependencies.json", *extras},
        "Release artifact set differs",
    )
    hashes = {}
    for name, identity in artifacts.items():
        data = (directory / name).read_bytes()
        hashes[name] = sha256(data)
        require(
            identity == {"sha256": hashes[name], "size_bytes": len(data)},
            f"Manifest does not match {name}",
        )
    if version not in ("0.9.0a2", "0.9.0a3"):
        runpy.run_path(str(source / "src/kedgespec/release.py"))["catalog"](
            manifest, directory / wheel_name
        )
    hashes["release-manifest.json"] = sha256(manifest_bytes)
    expected = "".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items()))
    require(
        (directory / "SHA256SUMS").read_text() == expected,
        "SHA256SUMS differs from the artifact set",
    )
    require(
        {path.name for path in rebuild.iterdir()} == {*hashes, "SHA256SUMS"}
        and (rebuild / "SHA256SUMS").read_text() == expected
        and all(
            sha256((rebuild / name).read_bytes()) == digest
            for name, digest in hashes.items()
        ),
        "The second clean build differs",
    )

    inventory = json.loads((directory / "dependencies.json").read_bytes())
    require(
        not inventory["build_isolation"], "Expected the attested builder environment"
    )
    require(
        all(
            inventory["builder_environment"].get(tool) == version
            for tool, version in BUILD_TOOLS.items()
        ),
        "Builder pins differ from the verified toolchain",
    )
    require(
        inventory["declared_runtime_requirements"] == project["dependencies"]
        and inventory["declared_extras"] == project["optional-dependencies"],
        "Declared dependency inventory differs from source",
    )

    sdist = tar_contents(directory / sdist_name)
    prefix = f"kedgespec-{version}/"
    for name in (
        "README.md",
        "SPEC.md",
        "docs/guides/upgrade-0.9.md",
        "docs/guides/adoption/README.md",
        "docs/milestones/17-compositional-execution.md",
    ):
        require(
            sdist.get(prefix + name) == (source / name).read_bytes(),
            f"Missing or mismatched source file {name}",
        )
    for archive, files in extras.items():
        bundled = tar_contents(directory / archive)
        for name in files:
            require(
                bundled.get(name) == (source / name).read_bytes(),
                f"{archive} has mismatched {name}",
            )

    schemas = sorted((source / "schemas").glob("*.schema.json"))
    require(bool(schemas), "No bundled schemas found")
    with zipfile.ZipFile(directory / wheel_name) as wheel:
        require(wheel.testzip() is None, "Wheel ZIP checksum failed")
        wheel_meta = message_from_bytes(
            wheel.read(f"kedgespec-{version}.dist-info/METADATA")
        )
        source_meta = message_from_bytes(sdist[prefix + "PKG-INFO"])
        for metadata in (wheel_meta, source_meta):
            require(
                metadata["Name"] == "kedgespec"
                and metadata["Version"] == version
                and metadata["Requires-Python"] == project["requires-python"],
                "Package metadata differs",
            )
            require(
                set(metadata.get_all("Provides-Extra", []))
                == set(project["optional-dependencies"]),
                "Optional dependency metadata differs",
            )
            expected_requirements = {
                *(dependency_record(item) for item in project["dependencies"]),
                *(
                    dependency_record(f'{item}; extra == "{extra}"')
                    for extra, entries in project["optional-dependencies"].items()
                    for item in entries
                ),
            }
            actual = {
                dependency_record(item)
                for item in metadata.get_all("Requires-Dist", [])
            }
            require(
                actual == expected_requirements,
                "Core or optional dependency metadata differs",
            )
        reference = tar_contents(directory / "acac-reference-0.8-draft.tar.gz")
        for schema in schemas:
            name = schema.relative_to(source).as_posix()
            content = schema.read_bytes()
            require(
                content
                == wheel.read(f"kedgespec/{name}")
                == sdist.get(prefix + name)
                == reference.get(name),
                f"Bundled schema differs from source: {name}",
            )
        require(
            "kedgespec/execution/extension.py" in wheel.namelist(),
            "Wheel is missing the provider SDK",
        )

    return {
        "status": "PASSED",
        "reproduced": True,
        "source_commit": commit,
        "version": version,
        "hashes": hashes,
        "schemas": [path.name for path in schemas],
        "requires_python": project["requires-python"],
        "builder_environment": inventory["builder_environment"],
        "declared_runtime_requirements": project["dependencies"],
        "declared_extras": project["optional-dependencies"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("ci", "distribution"))
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--version")
    parser.add_argument("--rebuild", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        parser.error("provide a full lowercase Git commit SHA")
    if args.check == "distribution" and not all(
        (args.directory, args.source, args.version, args.rebuild)
    ):
        parser.error(
            "distribution requires --directory, --source, --version and --rebuild"
        )
    report = (
        verify_ci(args.commit)
        if args.check == "ci"
        else verify_distributions(
            args.directory, args.source, args.commit, args.version, args.rebuild
        )
    )
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    if report["status"] != "PASSED":
        parser.exit(1, f"{report['status']}: inspect {args.output}\n")


if __name__ == "__main__":
    main()
