"""Build an M23 participant packet from a verified KedgeSpec distribution."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import subprocess
import sys
import tarfile
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml
from verify_public_release import require, sha256

TEMPLATES = Path(__file__).with_name("m23")
WORKSPACE = ("workspace.yaml", "governance.yaml", "providers.yaml", "execution.yaml")


def exercises(kit):
    with tarfile.open(fileobj=io.BytesIO(kit), mode="r:gz") as archive:
        base = {}
        for name in WORKSPACE:
            entry = archive.getmember("examples/developer-adoption/" + name)
            require(entry.isfile(), f"Missing workspace file {name}")
            base[name] = archive.extractfile(entry).read()
    cases = {}
    for label in ("base", "A", "B", "C"):
        document = yaml.safe_load(base["governance.yaml"])
        if label != "base":
            document["revision"] = "restart-" + label
        if label == "A":
            rule = document["tenets"][0]
            rule["prefer"], rule["over"] = rule["over"], rule["prefer"]
            rule["advice"] = "Prefer remote remediation when feasible."
        elif label == "B":
            document["mandates"][0]["require"].append(
                {
                    "id": "operator-check",
                    "kind": "approval",
                    "approval_type": "restart-review",
                    "authority": "fleet-operator",
                }
            )
        elif label == "C":
            document["hard_policies"] = []
        files = {
            **base,
            "governance.yaml": yaml.safe_dump(document, sort_keys=False).encode(),
        }
        cases.update({f"review/{label}/{name}": data for name, data in files.items()})
    return cases


def check(cases):
    """Keep expected answers on the maintainer side of the exercise."""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, data in cases.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for label in "ABC":
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "kedgespec",
                    "review",
                    "--base",
                    "review/base",
                    "--workspace",
                    f"review/{label}",
                    "--out",
                    f"{label}.json",
                ],
                cwd=root,
                check=False,
                stdout=subprocess.PIPE,
            )
            require(
                result.returncode == (3 if label == "B" else 0),
                f"Review {label} failed",
            )
            report = json.loads((root / f"{label}.json").read_bytes())
            review = report["review"]
            authority = review["authority"]
            if label == "A":
                require(
                    review["preference_only"]
                    and authority["expansion"] == "RULED_OUT_BY_STRUCTURAL_IDENTITY"
                    and authority["contraction"] == "RULED_OUT_BY_STRUCTURAL_IDENTITY",
                    "Expected isolated preference edit",
                )
            elif label == "B":
                require(
                    any(
                        gap["code"] == "EXECUTION_REQUIREMENT_UNSUPPORTED"
                        and gap["rule"] == "restart-unhealthy"
                        and "operator-check" in gap["detail"]
                        for gap in review["coverage_gaps"]
                    ),
                    "Expected an unmatched approval",
                )
            else:
                require(
                    authority["expansion"] == "WITNESSED"
                    and authority["contraction"] == "UNKNOWN"
                    and any(
                        w["case"]["action"]["resource"] == "instance-console"
                        for w in report["authority"]["witnesses"]
                    ),
                    "Expected a witnessed expansion with unresolved reverse direction",
                )


def prepare(directory, source, output):
    manifest = json.loads((directory / "release-manifest.json").read_bytes())
    require(
        manifest["source_commit"] == source
        and manifest["working_tree_changes"] is False
        and manifest["package"] == "kedgespec",
        "Expected the reviewed clean release",
    )
    version = manifest["version"]
    wheel = f"kedgespec-{version}-py3-none-any.whl"
    kit = f"kedgespec-provider-kit-{version}.tar.gz"
    # Select just the two participant artifacts. Never archive the enclosing directory.
    files = {}
    for name in (wheel, kit):
        path = directory / name
        require(path.name == name and not path.is_symlink(), "Expected a release file")
        data = path.read_bytes()
        require(
            manifest["artifacts"][name]
            == {"sha256": sha256(data), "size_bytes": len(data)},
            f"Release artifact differs: {name}",
        )
        files[name] = data
    keys = {
        "SOURCE": source,
        "VERSION": version,
        "WHEEL": wheel,
        "KIT": kit,
        "WHEEL_SHA": sha256(files[wheel]),
        "KIT_SHA": sha256(files[kit]),
    }
    installed = distribution("kedgespec")
    origin = json.loads(installed.read_text("direct_url.json") or "{}")
    require(
        installed.version == version
        and origin.get("archive_info", {}).get("hashes", {}).get("sha256")
        == keys["WHEEL_SHA"],
        "Install the selected wheel in the verification environment first",
    )
    for name in ("README.md", "session.md"):
        content = (TEMPLATES / (name + ".in")).read_text()
        for key, value in keys.items():
            content = content.replace(f"@{key}@", value)
        files[name] = content.encode()
    cases = exercises(files[kit])
    check(cases)
    files.update(cases)
    files["SHA256SUMS"] = "".join(
        f"{sha256(data)}  {name}\n" for name, data in sorted(files.items())
    ).encode()
    with (
        output.open("xb") as stream,
        gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w") as archive,
    ):
        for name, data in sorted(files.items()):
            member = tarfile.TarInfo("participant/" + name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    print(sha256(output.read_bytes()), output.name, sep="  ")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--distribution", required=True, type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    prepare(args.distribution, args.source, args.output)
