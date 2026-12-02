"""Explicitly install a trusted native snapshot provider and qualify bounded cases."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

from kedgespec.adapters.opa import NativeOPA, qualify
from kedgespec.case import load_case
from kedgespec.language import resolve
from kedgespec.serialization import ValidationError

FIXTURE = Path(__file__).resolve().parents[1] / "brownfield-adoption" / "intended.yaml"


class ExampleProvider(NativeOPA):
    """Register a distinct projection provider with explicit trust and assumptions."""

    manifest = replace(
        NativeOPA.manifest,
        id="example-native-opa",
        trust=(
            "operator supplies the pinned OPA executable",
            "fixture inputs are snapshot observations",
        ),
    )


def proposal(*, principal="sre-agent", action="restart_instance", unhealthy=True):
    return load_case(
        {
            "version": "0.2",
            "action": {
                "principal": principal,
                "type": action,
                "resource": "instance-42",
                "scope": "production",
            },
            "snapshot": {
                "id": "provider-scaffold",
                "at": "2026-12-01T12:00:00Z",
                "observations": []
                if unhealthy is None
                else [
                    {"id": "health", "fact": "unhealthy", "value": unhealthy},
                ],
            },
        }
    ).proposal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary", type=Path, required=True, help="explicitly installed OPA 1.23.0"
    )
    options = parser.parse_args()
    try:
        provider = ExampleProvider(options.binary)
        source = resolve(FIXTURE).document
        report = qualify(
            provider,
            source,
            {
                "default_deny": proposal(action="unlisted"),
                "prohibition": proposal(action="delete_customer_data"),
                "selector": proposal(principal="other"),
                "predicate": proposal(),
                "missing_evidence": proposal(unhealthy=None),
            },
        )
        projection = provider.prepare(provider.compile(source))
        report["projection"] = projection.identity
        report["example_decision"] = provider.authorize(projection, proposal(), source)
        report["supported_action_examples"] = [
            "restart_instance",
            "failover_zone",
            "delete_customer_data",
        ]
    except ValidationError as exc:
        print(json.dumps({"status": "UNQUALIFIED", "detail": str(exc)}, indent=2))
        return 3
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "QUALIFIED_FOR_TESTED_PROFILE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
