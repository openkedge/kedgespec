"""Restore a reviewed M22 replay kit offline into two new, detached checkouts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

BASE = "abfe6a403f6bad56c49637b71c64d4ef64d6b69c"
IMPLEMENTATION = "80be19d12e60b9727db367807d460f9d7495894d"
TREE = "53082433e0b71c71a7acb7d18c11596d9b57aa4e"
DELIVERY = "9d43ef3cff1c6ed3b39d1a27e1d142874dd9f307"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def git(repo, *args):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", repo, *args], text=True
    ).strip()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_distribution(directory, source):
    manifest = directory / "release-manifest.json"
    data = json.loads(manifest.read_bytes())
    require(
        data["package"] == "kedgespec"
        and data["source_commit"] == source
        and data["working_tree_changes"] is False,
        "Expected an exact, clean KedgeSpec release",
    )
    wheel = f"kedgespec-{data['version']}-py3-none-any.whl"
    files = data["artifacts"]
    require(wheel in files, "Missing KedgeSpec wheel")
    hashes = {manifest.name: checksum(manifest)}
    for name, record in files.items():
        path = directory / name
        require(
            path.name == name and path.is_file() and not path.is_symlink(),
            "Invalid artifact",
        )
        hashes[name] = checksum(path)
        require(
            record == {"sha256": hashes[name], "size_bytes": path.stat().st_size},
            f"Changed artifact {name}",
        )
    expected = "".join(f"{sha}  {name}\n" for name, sha in sorted(hashes.items()))
    require(
        (directory / "SHA256SUMS").read_text() == expected, "Release checksums differ"
    )
    require(
        {p.name for p in directory.iterdir()} == {*hashes, "SHA256SUMS"},
        "Unexpected release files",
    )
    return {"name": wheel, "sha256": hashes[wheel]}


def checkout(bundle, repo, revision):
    require(bundle.is_file() and not bundle.is_symlink(), "Missing regular Git bundle")
    repo.mkdir()
    git(repo, "init", "--quiet")
    require(
        git(repo, "bundle", "list-heads", bundle) == f"{revision} HEAD",
        f"Unexpected Git references in {bundle.name}",
    )
    git(repo, "bundle", "verify", bundle)
    git(
        repo,
        "-c",
        "fetch.fsckObjects=true",
        "fetch",
        "--quiet",
        "--no-tags",
        bundle,
        "HEAD",
    )
    require(git(repo, "rev-parse", "FETCH_HEAD") == revision, "Bundle revision changed")
    git(repo, "checkout", "--quiet", "--detach", revision)
    git(repo, "fsck", "--full", "--no-dangling", revision)
    require(git(repo, "status", "--porcelain") == "", "Dirty restored checkout")


def restore(kit: Path, destination: Path, source: str):
    require(re.fullmatch("[0-9a-f]{40}", source), "Expected the reviewed KedgeSpec SHA")
    kit = kit.resolve()
    wheel = check_distribution(kit / "distribution", source)
    report = json.loads((kit / "verification.json").read_bytes())
    require(
        report["kedgespec"] == source
        and report["kedgeflow"]["delivery"] == DELIVERY
        and report["kedgeflow"]["implementation"] == IMPLEMENTATION
        and report["distribution"]["wheel"] == wheel["name"]
        and report["distribution"]["sha256"] == wheel["sha256"],
        "Handoff differs from the verified replay",
    )
    for name in ("kedgespec.bundle", "kedgeflow.bundle"):
        require(
            checksum(kit / name) == report["source_bundles"][name], f"Changed {name}"
        )
    destination.mkdir(mode=0o700)
    # Neither checkout becomes available to the replay until both verify.
    with TemporaryDirectory(dir=destination) as staging:
        root = Path(staging) / "source"
        root.mkdir()
        upstream = root / "kedgeflow"
        checkout(kit / "kedgeflow.bundle", upstream, DELIVERY)
        git(upstream, "merge-base", "--is-ancestor", BASE, IMPLEMENTATION)
        git(upstream, "merge-base", "--is-ancestor", IMPLEMENTATION, DELIVERY)
        require(
            git(upstream, "rev-parse", f"{IMPLEMENTATION}^{{tree}}") == TREE,
            "Unexpected KedgeFlow implementation tree",
        )
        checkout(kit / "kedgespec.bundle", root / "kedgespec", source)
        root.rename(destination / "source")
    return {
        "status": "VERIFIED_LOCAL_SOURCES",
        "kedgeflow": DELIVERY,
        "implementation": IMPLEMENTATION,
        "kedgespec": source,
        "wheel": wheel,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="new directory")
    parser.add_argument("--source", required=True, help="reviewed KedgeSpec commit")
    args = parser.parse_args()
    try:
        result = restore(args.kit, args.out, args.source)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as exc:
        parser.exit(1, f"Restore failed: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
