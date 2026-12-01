"""Compile, validate, publish, and load deterministic cross-plane artifacts."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..adapters import cedar, harness
from ..adapters.cedar import Projection
from ..nir import Governance, load_governance
from ..serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    read_document,
    validate_structure,
)
from .coverage import VERSION, Gap, ProviderConfig, load_providers, plan_coverage

COMPILER_VERSION = "0.2.0"
SOURCE = "source.nir.json"
MANIFEST = "manifest.json"


def _json_bytes(document: dict) -> bytes:
    return (canonical_json(document) + "\n").encode("utf-8")


@dataclass(frozen=True)
class Compilation:
    spec: Governance
    manifest: dict
    artifacts: dict[str, bytes]
    cedar: ProviderConfig | None
    projection: Projection | None

    @property
    def ready(self) -> bool:
        return self.stateless_ready or self.effect_ready

    @property
    def stateless_ready(self) -> bool:
        return self.manifest["deployment_status"] == "READY_FOR_STATELESS_PROFILE"

    @property
    def effect_ready(self) -> bool:
        return self.manifest["deployment_status"] == "READY_FOR_EFFECT_ADMISSION"

    @property
    def external_compatible(self) -> bool:
        return self.manifest["deployment_status"] == "READY_FOR_EXTERNAL_STATIC_PROFILE"

    def write(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in (
            *self.artifacts.items(),
            (MANIFEST, _json_bytes(self.manifest)),
        ):
            with NamedTemporaryFile(dir=directory, delete=False) as staging:
                temporary = Path(staging.name)
                try:
                    staging.write(data)
                    staging.close()
                    os.replace(temporary, directory / name)
                finally:
                    temporary.unlink(missing_ok=True)


def compile_governance(
    document: dict,
    provider_document: dict,
    *,
    execution: dict | None = None,
    unit: str | None = None,
) -> Compilation:
    spec = load_governance(document)
    coverage = plan_coverage(spec, load_providers(provider_document))
    gaps = list(coverage.gaps)
    mappings: list[dict[str, str]] = []
    files = {SOURCE: _json_bytes(document)}
    statuses = {SOURCE: "validated"}
    projection = None

    if coverage.cedar is not None:
        candidate = cedar.project(spec, coverage.analyses)
        try:
            cedar.validate_projection(candidate)
        except ValidationError as exc:
            gaps.append(Gap("$cedar", "CEDAR_VALIDATION_FAILED", str(exc)))
        else:
            projection = candidate
            generated = {
                cedar.POLICIES: projection.policies.encode("utf-8"),
                cedar.SCHEMA: _json_bytes(projection.schema),
                cedar.BINDINGS: _json_bytes(projection.bindings),
            }
            files.update(generated)
            statuses.update(
                {name: "analysis_only" if gaps else "validated" for name in generated}
            )
            mappings.extend(
                {"rule": item["rule"], "artifact": cedar.POLICIES, "target": annotation}
                for annotation, item in projection.bindings["policies"].items()
            )

    if coverage.harness is not None:
        bundle, guidance = harness.project(document, spec, coverage.harness)
        files[harness.BUNDLE], files[harness.GUIDANCE] = (
            _json_bytes(bundle),
            guidance.encode("utf-8"),
        )
        statuses.update(
            {
                name: "analysis_only" if gaps else "validated"
                for name in (harness.BUNDLE, harness.GUIDANCE)
            }
        )
        mappings.extend(
            {"rule": rule, "artifact": name, "target": rule}
            for rule in bundle["rule_ids"]
            for name in (harness.BUNDLE, harness.GUIDANCE)
        )

    assignments = []
    for assignment in coverage.assignments:
        record = assignment.to_dict()
        if (
            coverage.cedar is not None
            and assignment.provider == coverage.cedar.id
            and projection is None
        ):
            record.update(
                status="unsupported",
                provider=None,
                gap="Generated Cedar artifact failed native validation.",
            )
        assignments.append(record)
    manifest = {
        "version": VERSION,
        "governance": {"revision": spec.revision, "digest": spec.digest},
        "compiler_version": COMPILER_VERSION,
        "providers": [asdict(provider) for provider in coverage.providers],
        "artifacts": [
            {
                "name": name,
                "digest": bytes_digest(files[name]),
                "status": statuses[name],
            }
            for name in sorted(files)
        ],
        "rule_mappings": sorted(
            mappings, key=lambda item: (item["rule"], item["artifact"], item["target"])
        ),
        "assignments": assignments,
        "unsupported": [asdict(gap) for gap in gaps],
        "assurance": {
            "capability_claims": "BUILTIN_ADAPTER_PROFILE",
            "static_validation": "NATIVE_CEDAR_AND_BUNDLE_SCHEMA"
            if projection
            else "PARTIAL",
            "behavioral_conformance": "INDEPENDENT_SUITE_FOR_PROFILE",
            "deployment": "UNDEPLOYED",
        },
        "deployment_status": "ANALYSIS_ONLY" if gaps else "READY_FOR_STATELESS_PROFILE",
    }
    validate_structure("compilation-manifest", manifest, VERSION)
    compiled = Compilation(spec, manifest, files, coverage.cedar, projection)
    if execution is not None:
        if not unit:
            raise ValidationError("effect compilation requires a governance unit")
        if isinstance(execution, dict) and execution.get("version") == "0.5":
            from ..execution.portable import extend as extend_external

            return extend_external(compiled, execution, unit)
        from ..execution.contracts import extend

        return extend(compiled, execution, unit)
    return compiled


def read_compilation_from_bytes(raw_files: dict[str, bytes]) -> Compilation:
    """Verify manifest and artifact bytes strictly from an in-memory snapshot (read-once)."""
    manifest_raw = raw_files.get(MANIFEST)
    if manifest_raw is None:
        raise ValidationError("missing compiled manifest artifact")
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise ValidationError(f"invalid compiled manifest JSON: {exc}") from exc
    version = (
        manifest.get("version", VERSION) if isinstance(manifest, dict) else VERSION
    )
    validate_structure("compilation-manifest", manifest, version)
    verified: dict[str, bytes] = {}
    expected_names = {MANIFEST}
    for artifact in manifest["artifacts"]:
        name = artifact["name"]
        expected_names.add(name)
        content = raw_files.get(name)
        if content is None:
            raise ValidationError(f"missing compiled artifact {name}")
        if bytes_digest(content) != artifact["digest"]:
            raise ValidationError(
                f"compiled artifact digest mismatch for {name}"
            )
        verified[name] = content
    extra = sorted(set(raw_files) - expected_names)
    if extra:
        raise ValidationError(f"unexpected release artifacts present: {', '.join(extra)}")
    try:
        source = json.loads(verified[SOURCE])
    except (KeyError, ValueError, UnicodeError) as exc:
        raise ValidationError(f"invalid canonical source artifact: {exc}") from exc
    execution = manifest.get("execution", {})
    compiled = compile_governance(
        source,
        {"version": VERSION, "providers": manifest["providers"]},
        execution=execution.get("configuration"),
        unit=execution.get("unit"),
    )
    if manifest != compiled.manifest:
        raise ValidationError(
            "compilation manifest differs from the reconstructed rule projections"
        )
    projection = None
    if compiled.projection is not None:
        projection = cedar.Projection(
            verified[cedar.POLICIES].decode("utf-8"),
            json.loads(verified[cedar.SCHEMA]),
            json.loads(verified[cedar.BINDINGS]),
        )
    return Compilation(compiled.spec, manifest, verified, compiled.cedar, projection)


def read_compilation(directory: Path) -> Compilation:
    """Verify the manifest and installed artifact bytes against a deterministic rebuild."""
    manifest = read_document(directory / MANIFEST)
    version = (
        manifest.get("version", VERSION) if isinstance(manifest, dict) else VERSION
    )
    validate_structure("compilation-manifest", manifest, version)
    raw_files: dict[str, bytes] = {MANIFEST: (directory / MANIFEST).read_bytes()}
    for artifact in manifest["artifacts"]:
        raw_files[artifact["name"]] = (directory / artifact["name"]).read_bytes()
    return read_compilation_from_bytes(raw_files)
