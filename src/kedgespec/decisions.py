"""ACaC decision exchange. Transport acceptance confers no execution authority."""

from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .case import load_case
from .evaluation import evaluate
from .nir import load_governance
from .serialization import (
    ValidationError,
    canonical_json,
    check_json,
    digest,
    read_document,
    validator,
)

PROTOCOL = "acac-decisions/1"
PROFILE = "kedgespec/reference-snapshot/1"
OP_DOMAIN = "kedgespec/advisory-operation/1"
MANDATORY_DOMAIN = "kedgespec/nir-mandatory-declaration/1"
RECORDS = (
    "governance_identity",
    "governed_operation",
    "provider_capabilities",
    "provider_qualification",
    "reservation_reference",
    "normative_judgment",
)
RESULT_TYPES = {
    "feasibility": "snapshot_feasibility",
    "preference": "preference",
    "requirements": "execution_requirements",
    "authorize": "independent_authorization",
}
NATIVE_TYPES = {
    "feasibility": "feasibility",
    "preference": "preference",
    "requirements": "execution_requirements",
}


def validate(kind: str, record: dict) -> None:
    check_json(record)
    compiled = validator("normative-decisions")
    fragment = {"$defs": compiled.schema["$defs"], "$ref": f"#/$defs/{kind}"}
    error = next(compiled.evolve(schema=fragment).iter_errors(record), None)
    if error is not None:
        raise ValidationError(f"invalid {kind}: {error.json_path}: {error.message}")


def governance_identity(unit: str, document: dict) -> dict:
    mandatory = {
        key: value
        for key, value in document.items()
        if key not in {"revision", "tenets"}
    }
    return {
        "unit": unit,
        "source_revision": document["revision"],
        "mandatory": {"domain": MANDATORY_DOMAIN, "value": digest(mandatory)},
    }


def bound_operation(**operation) -> dict:
    return {**operation, "binding": {"domain": OP_DOMAIN, "value": digest(operation)}}


def evidence_context(snapshot: dict, alternative: dict | None = None) -> str:
    return digest([snapshot] if alternative is None else [snapshot, alternative])


def request_binding(request: dict) -> dict:
    operation = request["operation"]
    binding = {
        "context": request["context"],
        "operation": operation["binding"],
        "descriptor": operation["descriptor"],
    }
    if "alternative" in request:
        alternative = request["alternative"]
        binding.update(
            alternative=alternative["binding"],
            alternative_descriptor=alternative["descriptor"],
        )
    return binding


def judgment_digest(judgment: dict) -> str:
    return digest({key: value for key, value in judgment.items() if key != "id"})


def validate_response(request: dict, response: dict) -> None:
    """Check the receiver's expected request before considering any trust policy."""
    validate("request", request)
    validate("response", response)
    if (response["id"], response["method"]) != (request["id"], request["method"]):
        raise ValidationError("response correlation differs from the request")
    if "binding" in response and (
        "operation" not in request or response["binding"] != request_binding(request)
    ):
        raise ValidationError("response binding differs from the request")
    if response["status"] != "OK":
        return
    if request["method"] == "compatibility" and (
        response["context"] != request["context"]
        or response["other"] != request["other"]
    ):
        raise ValidationError("compatibility response refers to a different context")
    if "judgment" not in response:
        return
    judgment = response["judgment"]
    if judgment["binding"] != response["binding"]:
        raise ValidationError("judgment binding differs from the response")
    if judgment["id"] != judgment_digest(judgment):
        raise ValidationError("judgment content differs from its digest")
    expected = RESULT_TYPES.get(request["method"])
    if expected is not None and judgment["type"] != expected:
        raise ValidationError("judgment type differs from the requested modality")
    if request["method"] == "explain" and judgment["id"] != request["judgment_id"]:
        raise ValidationError("explanation refers to a different judgment")
    if request["method"] == "revalidate" and (
        judgment["type"] != "revalidation"
        or request["judgment_id"] not in judgment["provenance"]
    ):
        raise ValidationError("revalidation refers to a different judgment")


@dataclass(frozen=True)
class TrustPolicy:
    """Host-owned checks. Trusted callbacks come from enrolled local policy."""

    authenticate: Callable[[dict], bool]
    authorize_scope_and_type: Callable[[dict], bool]
    verify_evidence: Callable[[dict], bool]
    fresh: Callable[[dict], bool]
    disclosure_allowed: Callable[[dict], bool]
    consume_once: Callable[[dict], bool]

    def verify(
        self, judgment: dict, *, expected_binding: dict, expected_type: str
    ) -> bool:
        validate("normative_judgment", judgment)
        return (
            expected_type in {"independent_authorization", "effect_admission"}
            and judgment["type"] == expected_type
            and judgment["verdict"] in {"AUTHORIZED_AT_DECISION_TIME", "ADMITTED"}
            and judgment["assurance"] in {"PROVIDER_EVALUATED", "PROVIDER_RECORD"}
            and judgment["id"] == judgment_digest(judgment)
            and judgment["binding"] == expected_binding
            and expected_binding["context"]["authority_epoch"] is not None
            and self.authenticate(judgment)
            and self.authorize_scope_and_type(judgment)
            and self.verify_evidence(judgment)
            and self.fresh(judgment)
            and self.disclosure_allowed(judgment)
            and self.consume_once(judgment)
        )


def _case_input(operation: dict) -> dict:
    return {
        "principal": operation["principal"],
        "type": operation["descriptor"]["name"],
        "resource": operation["resource"],
        "scope": operation["scope"],
    }


class SnapshotService:
    """Local advisory process. A deployment has to enroll its own gateway and effect provider."""

    def __init__(self, document: dict, *, unit: str, descriptors: list[dict]):
        self.spec = load_governance(document)
        self.identity = governance_identity(unit, document)
        self.descriptors = deepcopy(descriptors)
        self.history: OrderedDict[str, dict] = OrderedDict()

    @property
    def context(self) -> dict:
        return {
            "governance": self.identity,
            "provider_profile": PROFILE,
            "authority_epoch": None,
            "evidence_context": digest([]),
        }

    def capabilities(self) -> dict:
        return {
            "provider": PROFILE,
            "protocols": [PROTOCOL],
            "specification_profiles": ["acac-spec/0.8-draft"],
            "features": [
                "compatibility",
                "feasibility",
                "preference",
                "requirements",
                "explain",
                "revalidate",
            ],
            "action_descriptors": self.descriptors,
            "input_restrictions": [
                "Host-configured descriptors and attributed NIR snapshots."
            ],
            "assumptions": ["World-state claims are supplied by the caller."],
            "protection_boundary": "None. Advisory only.",
            "state_and_failure_model": "Bounded process-local history. A restart discards explanations.",
            "qualification": [
                {
                    "profile": PROFILE,
                    "status": "TESTED",
                    "scope": "Local advisory exchange",
                    "evidence": ["tests/test_normative_decisions.py"],
                    "limitations": ["No authority or effect qualification."],
                }
            ],
            "known_unsupported": [
                "authorize",
                "reservation",
                "effect_admission",
                "effect_outcome",
                "obligation_monitor",
            ],
        }

    def handle(self, request: dict) -> dict:
        raw = request if isinstance(request, dict) else {}
        identifier = raw.get("id")
        method = raw.get("method")
        base = {
            "protocol": PROTOCOL,
            "id": identifier if isinstance(identifier, str) and identifier else None,
            "method": method if isinstance(method, str) and method else "unknown",
        }

        def error(status: str, detail: str) -> dict:
            return {**base, "status": status, "detail": detail, "protocols": [PROTOCOL]}

        if raw.get("protocol") != PROTOCOL:
            return error("UNSUPPORTED", "Unsupported decision protocol.")
        try:
            validate("request", request)
            if method == "discover":
                if PROTOCOL not in request["offers"]:
                    return error(
                        "UNSUPPORTED", "No mutually supported decision protocol."
                    )
                return deepcopy(
                    {
                        **base,
                        "status": "OK",
                        "capabilities": self.capabilities(),
                        "context": self.context,
                    }
                )
            context = request["context"]
            if (
                context["provider_profile"] != PROFILE
                or context["authority_epoch"] is not None
            ):
                return error(
                    "UNSUPPORTED",
                    "This provider supports the advisory profile and no authority epoch.",
                )
            if method == "compatibility":
                compatible = all(
                    entry["unit"] == self.identity["unit"]
                    and entry["mandatory"] == self.identity["mandatory"]
                    for entry in (context["governance"], request["other"])
                )
                return {
                    **base,
                    "status": "OK",
                    "context": context,
                    "other": request["other"],
                    "compatibility": "SAME_MANDATORY_IDENTITY"
                    if compatible
                    else "UNKNOWN",
                }
            if context["governance"] != self.identity:
                return error(
                    "CONTEXT_CHANGED", "Source revision or mandatory identity differs."
                )
            if method == "authorize":
                return error(
                    "UNSUPPORTED", "Enroll an independent gateway for authorization."
                )
            binding = request_binding(request)
            operation = request["operation"]
            alternative = request.get("alternative")
            for selected in filter(None, (operation, alternative)):
                expected = bound_operation(
                    **{k: v for k, v in selected.items() if k != "binding"}
                )
                if selected["descriptor"] not in self.descriptors:
                    return error("UNSUPPORTED", "Action descriptor is unavailable.")
                if expected["binding"] != selected["binding"]:
                    raise ValidationError("operation content differs from its digest")
            if method == "explain":
                prior = self.history.get(request["judgment_id"])
                if prior is None or prior["binding"] != binding:
                    return error("NOT_FOUND", "No judgment for this binding.")
                judgment = deepcopy(prior)
            else:
                snapshot = request["snapshot"]
                other_snapshot = request.get("alternative_snapshot")
                if context["evidence_context"] != evidence_context(
                    snapshot, other_snapshot
                ):
                    raise ValidationError("evidence differs from its context digest")
                body = {"action": _case_input(operation), "snapshot": snapshot}
                if alternative is not None:
                    body = {
                        "version": "0.2",
                        **body,
                        "alternative": {"action": _case_input(alternative)},
                    }
                    if other_snapshot != snapshot:
                        body["alternative"]["snapshot"] = other_snapshot
                case = load_case(body)
                if method == "revalidate":
                    prior = self.history.get(request["judgment_id"])
                    if (
                        prior is None
                        or prior["binding"]["operation"] != binding["operation"]
                    ):
                        return error(
                            "NOT_FOUND", "No prior judgment for this operation."
                        )
                    details = {
                        "type": "revalidation",
                        "verdict": "REVALIDATION_REQUIRED",
                        "provenance": [prior["id"]],
                        "temporal": {
                            "kind": "decision",
                            "as_of": datetime.now(UTC).isoformat(),
                        },
                        "rule_references": [],
                        "evidence_references": [],
                        "requirements": [],
                        "summary": "Recompute the relevant decisions at the receiving authority.",
                    }
                else:
                    native = next(
                        item
                        for item in evaluate(self.spec, case)
                        if item.type == NATIVE_TYPES[method]
                    ).to_dict()
                    native = json.loads(canonical_json(native))
                    details = {
                        "type": RESULT_TYPES[method],
                        "verdict": native["verdict"],
                        "temporal": native["temporal_scope"],
                        "rule_references": native["rule_references"],
                        "evidence_references": native["evidence_references"],
                        "requirements": native["outstanding_requirements"],
                        "provenance": [native["id"], *native["dependencies"]],
                        "summary": native["justification"]["summary"],
                    }
                judgment = {
                    **details,
                    "binding": binding,
                    "issuer": PROFILE,
                    "assurance": "ADVISORY",
                }
                judgment["id"] = judgment_digest(judgment)
                self.history[judgment["id"]] = deepcopy(judgment)
                if len(self.history) > 256:
                    self.history.popitem(last=False)
            return {**base, "status": "OK", "binding": binding, "judgment": judgment}
        except ValidationError:
            return error(
                "INVALID_REQUEST", "Request fields or their bindings are invalid."
            )


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--unit", required=True)
    parser.add_argument("--descriptor", required=True, metavar="NAME@VERSION")
    args = parser.parse_args()
    name, separator, version = args.descriptor.partition("@")
    if not separator or not name or not version:
        parser.error("descriptor must be NAME@VERSION")
    service = SnapshotService(
        read_document(args.spec),
        unit=args.unit,
        descriptors=[{"name": name, "version": version}],
    )
    for line in sys.stdin:
        try:
            request = json.loads(line, object_pairs_hook=_unique_fields)
        except ValueError:
            request = {"protocol": PROTOCOL}
        print(canonical_json(service.handle(request)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
