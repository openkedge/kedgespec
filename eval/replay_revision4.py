"""Replay the unchanged Revision 4 harness in a disposable checkout."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from pin_loader import KEDGESPEC_REPO, PINNED_COMMIT, dependency_versions, ensure_pinned_kedgespec

REVISION4 = "f56f561ce08b548b8b091e971df9fbe70504a5c3"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New directory outside the retained evidence")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(KEDGESPEC_REPO / "eval"):
        parser.error("Choose an output directory outside eval/")
    dependency_versions()
    snapshot = ensure_pinned_kedgespec()
    output.mkdir(parents=True)
    clone = output / "checkout"
    subprocess.run(["git", "clone", "--no-local", "--quiet", str(KEDGESPEC_REPO), str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "checkout", "--detach", REVISION4], check=True)
    # The original runner expects a src-layout cache. Materialize setuptools'
    # package-data mapping using the already verified M7 archive.
    shutil.copytree(snapshot, clone / "eval/.pinned_kedgespec")
    (clone / "eval/.pinned_kedgespec/.commit").write_text(PINNED_COMMIT + "\n")
    runner = clone / "eval/run_all.py"
    subprocess.run([sys.executable, "-I", str(runner)], cwd=clone, check=True)


if __name__ == "__main__":
    main()
