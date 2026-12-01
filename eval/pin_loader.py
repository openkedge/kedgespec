"""Load KedgeSpec from an exact immutable git commit (never dirty working tree)."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PINNED_COMMIT = "71354dcd9dbb02baf83ca2a380659f16d7b926f8"
PUBLISHED_ORIGIN_COMMIT = "d51669c698af6f12b475643349204a1e345716fd"
KEDGEFLOW_PINNED_COMMIT = "abfe6a403f6bad56c49637b71c64d4ef64d6b69c"
KEDGESPEC_REPO = Path(__file__).resolve().parent.parent
EXTRACT_DIR = Path(__file__).resolve().parent / ".pinned_kedgespec"


def ensure_pinned_kedgespec() -> Path:
    """Export PINNED_COMMIT via git archive into EXTRACT_DIR and put on sys.path."""
    marker = EXTRACT_DIR / ".commit"
    if not (marker.exists() and marker.read_text().strip() == PINNED_COMMIT):
        if EXTRACT_DIR.exists():
            import shutil
            shutil.rmtree(EXTRACT_DIR)
        EXTRACT_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix=".tar") as tmp:
            subprocess.run(
                ["git", "-C", str(KEDGESPEC_REPO), "archive", "--format=tar", "-o", tmp.name, PINNED_COMMIT],
                check=True,
            )
            with tarfile.open(tmp.name, "r") as tf:
                tf.extractall(EXTRACT_DIR, filter="data")
        marker.write_text(PINNED_COMMIT + "\n")

    src_path = str(EXTRACT_DIR / "src")
    if src_path not in sys.path:
        sys.path.insert(0, src_path)
    # Only evict if kedgespec was loaded from somewhere OTHER than EXTRACT_DIR
    loaded = sys.modules.get("kedgespec")
    if loaded is not None:
        loaded_file = getattr(loaded, "__file__", "") or ""
        if not loaded_file.startswith(src_path):
            for mod in list(sys.modules):
                if mod == "kedgespec" or mod.startswith("kedgespec."):
                    del sys.modules[mod]
    return EXTRACT_DIR


def write_env_manifest(out_path: Path) -> dict:
    """Record exact hardware, OS, Python, dependency, and commit versions."""
    ensure_pinned_kedgespec()
    import cedarpy
    import yaml
    import jsonschema

    # Parse version directly from pinned pyproject.toml
    pyproject_text = (EXTRACT_DIR / "pyproject.toml").read_text()
    pkg_version = "unknown"
    for line in pyproject_text.splitlines():
        if line.strip().startswith("version = "):
            pkg_version = line.split("=", 1)[1].strip().strip('"')
            break

    # Verify public accessibility of PINNED_COMMIT vs origin/main
    origin_sha = subprocess.check_output(
        ["git", "-C", str(KEDGESPEC_REPO), "rev-parse", "origin/main"], text=True
    ).strip()
    is_ancestor = subprocess.run(
        ["git", "-C", str(KEDGESPEC_REPO), "merge-base", "--is-ancestor", PINNED_COMMIT, "origin/main"]
    ).returncode == 0

    cpu_brand = platform.processor() or platform.machine()
    try:
        cpu_brand = subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        pass

    manifest = {
        "evaluated_repo": "https://github.com/openkedge/kedgespec",
        "evaluated_commit": PINNED_COMMIT,
        "evaluated_package_version": pkg_version,
        "origin_main_commit": origin_sha,
        "evaluated_commit_public_on_origin_main": is_ancestor,
        "kedgeflow_pinned_commit": KEDGEFLOW_PINNED_COMMIT,
        "disposable_ci_qualification_run_id": "46504648464",
        "python_version": sys.version.split()[0],
        "os_platform": platform.platform(),
        "machine": platform.machine(),
        "cpu": cpu_brand,
        "cpu_count": os.cpu_count(),
        "dependencies": {
            "cedarpy": importlib.metadata.version("cedarpy"),
            "PyYAML": importlib.metadata.version("PyYAML"),
            "jsonschema": importlib.metadata.version("jsonschema"),
        },
        "source_extraction_method": "git archive (clean immutable snapshot, excluding uncommitted working-tree changes)",
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
