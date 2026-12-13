"""Workspace configuration and crash-durable local publication primitives."""

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..compiler.coverage import PROFILES, load_providers
from ..serialization import (
    ValidationError,
    canonical_json,
    digest,
    read_document,
    validate_structure,
)

VERSION = "0.3"
CONFIG = "workspace.yaml"


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path: Path, document: dict) -> None:
    """Publish one complete document and sync its directory entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write((canonical_json(document) + "\n").encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
            file.close()
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class Workspace:
    root: Path
    config: dict
    id: str

    @classmethod
    def load(cls, directory: Path) -> "Workspace":
        root = directory.resolve()
        config = read_document(root / CONFIG)
        validate_structure(
            "workspace",
            config,
            config.get("version", VERSION) if isinstance(config, dict) else VERSION,
        )
        identity = digest(
            {
                "profile": VERSION,
                "unit": config["unit"],
                "environment": config["environment"],
            }
        )
        workspace = cls(root, config, identity)
        paths = [workspace.path(key) for key in ("source", "providers", "state_dir")]
        if len(set(paths)) != 3 or any(paths[2] in path.parents for path in paths[:2]):
            raise ValidationError(
                "workspace source, provider configuration and state paths must be separate"
            )
        if "execution" in config:
            execution_path = workspace.path("execution")
            if execution_path in paths or paths[2] in execution_path.parents:
                raise ValidationError(
                    "execution profile must be separate from source, providers and state"
                )
        return workspace

    def execution(self) -> dict | None:
        if "execution" not in self.config:
            return None
        profile = read_document(self.path("execution"))
        if self.config["version"] == "0.5":
            validate_structure("external-provider-config", profile, "0.5")
        else:
            validate_structure("execution-provider-config", profile, "0.4")
        return profile

    def path(self, entry: str) -> Path:
        path = (self.root / self.config[entry]).resolve()
        if path == self.root or self.root not in path.parents:
            raise ValidationError(
                f"workspace {entry} must resolve inside the workspace"
            )
        return path

    @property
    def identity(self) -> dict:
        return {
            "id": self.id,
            "config_digest": digest(self.config),
            **{key: self.config[key] for key in ("unit", "environment", "owner")},
        }

    @property
    def pointer(self) -> Path:
        return self.path("state_dir") / "active.json"

    def release_dir(self, release: str) -> Path:
        return self.path("state_dir") / "releases" / release

    def providers(self) -> dict:
        raw = read_document(self.path("providers"))
        load_providers(raw)
        return raw


def initialize(
    directory: Path,
    *,
    unit: str = "sre",
    environment: str = "local",
    owner: str = "local-operator",
    execution: bool = False,
) -> Workspace:
    config: dict = {
        "version": VERSION,
        "unit": unit,
        "environment": environment,
        "owner": owner,
        "source": "governance.yaml",
        "providers": "providers.yaml",
        "state_dir": ".kedgespec",
        "approval": "local_explicit",
        "activation": "local_atomic_pointer",
        "targets": {"cedar": "local-cedar", "harness": "local-harness"},
    }
    if execution:
        config.update(version="0.4", execution="execution.yaml")
    validate_structure("workspace", config, config["version"])
    directory.mkdir(parents=True, exist_ok=True)
    if (directory / CONFIG).exists():
        current = Workspace.load(directory)
        if current.config != config:
            raise ValidationError(
                "the existing workspace configuration differs from the requested initialization"
            )
        return current
    provider_doc = {
        "version": "0.2",
        "providers": [
            {
                "id": config["targets"][adapter],
                "adapter": adapter,
                "version": version,
                "boundary": boundary,
                "bindings": bindings,
            }
            for adapter, (version, boundary, bindings) in sorted(PROFILES.items())
        ],
    }
    documents = {
        "governance.yaml": {
            "version": "0.2",
            "revision": "initial",
            "facts": {},
            "mandates": [],
            "hard_policies": [],
            "tenets": [],
            "obligations": [],
        },
        "providers.yaml": provider_doc,
        CONFIG: config,
    }
    if execution:
        documents = {
            **{key: val for key, val in documents.items() if key != CONFIG},
            "execution.yaml": {
                "version": "0.4",
                "provider": "local_sqlite",
                "id": "local-sqlite",
                "evidence_profile": "trusted_monitoring",
                "audience": f"{environment}/restart",
            },
            CONFIG: config,
        }
    for name, doc in documents.items():
        path = directory / name
        try:
            with path.open("x", encoding="utf-8") as file:
                file.write(canonical_json(doc) + "\n")
                file.flush()
                os.fsync(file.fileno())
        except FileExistsError:
            if name == CONFIG and read_document(path) != config:
                raise ValidationError(
                    "another initializer created a different workspace configuration"
                ) from None
    sync_directory(directory)
    return Workspace.load(directory)
