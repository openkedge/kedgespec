"""Provider lifecycle for one co-located activation group."""

import json
from dataclasses import dataclass
from importlib.metadata import version
from typing import Literal, Protocol

from ..adapters import cedar, harness
from ..compiler.coverage import HARNESS_VERSION
from ..compiler.pipeline import MANIFEST, SOURCE, Compilation, read_compilation
from ..execution.contracts import ATOMIC_APPROVAL, EC_ARTIFACT, verify_contract
from ..sdk import Harness
from ..serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    digest,
    validate_structure,
)
from .workspace import VERSION, Workspace

Plane = Literal["cedar", "harness"]
Consumer = cedar.CedarAdapter | Harness
FILES: dict[Plane, tuple[str, ...]] = {
    "cedar": (cedar.POLICIES, cedar.SCHEMA, cedar.BINDINGS),
    "harness": (harness.BUNDLE, harness.GUIDANCE),
}
_CONTRACT = "kedgespec.local-lifecycle/v0.3"


def manifest_digest(manifest: dict) -> str:
    return bytes_digest((canonical_json(manifest) + "\n").encode("utf-8"))


def expected_artifacts(manifest: dict, plane: Plane) -> dict[str, str]:
    return {
        **{
            item["name"]: item["digest"]
            for item in manifest["artifacts"]
            if item["name"] in (*FILES[plane], SOURCE, EC_ARTIFACT)
        },
        MANIFEST: manifest_digest(manifest),
    }


def capability(plane: Plane, provider: dict, runtime: str) -> str:
    return f"{plane}/{runtime}/{provider['version']}/{provider['bindings']}@{provider['boundary']}"


@dataclass(frozen=True)
class PreparedProvider:
    target: str
    plane: Plane
    artifact_digests: tuple[str, ...]


class GovernanceProvider(Protocol):
    """Activation is assigned to the group coordinator for this local profile."""

    contract: str
    plane: Plane
    target: str

    def inspect(
        self,
        files: dict[str, bytes | None],
        readable: bool,
        compiled: Compilation | None,
    ) -> dict: ...
    def prepare(self, compiled: Compilation) -> PreparedProvider: ...
    def verify(self, compiled: Compilation, expected: PreparedProvider) -> Consumer: ...


@dataclass(frozen=True)
class LocalProvider:
    plane: Plane
    target: str
    contract: str = _CONTRACT

    def _provider(self, manifest: dict) -> dict | None:
        providers = manifest.get("providers", [])
        if not isinstance(providers, list):
            return None
        return next(
            (
                item
                for item in providers
                if isinstance(item, dict)
                and item.get("id") == self.target
                and item.get("adapter") == self.plane
            ),
            None,
        )

    def _load(self, compiled: Compilation) -> Consumer:
        if not compiled.ready:
            raise ValidationError("analysis-only artifacts cannot be adopted")
        if self.plane == "cedar":
            if (
                compiled.cedar is None
                or compiled.cedar.id != self.target
                or compiled.projection is None
            ):
                raise ValidationError(
                    "Cedar artifact is assigned to a different target"
                )
            return cedar.CedarAdapter(
                compiled.spec,
                compiled.cedar,
                compiled.projection,
                ready=True,
                decision_only=compiled.effect_ready,
            )
        raw = json.loads(compiled.artifacts[harness.BUNDLE])
        if raw["provider"] != self.target:
            raise ValidationError("harness artifact is assigned to a different target")
        consumer = Harness(raw)
        consumer.capabilities()
        return consumer

    def expected(self, manifest: dict) -> PreparedProvider:
        return PreparedProvider(
            self.target,
            self.plane,
            tuple(expected_artifacts(manifest, self.plane).values()),
        )

    def prepare(self, compiled: Compilation) -> PreparedProvider:
        self._load(compiled)
        return self.expected(compiled.manifest)

    def verify(self, compiled: Compilation, expected: PreparedProvider) -> Consumer:
        resolved = tuple(expected_artifacts(compiled.manifest, self.plane).values())
        if (expected.target, expected.plane, expected.artifact_digests) != (
            self.target,
            self.plane,
            resolved,
        ):
            raise ValidationError(
                "loaded provider artifacts differ from the prepared identities"
            )
        return self._load(compiled)

    def inspect(
        self,
        files: dict[str, bytes | None],
        readable: bool,
        compiled: Compilation | None,
    ) -> dict:
        relevant = {
            name: files.get(name)
            for name in (
                *FILES[self.plane],
                SOURCE,
                MANIFEST,
                *((EC_ARTIFACT,) if EC_ARTIFACT in files else ()),
            )
        }
        hashes = {
            name: bytes_digest(data) if data is not None else None
            for name, data in relevant.items()
        }
        manifest = _parse(files.get(MANIFEST))
        provider = self._provider(manifest)
        runtime = version("cedarpy") if self.plane == "cedar" else HARNESS_VERSION
        profile = None
        if provider and all(
            isinstance(provider.get(field), str)
            for field in ("version", "bindings", "boundary")
        ):
            profile = capability(self.plane, provider, runtime)
        gov = (
            _parse(files.get(harness.BUNDLE)) if self.plane == "harness" else manifest
        ).get("governance")
        gov = gov if isinstance(gov, dict) else {}
        revision = (
            gov.get("revision")
            if isinstance(gov.get("revision"), str) and gov["revision"]
            else None
        )
        source = gov.get("digest") if _digest_text(gov.get("digest")) else None
        if not readable:
            status, diagnostic = (
                "UNKNOWN",
                "Provider artifact reads could not be completed.",
            )
        elif any(value is None for value in relevant.values()):
            status, diagnostic = "MISSING", "One or more provider artifacts are absent."
        elif compiled is None:
            status, diagnostic = (
                "INVALID",
                "Active generation failed integrity or load validation.",
            )
        else:
            try:
                self._load(compiled)
            except (ValidationError, ValueError, KeyError):
                status, diagnostic = (
                    "INVALID",
                    "Provider could not load the active generation.",
                )
            else:
                status, diagnostic = "LOADED", None
        return {
            "plane": self.plane,
            "target": self.target,
            "status": status,
            "artifacts": hashes,
            "revision": revision,
            "source_digest": source,
            "capability": profile,
            "diagnostic": diagnostic,
        }


def _digest_text(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 71
        and value.startswith("sha256:")
        and all(char in "0123456789abcdef" for char in value[7:])
    )


def _parse(raw: bytes | None) -> dict:
    try:
        result = json.loads(raw) if raw else {}
        return result if isinstance(result, dict) else {}
    except (ValueError, UnicodeError):
        return {}


def local_providers(workspace: Workspace) -> tuple[LocalProvider, LocalProvider]:
    targets = workspace.config["targets"]
    return LocalProvider("cedar", targets["cedar"]), LocalProvider(
        "harness", targets["harness"]
    )


def read_pointer(workspace: Workspace) -> tuple[str, dict | None, str | None]:
    try:
        raw = workspace.pointer.read_bytes()
    except FileNotFoundError:
        return "MISSING", None, None
    except OSError:
        return "UNKNOWN", None, None
    identity = bytes_digest(raw)
    try:
        pointer = json.loads(raw)
        validate_structure("active-generation", pointer, VERSION)
        if pointer["workspace"] != workspace.id:
            raise ValidationError("active generation belongs to a different workspace")
    except (ValueError, UnicodeError):
        return "UNKNOWN", None, identity
    return "ACTIVE", pointer, identity


def load_generation(workspace: Workspace, pointer: dict) -> Compilation:
    compiled = read_compilation(workspace.release_dir(pointer["release"]))
    if digest(compiled.manifest) != pointer["compilation"]:
        raise ValidationError("active compilation differs from the pointer identity")
    return compiled


def inspect(workspace: Workspace) -> dict:
    status, pointer, pointer_evidence = read_pointer(workspace)
    providers: list[dict] = []
    if pointer is None:
        for provider in local_providers(workspace):
            providers.append(
                {
                    "plane": provider.plane,
                    "target": provider.target,
                    "status": status,
                    "revision": None,
                    "source_digest": None,
                    "capability": None,
                    "artifacts": {},
                    "diagnostic": "The active generation pointer could not be resolved.",
                }
            )
        return {
            "pointer_status": status,
            "pointer": pointer,
            "pointer_evidence": pointer_evidence,
            "providers": providers,
        }
    directory = workspace.release_dir(pointer["release"])
    files: dict[str, bytes | None] = {}
    readable = True
    names = [*FILES["cedar"], *FILES["harness"], SOURCE, MANIFEST]
    for name in names:
        try:
            files[name] = (directory / name).read_bytes()
        except FileNotFoundError:
            files[name] = None
        except OSError:
            readable = False
            files[name] = None
    if (
        _parse(files.get(MANIFEST)).get("version") == "0.4"
        or (directory / EC_ARTIFACT).exists()
    ):
        try:
            files[EC_ARTIFACT] = (directory / EC_ARTIFACT).read_bytes()
        except FileNotFoundError:
            files[EC_ARTIFACT] = None
        except OSError:
            readable = False
            files[EC_ARTIFACT] = None
    try:
        compiled = (
            load_generation(workspace, pointer)
            if readable and all(files.values())
            else None
        )
        if compiled is not None and (
            compiled.artifacts
            != {key: data for key, data in files.items() if key != MANIFEST}
            or manifest_digest(compiled.manifest)
            != bytes_digest(files[MANIFEST] or b"")
        ):
            compiled = None
    except (ValidationError, OSError):
        compiled = None
    providers = [
        provider.inspect(files, readable, compiled)
        for provider in local_providers(workspace)
    ]
    return {
        "pointer_status": status,
        "pointer": pointer,
        "pointer_evidence": pointer_evidence,
        "providers": providers,
    }


def verify_execution(compiled: Compilation) -> dict:
    if not compiled.effect_ready:
        raise ValidationError("generation is not effect-ready")
    contract = json.loads(compiled.artifacts[EC_ARTIFACT])
    verify_contract(contract)
    execution = compiled.manifest["execution"]
    if (
        execution["qualification"] != "LOCAL_REFERENCE"
        or execution["configuration"]["provider"] != "local_sqlite"
        or contract["id"] != execution["contract"]
        or contract["governance"]["enforcement_digest"]
        != execution["enforcement_digest"]
    ):
        raise ValidationError(
            "the active effect provider does not bind the validated NEC"
        )
    if execution["configuration"].get("requirement_composition") == ATOMIC_APPROVAL:
        coverage = execution.get("composition", {})
        if (
            coverage.get("status") != "QUALIFIED_ATOMIC_COMPOSITION"
            or coverage.get("boundary") != "sqlite_restart_commit"
        ):
            raise ValidationError("the local approval composition is unqualified")
    return contract
