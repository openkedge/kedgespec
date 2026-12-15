"""Offline provider wheel locks. Only explicit qualification runs provider code."""

import hashlib
import json
import os
import re
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from ..lifecycle.workspace import write_json
from ..serialization import ValidationError, digest, read_document

REQUIRED = {
    "parameters",
    "denial",
    "commit",
    "original_receipt",
    "single_duty",
    "unsupported_composition",
    "langgraph",
    "agents",
}


def mirror():
    root = os.getenv("KEDGESPEC_MIRROR")
    if not root or not Path(root).is_absolute():
        raise ValidationError("set KEDGESPEC_MIRROR to the absolute offline mirror")
    return Path(root).resolve()


def wheel_identity(name, sha, module):
    from packaging.requirements import Requirement
    from packaging.utils import parse_wheel_filename

    if (
        not isinstance(name, str)
        or Path(name).name != name
        or not name.endswith(".whl")
        or not isinstance(module, str)
        or not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", module)
    ):
        raise ValidationError("expected a wheel basename and conformance module")
    wheel = mirror() / name
    if (
        wheel.is_symlink()
        or not wheel.is_file()
        or hashlib.sha256(wheel.read_bytes()).hexdigest() != sha
    ):
        raise ValidationError("offline wheel absent or package digest differs")
    try:
        package, version, _, _ = parse_wheel_filename(name)
        installed = metadata.distribution(package)
        if installed.version != str(version):
            raise ValidationError("installed provider version differs")
        entry = module.replace(".", "/") + ".py"
        with ZipFile(wheel) as archive:
            if entry not in archive.namelist() or len(set(archive.namelist())) != len(
                archive.namelist()
            ):
                raise ValidationError("missing conformance module or duplicate entry")
            for member in archive.namelist():
                if member.endswith("/"):
                    continue
                if Path(member).is_absolute() or ".." in Path(member).parts:
                    raise ValidationError("invalid wheel path")
                if member.endswith(".dist-info/RECORD"):
                    continue
                path = Path(installed.locate_file(member))
                if not path.is_file() or path.read_bytes() != archive.read(member):
                    raise ValidationError(
                        "installed provider files differ from approved wheel"
                    )
        requirements = [Requirement(raw) for raw in installed.requires or ()]
        bounds = [
            req.specifier
            for req in requirements
            if req.name.lower() == "kedgespec" and req.marker is None
        ]
        engine = metadata.version("kedgespec")
        if (
            len(bounds) != 1
            or not str(bounds[0])
            or not bounds[0].contains(engine, prereleases=True)
        ):
            raise ValidationError("package compatibility range excludes this engine")
    except (metadata.PackageNotFoundError, BadZipFile, ValueError) as exc:
        raise ValidationError(
            f"provider installation is unavailable or incompatible: {exc}"
        ) from exc
    return {
        "name": package,
        "version": installed.version,
        "wheel": name,
        "sha256": sha,
        "compatibility": str(bounds[0]),
        "engine": engine,
        "module": module,
    }


def missing(report):
    passed = report.get("passed")
    if (
        not isinstance(passed, list)
        or not all(isinstance(case, str) for case in passed)
        or not all(
            isinstance(report.get(key), str) and report[key]
            for key in ("pin", "profile", "provider")
        )
    ):
        raise ValidationError("invalid provider conformance evidence")
    return sorted(REQUIRED - set(passed))


def _run_installed(package):
    """Recheck the isolated interpreter's installation before importing provider code."""
    import importlib.util
    import runpy

    module = package["module"]
    if wheel_identity(package["wheel"], package["sha256"], module) != package:
        raise ValidationError("isolated provider installation differs")
    entry = module.replace(".", "/") + ".py"
    path = metadata.distribution(package["name"]).locate_file(entry)
    spec = importlib.util.find_spec(module)
    if spec is None or not spec.origin or Path(spec.origin) != Path(path):
        raise ValidationError("isolated provider module origin differs")
    runpy.run_module(module, run_name="__main__")


def qualify(name, sha, module):
    package = wheel_identity(name, sha, module)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                (
                    "import json,sys;"
                    "from kedgespec.language.packages import _run_installed;"
                    "_run_installed(json.loads(sys.argv[1]))"
                ),
                json.dumps(package),
            ],
            check=True,
            timeout=120,
            capture_output=True,
            text=True,
        )
        report = json.loads(result.stdout)
        if not isinstance(report, dict):
            raise ValidationError("expected a conformance record")
    except (subprocess.SubprocessError, ValueError) as exc:
        raise ValidationError("installed provider conformance failed") from exc
    gaps = missing(report)
    record = {
        "package": package,
        "report": report,
        "missing": gaps,
        "status": "UNQUALIFIED" if gaps else "PASSED_INSTALLED_SCENARIOS",
    }
    pin = digest(record)
    if not gaps:
        write_json(mirror() / (pin[7:] + ".json"), record)
    return {"id": pin, **record}


def locked(pins):
    packages = []
    seen = set()
    for pin in pins:
        if not isinstance(pin, str) or not re.fullmatch("sha256:[0-9a-f]{64}", pin):
            raise ValidationError("expected exact provider evidence pin")
        record = read_document(mirror() / (pin[7:] + ".json"))
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("report"), dict)
            or not isinstance(record.get("package"), dict)
            or not {"name", "module", "sha256", "wheel"} <= record["package"].keys()
            or digest(record) != pin
            or record.get("status") != "PASSED_INSTALLED_SCENARIOS"
            or record.get("missing") != []
            or missing(record["report"])
        ):
            raise ValidationError(
                "provider evidence differs or lacks required scenarios"
            )
        pkg = record["package"]
        if (
            wheel_identity(pkg["wheel"], pkg["sha256"], pkg["module"]) != pkg
            or pkg["name"] in seen
        ):
            raise ValidationError("duplicate or changed package identity")
        seen.add(pkg["name"])
        packages.append(
            {
                "evidence": pin,
                **pkg,
                "registration": record["report"]["pin"],
                "profile": record["report"]["profile"],
            }
        )
    return sorted(packages, key=lambda pkg: pkg["name"])
