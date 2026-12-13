"""Reviewed release scopes. Also loaded by the dependency-free build tools."""

import hashlib
import re

DELIVERY = "9d43ef3cff1c6ed3b39d1a27e1d142874dd9f307"
IMPLEMENTATION = "80be19d12e60b9727db367807d460f9d7495894d"


def matrix(version, source, wheel_hash):
    if not (
        isinstance(version, str)
        and re.fullmatch(r"[0-9.a-z]+", version)
        and re.fullmatch("[0-9a-f]{40}", source)
        and re.fullmatch("[0-9a-f]{64}", wheel_hash)
    ):
        raise ValueError("invalid package identity")
    rows = [
        {
            "channel": "published",
            "version": "0.9.0a2",
            "source": "b3d184e55c4417fe653f55357850a78f2870b612",
            "wheel_sha256": "b2da004446876fd0c8b5db4919d29633b6ccc28e8e2a69b968ce08199653975a",
            "provider_commit": "abfe6a403f6bad56c49637b71c64d4ef64d6b69c",
            "profile": "KedgeFlow",
            "scope": "M18A disposable qualification",
        },
        {
            "channel": "research",
            "version": "frozen",
            "source": "0fed0b8731ba176b49dc7684e24e3f224c323ca7",
            "wheel_sha256": None,
            "provider_commit": None,
            "profile": "publication",
            "scope": "historical replay only",
        },
    ]
    for profile, commit, scope in [
        (
            "Cedar 4.12.2 + harness + SQLite",
            source,
            "single-host reference, require installed test report",
        ),
        ("OPA 1.23.0", source, "snapshot decision only"),
        ("Agents 0.26.2 + LangGraph 1.2.24", source, "local framework adapters only"),
        ("KedgeFlow M22D", DELIVERY, "same-host only, require exact replay"),
        ("M22D hosted", DELIVERY, "pending separate hosted evidence"),
        ("M22D cross-host", DELIVERY, "pending operator acceptance"),
        ("M23", None, "pending independent participants"),
    ]:
        rows.append(
            {
                "channel": "candidate",
                "version": version,
                "source": source,
                "wheel_sha256": wheel_hash,
                "provider_commit": commit,
                "profile": profile,
                "scope": scope,
            }
        )
    return {
        "version": "1",
        "kedgeflow_implementation": IMPLEMENTATION,
        "profiles": rows,
    }


def catalog(manifest, wheel):
    try:
        version = manifest["version"]
        identity = manifest["artifacts"][wheel.name]
        actual = hashlib.sha256(wheel.read_bytes()).hexdigest()
        records = matrix(version, manifest["source_commit"], actual)
        if (
            manifest["package"] == "kedgespec"
            and manifest["working_tree_changes"] is False
            and wheel.name == f"kedgespec-{version}-py3-none-any.whl"
            and identity == {"sha256": actual, "size_bytes": wheel.stat().st_size}
            and records == manifest["provider_matrix"]
        ):
            return records
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid release manifest") from exc
    raise ValueError("release matrix or wheel identity mismatch")


def markdown(records):
    lines = [
        "# Compatibility by release",
        "",
        f"KedgeFlow implementation `{records['kedgeflow_implementation']}`",
        "",
        "Channel | Version | Profile | Evidence scope | Provider or adapter commit | Source | Wheel SHA-256",
        "--- | --- | --- | --- | --- | --- | ---",
    ]
    for row in records["profiles"]:
        lines.append(
            " | ".join(
                row[key] or "—"
                for key in (
                    "channel",
                    "version",
                    "profile",
                    "scope",
                    "provider_commit",
                    "source",
                    "wheel_sha256",
                )
            )
        )
    return "\n".join(lines) + "\n"
