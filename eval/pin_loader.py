"""Evaluate a historical source tree in an isolated, integrity-checked directory."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

PINNED_COMMIT = "93329cadafb2705795300fbb3574cafd86c56cc2"
PINNED_VERSION = "0.8.0a4"
HISTORICAL_LLM_COMMIT = "97ecd67b8e8c44ddf9a9dbe60184259c50113c60"
HISTORICAL_LLM_VERSION = "0.8.0a3"
KEDGESPEC_REPO = Path(__file__).resolve().parent.parent
_snapshot: tempfile.TemporaryDirectory | None = None
_tree: dict[str, str] = {}


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(KEDGESPEC_REPO), *args], text=True).strip()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_version(root: Path) -> None:
    version = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
    if version != PINNED_VERSION:
        raise RuntimeError(f"Expected KedgeSpec {PINNED_VERSION}, extracted {version}")


def local_provenance(commit: str) -> str:
    if commit != PINNED_COMMIT:
        raise ValueError(f"This protocol requires implementation {PINNED_COMMIT}")
    if git("cat-file", "-t", commit) != "commit":
        raise RuntimeError(f"Not a commit: {commit}")
    local_head = git("rev-parse", "--verify", "HEAD")
    if subprocess.run(
        ["git", "-C", str(KEDGESPEC_REPO), "merge-base", "--is-ancestor", commit, local_head],
        check=False,
    ).returncode:
        raise RuntimeError("Implementation pin is outside the local repository HEAD history")
    return local_head


def fingerprint(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): sha256(p)
        for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }


def validate_imports(src: Path) -> None:
    for name, mod in tuple(sys.modules.items()):
        if name == "kedgespec" or name.startswith("kedgespec."):
            origin = getattr(mod, "__file__", None)
            if origin is None or not Path(origin).resolve().is_relative_to(src):
                raise RuntimeError(f"Unexpected import origin for {name}: {origin}")


def verify_snapshot() -> None:
    if _snapshot is None:
        raise RuntimeError("The pinned implementation has not been loaded")
    root = Path(_snapshot.name).resolve()
    validate_version(root)
    if fingerprint(root) != _tree:
        raise RuntimeError("Pinned source or schema integrity check failed")
    validate_imports(root / "src")


def ensure_pinned_kedgespec() -> Path:
    global _snapshot, _tree
    if _snapshot is not None:
        verify_snapshot()
        return Path(_snapshot.name).resolve()

    local_provenance(PINNED_COMMIT)
    with tempfile.TemporaryFile() as archive:
        subprocess.run(
            ["git", "-C", str(KEDGESPEC_REPO), "archive", "--format=tar", PINNED_COMMIT],
            stdout=archive, check=True,
        )
        archive.seek(0)
        snapshot = tempfile.TemporaryDirectory(prefix="kedgespec-research-")
        root = Path(snapshot.name).resolve()
        with tarfile.open(fileobj=archive, mode="r:") as tar:
            tar.extractall(root, filter="data")
    # Match the pinned setuptools package-data layout without installing the project.
    shutil.copytree(root / "schemas", root / "src/kedgespec/schemas")
    validate_version(root)
    validate_imports(root / "src")
    _tree = fingerprint(root)
    _snapshot = snapshot
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "src"))
    return root


def dependency_versions() -> dict[str, str]:
    installed = {}
    for line in (KEDGESPEC_REPO / "eval" / "requirements.lock").read_text().splitlines():
        name, expected = line.split("==")
        version = importlib.metadata.version(name)
        if version != expected:
            raise RuntimeError(f"{name} must be {expected}, installed {version}")
        installed[name] = version
    return installed


def _optional_ref(ref: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(KEDGESPEC_REPO), "rev-parse", "--verify", ref],
        capture_output=True, text=True, check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def write_env_manifest(out_path: Path) -> dict:
    root = ensure_pinned_kedgespec()
    import kedgespec.schemas as schemas

    # The source package's resource path must resolve within this same archive.
    for path in schemas.__path__:
        if not Path(path).resolve().is_relative_to(root):
            raise RuntimeError(f"Unexpected schema origin: {path}")
    verify_snapshot()
    dirty_status = bool(git("status", "--porcelain"))
    local_head = local_provenance(PINNED_COMMIT)
    origin_main = _optional_ref("origin/main")
    manifest = {
        "evaluated_repo": "https://github.com/openkedge/kedgespec",
        "evaluated_commit": PINNED_COMMIT,
        "evaluated_package_version": PINNED_VERSION,
        "historical_llm_commit": HISTORICAL_LLM_COMMIT,
        "historical_llm_package_version": HISTORICAL_LLM_VERSION,
        "local_head_commit": local_head,
        "local_origin_main_commit": origin_main,
        "public_reachability": "evaluated commit 93329cad and historical LLM commit 97ecd67b verified publicly reachable on github.com/openkedge/kedgespec; harness commit reachability verified separately",
        "harness_checkout_commit": git("rev-parse", "HEAD"),
        "dirty_worktree": dirty_status,
        "harness_source_sha256": {
            p.name: sha256(p) for p in sorted((KEDGESPEC_REPO / "eval").glob("*.py"))
        },
        "python_version": platform.python_version(),
        "os_platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "dependencies": dependency_versions(),
        "provider_engines": {"cedar": importlib.metadata.version("cedarpy"), "sqlite": sqlite3.sqlite_version},
        "source_extraction_method": "fresh git archive in a process-private directory with SHA-256 verification",
    }
    out_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
