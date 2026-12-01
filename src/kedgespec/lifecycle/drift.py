"""Compare the recorded deployment with freshly observed provider state."""

import json

from ..adapters.harness import BUNDLE
from ..compiler.pipeline import SOURCE
from ..nir import load_governance
from ..sdk import Harness
from ..serialization import digest
from .providers import FILES, capability, expected_artifacts
from .workspace import Workspace


def findings(workspace: Workspace, state: dict, observed: dict) -> list[dict]:
    deployed = state["deployed"]
    manifest = deployed["manifest"] if deployed else None
    result = []
    for actual in observed["providers"]:
        plane, target = actual["plane"], actual["target"]
        expected = expected_artifacts(manifest, plane) if manifest else {}
        mapped = manifest["rule_mappings"] if manifest else []

        def add(
            kind: str,
            detail: str,
            *,
            name: str | None = None,
            before=None,
            after=None,
            rules=(),
            mapped=mapped,
            plane=plane,
            target=target,
        ) -> None:
            affected = set(rules) or {
                row["rule"]
                for row in mapped
                if row["artifact"] in FILES[plane]
                and (
                    name is None or name not in FILES[plane] or row["artifact"] == name
                )
            }
            if not affected and name in FILES[plane]:
                affected = {
                    row["rule"] for row in mapped if row["artifact"] in FILES[plane]
                }
            result.append(
                {
                    "kind": kind,
                    "plane": plane,
                    "provider": target,
                    "artifact": name,
                    "expected": before,
                    "observed": after,
                    "affected_rules": sorted(affected),
                    "assurance": "STRUCTURAL_ANALYSIS"
                    if kind == "NORMATIVE_DRIFT"
                    else "INCOMPLETE"
                    if kind == "UNKNOWN_STATE"
                    else "OBSERVED_LOCAL",
                    "detail": detail,
                }
            )

        if actual["status"] == "UNKNOWN":
            add("UNKNOWN_STATE", actual["diagnostic"], before=expected, after=actual)
            continue
        if not deployed:
            if observed["pointer"] is not None:
                add(
                    "UNRECORDED_DEPLOYMENT",
                    "An active pointer exists without a recorded verified deployment.",
                    after=observed["pointer"],
                )
            elif actual["status"] == "MISSING":
                add("MISSING_DEPLOYMENT", "The provider has not been deployed.")
            continue
        if (
            observed["pointer"] != deployed["pointer"]
            and observed["pointer"] is not None
        ):
            add(
                "GENERATION_DRIFT",
                "The active generation pointer differs from the recorded deployment.",
                before=deployed["pointer"],
                after=observed["pointer"],
            )
        original_pointer = deployed["verified_observed"]["pointer_evidence"]
        if (
            observed["pointer"] == deployed["pointer"]
            and observed["pointer_evidence"] != original_pointer
        ):
            add(
                "ARTIFACT_DRIFT",
                "The active pointer bytes differ from the verified generation pointer.",
                name="active.json",
                before=original_pointer,
                after=observed["pointer_evidence"],
            )
        for name, expected_digest in expected.items():
            real_digest = actual["artifacts"].get(name)
            if real_digest is None:
                add(
                    "MISSING_DEPLOYMENT",
                    "A recorded artifact is absent.",
                    name=name,
                    before=expected_digest,
                )
            elif real_digest != expected_digest:
                add(
                    "ARTIFACT_DRIFT",
                    "The observed artifact bytes differ from the recorded digest.",
                    name=name,
                    before=expected_digest,
                    after=real_digest,
                )
        declared = deployed["declared"]
        if actual["source_digest"] is not None and (
            actual["revision"],
            actual["source_digest"],
        ) != (declared["revision"], declared["digest"]):
            add(
                "REVISION_DRIFT",
                "The provider artifact identifies a different governance source.",
                before={"revision": declared["revision"], "digest": declared["digest"]},
                after={
                    "revision": actual["revision"],
                    "digest": actual["source_digest"],
                },
            )
        provider = next(
            (
                item
                for item in deployed["manifest"]["providers"]
                if item["id"] == target and item["adapter"] == plane
            ),
            None,
        )
        if provider:
            expected_profile = capability(plane, provider, provider["version"])
            if (
                actual["capability"] != expected_profile
                and actual["status"] != "MISSING"
            ):
                add(
                    "CAPABILITY_DRIFT",
                    "The observed version or binding profile differs from the approved provider.",
                    before=expected_profile,
                    after=actual["capability"],
                )
        elif actual["status"] != "MISSING":
            add(
                "CAPABILITY_DRIFT",
                "The workspace target differs from the approved provider.",
                after=actual["capability"],
            )
        if actual["status"] == "INVALID":
            add(
                "UNKNOWN_STATE",
                "The provider's actual adoption could not be verified.",
                before=expected,
                after=actual,
            )
        if plane == "harness" and actual["artifacts"].get(BUNDLE) not in {
            None,
            expected.get(BUNDLE),
        }:
            change = _normative(workspace, deployed, observed)
            if change:
                add(
                    "NORMATIVE_DRIFT",
                    "The observed harness bundle has different structured rule declarations.",
                    name=BUNDLE,
                    before=declared["digest"],
                    after=change,
                    rules=tuple(rule for group in change.values() for rule in group),
                )
    return result


def _normative(workspace: Workspace, deployed: dict, observed: dict) -> dict:
    try:
        previous = json.loads(
            (
                workspace.release_dir(deployed["pointer"]["release"]) / SOURCE
            ).read_bytes()
        )
        if digest(previous) != deployed["declared"]["digest"]:
            return {}
        if observed["pointer"]["release"] == deployed["pointer"]["release"]:
            # The authoritative archived source can still be read when only the harness file changed.
            load_governance(previous)
        current = json.loads(
            (
                workspace.release_dir(observed["pointer"]["release"]) / BUNDLE
            ).read_bytes()
        )
        Harness(current)
    except (OSError, ValueError, TypeError, KeyError):
        return {}
    changes = {}
    for group in ("mandates", "hard_policies", "tenets", "obligations", "budgets"):
        a = {entry["id"]: entry for entry in previous.get(group, [])}
        b = {entry["id"]: entry for entry in current["nir"].get(group, [])}
        changed = sorted(
            rule for rule in a.keys() | b.keys() if a.get(rule) != b.get(rule)
        )
        if changed:
            changes[group] = changed
    return changes


def report(workspace: Workspace, state: dict, observed: dict) -> dict:
    diagnostics = findings(workspace, state, observed)
    status = (
        "DRIFT"
        if any(item["kind"] != "UNKNOWN_STATE" for item in diagnostics)
        else "UNKNOWN"
        if diagnostics
        else "IN_SYNC"
    )
    if state["pending"] is not None:
        status = "UNKNOWN"
    return {
        "version": "0.3",
        "workspace": workspace.id,
        "generation": state["generation"],
        "status": status,
        "deployed": state["deployed"],
        "observed": observed,
        "findings": diagnostics,
    }
