"""Assemble local preview distributions, evidence bundles and checksums."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tarfile
import tomllib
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
    with destination.open("xb") as stream, gzip.GzipFile(filename="", fileobj=stream, mtime=epoch) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as output:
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
    with tarfile.open(path, "r:gz") as original, temporary.open("xb") as stream:
        with gzip.GzipFile(filename="", fileobj=stream, mtime=epoch) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as output:
                for member in sorted(original.getmembers(), key=lambda entry: entry.name):
                    if not (member.isfile() or member.isdir()):
                        raise ValueError(f"Unexpected sdist member type: {member.name}")
                    source = original.extractfile(member) if member.isfile() else None
                    info = tarfile.TarInfo(member.name)
                    info.type = member.type
                    info.size = member.size
                    info.mode = member.mode & 0o777
                    info.mtime = epoch
                    output.addfile(info, source)
                    if source is not None:
                        source.close()
    temporary.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory")
    parser.add_argument("--no-isolation", action="store_true", help="Use the caller's installed build backend")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    commit = git("rev-parse", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=normal"))
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", git("show", "-s", "--format=%ct", commit)))
    env = {**os.environ, "SOURCE_DATE_EPOCH": str(epoch)}
    build = [sys.executable, "-m", "build", "--outdir", str(output)]
    if args.no_isolation:
        build.append("--no-isolation")
    subprocess.run(build, cwd=ROOT, env=env, check=True)
    normalize_sdist(output / f"kedgespec-{version}.tar.gz", epoch)

    spec = ["LICENSE", "SPEC.md", "conformance", "research/claims.json", "research/claims.md"]
    research = spec + [
        "eval", "spec", "research/occupancy_model.py",
        "docs/milestones/09a-research-qualification.md", "docs/qualification/matched-coordination.json",
        "docs/qualification/supplemental-e4.json", "docs/qualification/supplemental-restarts.json",
    ]
    archive(output / f"acac-reference-0.1.tar.gz", inputs(spec), epoch)
    archive(output / f"kedgespec-research-{version}.tar.gz", inputs(research), epoch)
    archive(output / f"kedgespec-examples-{version}.tar.gz", inputs(["LICENSE", "examples", "docs/guides"]), epoch)

    inventory_paths = sorted(inputs(["docs/qualification/dependencies"]))
    inventory = {p.relative_to(ROOT).as_posix(): json.loads(p.read_text()) for p in inventory_paths}
    (output / "dependencies.json").write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n")
    artifacts = {p.name: {"sha256": sha256(p), "size_bytes": p.stat().st_size}
                 for p in sorted(output.iterdir()) if p.is_file()}
    manifest = {
        "package": "kedgespec", "version": version, "source_commit": commit,
        "working_tree_changes": dirty, "reference_specification": "0.1",
        "research_protocol": "acac-evaluation/revision5-m9a.1",
        "build_timestamp_epoch": epoch, "artifacts": artifacts,
    }
    manifest_path = output / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    files = {**{k: v["sha256"] for k, v in artifacts.items()}, manifest_path.name: sha256(manifest_path)}
    (output / "SHA256SUMS").write_text("".join(f"{h}  {name}\n" for name, h in sorted(files.items())))


if __name__ == "__main__":
    main()
