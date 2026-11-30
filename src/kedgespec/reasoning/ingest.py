"""Verify existing record identities and project their attributable public grounds."""

from __future__ import annotations

from ..execution.profiles import identity as portable_identity
from ..lifecycle import records as lifecycle
from ..serialization import ValidationError, digest, validate_structure
from . import execution
from .ledger import Ledger, View, Writer, make_record, support

EXECUTION = {
    "OPERATION_PROPOSED": "alternative_considered",
    "EVIDENCE_REQUESTED": "requirement_outstanding",
    "EVIDENCE_AUTHENTICATED": "evidence_authenticated",
    "EVIDENCE_REJECTED": "evidence_rejected",
    "OPERATION_BOUND": "operation_binding",
    "AUTHORITY_STALE": "authority_revoked",
    "MANDATORY_AUTHORIZATION_EVALUATED": "authorization",
    "EXECUTION_REQUIREMENT_SATISFIED": "requirement_satisfied",
    "EXECUTION_REQUIREMENT_UNRESOLVED": "requirement_outstanding",
    "ADMISSION_PERMITTED": "admission",
    "ADMISSION_REJECTED": "admission",
    "EFFECT_COMMITTED": "effect_outcome",
    "EFFECT_REJECTED": "effect_outcome",
    "EFFECT_OUTCOME_UNKNOWN": "effect_outcome",
    "EFFECT_RECONCILED": "effect_outcome",
    "DEPENDENCIES_REVALIDATED": "revalidation",
}
LIFECYCLE = {
    "PLAN_CREATED": "governance_plan",
    "PLAN_APPROVED": "approval",
    "PROVIDER_VERIFIED": "adoption",
    "DEPLOYMENT_VERIFIED": "governance_verification",
    "DRIFT_DETECTED": "drift",
    "PROPOSAL_REVALIDATED": "revalidation",
}


def _require_operation(native: str | None, subject: dict) -> None:
    if native is not None and native != subject.get("operation"):
        raise ValidationError(
            "native record does not bind the declared reasoning operation"
        )


def project(
    raw: dict,
    writer: Writer,
    *,
    subject: dict,
    governance: dict,
    owner: str,
    disclosure: str = "RESTRICTED",
    support_sets: tuple = (),
) -> dict:
    """Store qualified metadata and stable source IDs while evidence remains provider-owned."""
    version = raw["version"]
    kind = raw.get("kind") or ""
    governance_ref = raw.get("governance") or governance
    if (
        governance_ref.get("digest", governance_ref.get("source_digest"))
        != governance["digest"]
        or governance_ref["revision"] != governance["revision"]
    ):
        raise ValidationError("reasoning governance differs from the source record")
    temporal = raw.get("valid_until")
    contract = raw.get("contract")
    reservation = None
    reason = None
    publisher = raw["issuer"]
    if isinstance(publisher, dict):
        publisher = publisher["id"]
    if publisher != writer.issuer:
        raise ValidationError("the writer does not identify the native source issuer")
    if kind == "execution_judgment":
        execution.verify_record(raw)
        _require_operation(raw["operation"]["digest"], subject)
        if subject.get("operation_id") not in (None, raw["operation"]["id"]):
            raise ValidationError(
                "native operation identity differs from the reasoning subject"
            )
        claim = EXECUTION[raw["event"]]
        verdict = {
            "EFFECT_COMMITTED": "COMMITTED",
            "EFFECT_OUTCOME_UNKNOWN": "UNKNOWN",
            "ADMISSION_PERMITTED": "ADMITTED",
            "ADMISSION_REJECTED": "REFUSED",
        }.get(raw["event"], raw["event"])
        assurance = {
            "LOCAL_EFFECT_RECEIPT": "QUALIFIED_EFFECT_RECEIPT",
            "AUTHENTICATED_EVIDENCE": "AUTHENTICATED_EVIDENCE",
            "NATIVE_PROVIDER": "NATIVE_PROVIDER",
            "LOCAL_ADMISSION": "OBSERVED_LOCAL_TRANSACTION",
        }.get(raw["assurance"], raw["assurance"])
        reason = raw["explanation"].get("code")
        source_domain = "kedgespec/execution-judgment/v0.4"
        rules, evidence = raw["rules"], raw["evidence"]
        stamp, plane = raw["at"], raw["plane"]
        if not support_sets and raw["typed_dependencies"]:
            support_sets = (
                tuple(
                    support(
                        {
                            "target_state_version": "resource_version",
                            "operation_binding": "policy",
                            "admission_decision": "policy",
                        }.get(dep["kind"], dep["kind"]),
                        dep["key"],
                        dep["value"],
                        dep["expires_at"],
                    )
                    for dep in raw["typed_dependencies"]
                ),
            )
    elif kind == "lifecycle_record":
        lifecycle.verify_record(raw)
        claim, verdict = (
            LIFECYCLE.get(raw["event"], "governance_verification"),
            raw["event"],
        )
        assurance = "HISTORICAL_RECORD"
        source_domain = "kedgespec/lifecycle-record/v0.3"
        rules, evidence = (), raw["evidence"]
        stamp, plane = raw["at"], "lifecycle"
    elif version == "0.6":
        body = {key: value for key, value in raw.items() if key != "id"}
        if raw["id"] != digest(
            {"domain": "kedgespec/aggregate-judgment/v0.6", "body": body}
        ):
            raise ValidationError("aggregate judgment content identity differs")
        _require_operation(
            raw.get("operation") or raw.get("definition", {}).get("operation"), subject
        )
        claim = "duty" if kind.startswith(("DUTY_", "ESCALATION_")) else "reservation"
        if kind == "RECOVERY_VERIFIED":
            claim = "evidence_authenticated"
        verdict = {
            "DUTY_CREATED": "PENDING",
            "DUTY_SATISFIED": "SATISFIED",
            "DUTY_DEADLINE_MISSED": "VIOLATED",
        }.get(kind, kind)
        assurance = "OBSERVED_LOCAL_TRANSACTION"
        source_domain = "kedgespec/aggregate-judgment/v0.6"
        reservation = raw.get("reservation")
        reason = raw.get("code") or (
            "CAPACITY_EXHAUSTED" if kind == "RESERVATION_REFUSED" else None
        )
        rules = (
            (raw["definition"]["rule"],)
            if raw.get("definition", {}).get("rule")
            else ()
        )
        evidence = (raw["evidence"],) if isinstance(raw.get("evidence"), str) else ()
        stamp, plane = raw["at"], "execution"
    else:
        validate_structure("judgment", raw, version)
        if raw["id"] != digest({k: value for k, value in raw.items() if k != "id"}):
            raise ValidationError("reference judgment content identity differs")
        recorded_action = raw["subject"].get("action")
        if recorded_action and any(
            recorded_action[field] != subject.get(semantic)
            for field, semantic in (
                ("scope", "scope"),
                ("resource", "resource"),
                ("type", "action"),
                ("principal", "principal"),
            )
        ):
            raise ValidationError(
                "snapshot judgment does not apply to the proposed reasoning subject"
            )
        claim = {
            "evidence_validity": "evidence_authenticated"
            if raw["verdict"] == "VALID_EVIDENCE"
            else "evidence_rejected",
            "execution_requirements": "requirement_outstanding",
            "agent_rationale": "candidate_selected",
            "obligation": "duty",
        }.get(raw["type"], raw["type"])
        verdict = raw["verdict"]
        assurance = {
            "PROVIDER_EVALUATED": "NATIVE_PROVIDER",
            "PROVIDER_REPORTED": "UNRESOLVED",
        }.get(raw["assurance"], raw["assurance"])
        # Snapshot evidence validity checks consistency, not witness authentication.
        if raw["type"] == "evidence_validity" and verdict == "VALID_EVIDENCE":
            claim = "observation"
        source_domain = f"kedgespec/judgment/v{version}"
        rules = raw["rule_references"]
        evidence = tuple(
            row.get("digest") or row["id"] for row in raw["evidence_references"]
        )
        stamp, plane = raw["temporal_scope"]["as_of"], raw.get("plane", "reference")
        if verdict == "INVALID_EVIDENCE":
            reason = "INVALID_EVIDENCE"
        elif verdict == "UNDETERMINED":
            reason = "MISSING_EVIDENCE"
        codes = {row["code"] for row in raw["justification"]["diagnostics"]}
        if {"NO_APPLICABLE_MANDATE", "NO_MANDATE", "MANDATE_ABSENT"} & codes:
            reason = "MISSING_MANDATE"
        if verdict == "NOT_AUTHORIZED" and "HARD_VIOLATION" not in codes:
            reason = "MISSING_MANDATE"
        if {"PROHIBITION_MATCHED", "EXPLICIT_PROHIBITION", "HARD_VIOLATION"} & codes:
            reason = "EXPLICIT_PROHIBITION"
    if assurance not in {
        "AGENT_REPORTED",
        "FORMAL_REFERENCE",
        "NATIVE_PROVIDER",
        "QUALIFIED_EFFECT_RECEIPT",
        "AUTHENTICATED_EVIDENCE",
        "OBSERVED_LOCAL_TRANSACTION",
        "HISTORICAL_RECORD",
    }:
        assurance = "UNRESOLVED"
    return make_record(
        claim=claim,
        verdict=verdict,
        issuer=publisher,
        tenant=writer.tenant,
        owner=owner,
        subject=subject,
        governance=governance,
        at=stamp,
        plane=plane,
        assurance=assurance,
        summary=f"{claim.replace('_', ' ').capitalize()} recorded by {publisher}.",
        coverage="COMPLETE" if support_sets else "PARTIAL",
        support_sets=support_sets,
        disclosure=disclosure,
        reason=reason,
        rules=tuple(rules),
        evidence=tuple(evidence),
        requirements=tuple(
            row["id"] for row in raw.get("outstanding_requirements", ())
        ),
        source={"domain": source_domain, "id": raw["id"]},
        valid_until=temporal,
        provider=publisher if writer.role in {"provider", "verifier"} else None,
        contract=contract,
        reservation=reservation,
    )


def index_verified_lineage(
    ledger: Ledger,
    graph: dict,
    writer: Writer,
    *,
    subject: dict,
    unit: str,
    at: str,
    owner: str,
    disclosure: str = "RESTRICTED",
) -> list[str]:
    """Index output of the native verifier through an authorized verifier process."""
    body = {key: value for key, value in graph.items() if key != "id"}
    if (
        graph["id"] != portable_identity("external-judgment-graph", body)
        or writer.role != "verifier"
    ):
        raise ValidationError(
            "external lineage requires a verified graph and enrolled verifier"
        )
    _require_operation(graph["operation"], subject)
    judgment_map = {
        "external_proposal": "operation_binding",
        "registered_descriptor": "operation_binding",
        "external_evidence_manifest": "evidence_authenticated",
        "claimed": "operation_binding",
        "dispatch_authorized": "admission",
        "external_authenticated_evidence": "evidence_authenticated",
        "external_admission": "admission",
        "external_grant": "authority_grant",
        "external_outcome_receipt": "effect_outcome",
        "target_outcome_observation": "observation",
        "historical_lineage_verification": "revalidation",
    }
    indexed = {}
    for item in graph["judgments"]:
        if item["kind"] not in judgment_map:
            continue
        record = make_record(
            claim=judgment_map[item["kind"]],
            verdict=item["kind"].upper(),
            issuer=writer.issuer,
            tenant=writer.tenant,
            owner=owner,
            subject=subject,
            governance={"unit": unit, **graph["governance"]},
            at=at,
            plane="external",
            assurance="VERIFIED_DERIVATION",
            summary="Correlated by the pinned native historical verifier. See the original lineage for its assurance gaps.",
            disclosure=disclosure,
            source={"domain": f"kedgeflow/{item['kind']}", "id": item["native_id"]},
            rules=tuple(graph["source_rules"]),
            contract=graph["contract"],
            provider=item["issuer"],
            evidence=(graph["retained_bundle"],),
        )
        ledger.append(record, writer)
        indexed[item["id"]] = record["id"]
    view = View(
        writer.tenant, writer.issuer, frozenset({subject["scope"]}), privileged=True
    )
    for item in graph["judgments"]:
        if item["id"] in indexed:
            for predecessor in item["dependencies"]:
                if predecessor in indexed:
                    ledger.link(
                        indexed[item["id"]], indexed[predecessor], "DERIVED_FROM", view
                    )
    return list(indexed.values())
