"""Build the two content-addressed ACaC Revision 7 publication archives."""

from __future__ import annotations

import argparse
import gzip
import hashlib
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
COMMON_FILES = (
    "CITATION.cff", "LICENSE", "SPEC.md", "docs/milestones/09d-publication-freeze.md",
    "docs/publication/linux-research-run.json", "docs/publication/release-notes.md",
    "docs/publication/reproduction-manifest.json", "research/claims.json", "research/claims.md",
    "eval/reproduction-criteria.json",
)


def git(*args, input=None):
    return subprocess.check_output(["git", "-C", ROOT, *args], input=input)


def files_from_tree(names):
    files = {}
    for name in names:
        path = ROOT / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Missing or unsupported archive input: {name}")
        files[name] = path.read_bytes()
    return files


def sha_lines(files):
    return "".join(f"{hashlib.sha256(payload).hexdigest()}  {name}\n" for name, payload in sorted(files.items()))


def write_archive(directory, name, files):
    files["SHA256SUMS"] = sha_lines(files).encode()
    unsigned = BytesIO()
    with gzip.GzipFile(fileobj=unsigned, filename="", mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as archive:
            for path, payload in sorted(files.items()):
                entry = tarfile.TarInfo(path)
                entry.size = len(payload)
                entry.mode = 0o644
                archive.addfile(entry, BytesIO(payload))
    data = unsigned.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    filename = f"{name}-{digest}.tar.gz"
    (directory / filename).write_bytes(data)
    return filename, digest


def frozen_research():
    criteria = json.loads((ROOT / "eval/reproduction-criteria.json").read_text())
    baseline = criteria["reviewed_artifact_commit"]
    source = git("archive", baseline, "eval")
    with tarfile.open(fileobj=BytesIO(source), mode="r:") as archive:
        files = {member.name: archive.extractfile(member).read() for member in archive if member.isfile()}
    # V2 bundle with one published ref and no prerequisites.
    # https://git-scm.com/docs/gitformat-bundle
    objects = sorted(set(git("rev-list", "--objects", "--no-object-names", baseline).splitlines()))
    pack = git("-c", "pack.compression=0", "pack-objects", "--stdout", "--window=0",
               "--threads=1", "--no-reuse-object", input=b"\n".join(objects) + b"\n")
    header = f"# v2 git bundle\n{baseline} refs/heads/revision7-baseline\n\n"
    files["reviewed-baseline.bundle"] = header.encode("ascii") + pack
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory for archives and SHA256SUMS")
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    common = files_from_tree(COMMON_FILES)
    research = {
        **frozen_research(), **common,
        **files_from_tree(("eval/README.md", "eval/ARTIFACT.md", "tools/verify_publication.py",
                           ".github/workflows/research-artifacts.yml")),
    }
    # Take the tracked spec and schema files plus the complete candidate conformance package.
    spec_files = git("ls-files", "-z", "--", "spec", "schemas", "conformance").decode().strip("\0").split("\0")
    spec = {**common, **files_from_tree(set(spec_files) | {"conformance/requirements.json"})}
    archives = [
        write_archive(args.output, "acac-revision7-research", research),
        write_archive(args.output, "acac-reference-specification", spec),
    ]
    (args.output / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in archives))
    for name, _ in archives:
        print(args.output / name)


if __name__ == "__main__":
    main()
