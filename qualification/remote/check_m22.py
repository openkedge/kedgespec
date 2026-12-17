"""Offline structural review of an M22 operator handoff. Never authorizes a run."""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPLAY = ROOT / "m22d/results/settlement-handoff.json"
ROLES = {"control", "consumer", "peer", "postgres"}
INVENTORY = {
    "authorized_hosts": "host domain authorization",
    "provider_instances": "role host identity binary_sha256",
    "trust_roots": "identity root_sha256",
    "identity_owners": "identity owner",
    "database_owners": "database owner",
    "effect_writers": "identity database owner",
    "measured_clock_bounds": "host max_error_ms evidence",
    "recovery_owners": "owner",
    "independent_target_observers": "owner read_only_evidence",
    "acceptance_authorities": "owner read_only_evidence",
}
FAULTS = {
    "network": {"partition", "delayed_delivery"},
    "storage": {"interruption", "restore"},
    "revocation": {"revoke"},
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate field")
    return obj


def records(rows, name, fields):
    require(type(rows) is list, f"{name} must be a list")
    for row in rows:
        require(
            type(row) is dict and set(row) == set(fields.split()),
            f"invalid {name} fields",
        )
        for field, value in row.items():
            if field == "max_error_ms":
                valid = type(value) is int and 0 <= value < 2**53
            else:
                valid = type(value) is str and bool(value) and value == value.strip()
                if field.endswith("_sha256"):
                    valid = valid and re.fullmatch("[0-9a-f]{64}", value)
            require(valid, f"invalid {name}.{field}")


def index(rows, field, name):
    by_key = {row[field]: row for row in rows}
    require(len(by_key) == len(rows), f"duplicate {name}.{field}")
    return by_key


def inspect(data):
    replay = json.loads(REPLAY.read_bytes())
    require(
        type(data) is dict
        and set(data)
        == set(INVENTORY)
        | {
            "status",
            "profile",
            "source_commits",
            "wheel_sha256",
            "authorized_fault_boundaries",
        },
        "unexpected or absent environment fields",
    )
    require(
        data["status"] == "BLOCKED_REMOTE_ENVIRONMENT"
        and data["profile"] == "m22-terminal-recovery-cross-host",
        "expected pending M22 profile",
    )
    require(
        data["source_commits"]
        == {
            "kedgeflow": replay["kedgeflow"]["delivery"],
            "kedgespec": replay["kedgespec"],
        }
        and data["wheel_sha256"] == replay["distribution"]["sha256"],
        "source or wheel differs from the reviewed replay",
    )
    faults = data["authorized_fault_boundaries"]
    require(
        type(faults) is dict and set(faults) == set(FAULTS), "invalid fault boundaries"
    )
    missing = []
    for name, fields in INVENTORY.items():
        records(data[name], name, fields)
        if not data[name]:
            missing.append(name)
    hosts = index(data["authorized_hosts"], "host", "authorized_hosts")
    roles = index(data["provider_instances"], "role", "provider_instances")
    require(roles.keys() <= ROLES, "unknown provider role")
    identities = set(
        index(data["provider_instances"], "identity", "provider_instances")
    )
    if roles:
        missing.extend(
            "provider_instances." + role for role in sorted(ROLES - roles.keys())
        )
        require(
            all(r["host"] in hosts for r in roles.values()),
            "instance on unauthorized host",
        )
        if {"peer", "postgres"} <= roles.keys():
            require(
                roles["peer"]["host"] == roles["postgres"]["host"],
                "peer and PostgreSQL must share a host",
            )
        domains = [
            hosts[roles[r]["host"]]["domain"]
            for r in ("control", "consumer", "postgres")
            if r in roles
        ]
        require(
            len(set(domains)) == len(domains),
            "control, consumer and target need separate failure domains",
        )
    for name, field, expected in (
        ("identity_owners", "identity", identities),
        ("trust_roots", "identity", identities),
        ("measured_clock_bounds", "host", set(hosts)),
    ):
        if data[name]:
            require(
                index(data[name], field, name).keys() == expected,
                f"incomplete or unknown {name}",
            )
    databases = index(data["database_owners"], "database", "database_owners")
    writers = index(data["effect_writers"], "identity", "effect_writers")
    require(
        all(w["database"] in databases for w in writers.values()),
        "effect writer without a database owner",
    )
    operators = {
        row["owner"]
        for name in (
            "identity_owners",
            "database_owners",
            "effect_writers",
            "recovery_owners",
        )
        for row in data[name]
    }
    for name in ("independent_target_observers", "acceptance_authorities"):
        require(
            not any(row["owner"] in operators for row in data[name]),
            f"{name} must be independent of operators",
        )
    for category, cases in FAULTS.items():
        rows = faults[category]
        records(rows, category, "case host boundary authorization")
        require(all(r["host"] in hosts for r in rows), "fault on unauthorized host")
        actual = {r["case"] for r in rows}
        require(actual <= cases, f"unknown {category} case")
        missing.extend(f"{category}.{case}" for case in sorted(cases - actual))
    return sorted(missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", type=Path)
    args = parser.parse_args()
    report = {"cross_host": "BLOCKED_REMOTE_ENVIRONMENT", "execution": "NOT_RUN"}
    try:
        raw = args.environment.read_bytes()
        missing = inspect(json.loads(raw, object_pairs_hook=unique))
    except (OSError, ValueError, RecursionError) as error:
        reason = (
            str(error) if type(error) is ValueError else "cannot read environment JSON"
        )
        print(json.dumps(dict(report, status="INVALID_INPUT", reason=reason)))
        return 1
    print(
        json.dumps(
            dict(
                report,
                status="INCOMPLETE" if missing else "REVIEW_REQUIRED",
                missing=missing,
                environment_sha256=hashlib.sha256(raw).hexdigest(),
            ),
            indent=2,
        )
    )
    return 3 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
