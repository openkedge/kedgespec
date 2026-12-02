"""Exercise the native evaluator, obligation automaton and witness APIs."""

import json
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.case import Case, Proposal, Snapshot
from kedgespec.compiler.coverage import (
    ProviderCapabilityContract,
    StaticClauseSpec,
    check_static_coverage,
)
from kedgespec.evaluation import evaluate
from kedgespec.evidence import inspect_snapshot
from kedgespec.execution.witnesses import (
    SQLiteSingleUseEvidenceStore,
    TrustedWitnessVerifier,
    UntrustedWitnessClaim,
    WitnessVerificationError,
    admit_verified_witnesses,
)
from kedgespec.judgments import JudgmentType, Verdict
from kedgespec.nir import Action
from kedgespec.obligations import ObligationAutomaton
from kedgespec.preferences import choose

# Reuse the legacy snapshot translator without changing its protocol entry point.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kedgespec_adapter import NOW, evaluate_snapshot, governance


def preference(data):
    rules = [
        {"id": "mandate", "modality": "MAY", "actions": data["allowed"]},
        *(
            {"id": f"tenet-{i}", "modality": "SHOULD", "prefer": left, "over": right}
            for i, (left, right) in enumerate(data["edges"])
        ),
    ]
    spec = governance({"rules": rules, "facts": []})
    eligible = {}
    for name in data["actions"]:
        p = Proposal(
            Action(principal="operator", type=name, scope="fleet", resource="target"),
            Snapshot(name, NOW, ()),
        )
        decision = next(
            j
            for j in evaluate(spec, Case(p, version="0.2"))
            if j.type is JudgmentType.AUTHORIZATION
        )
        if decision.verdict is Verdict.AUTHORIZED:
            eligible[name] = p, inspect_snapshot(spec, p.snapshot, p.action)
    selected = choose(spec, eligible)
    return {
        "eligible": list(selected.admissible),
        "choice": list(selected.choice_set),
        "components": sorted(map(list, selected.sccs)),
    }


def coverage(data):
    cap = data["capability"]
    clause = StaticClauseSpec(
        "c",
        "m",
        "predicate",
        "bounded",
        allowed_preservation_classes=("immutable_operation_binding",),
    )
    provider = ProviderCapabilityContract(
        provider_id="fixture",
        provider_version="1",
        supported_fragments=frozenset({cap["fragment"]}),
        qualification_status=cap["assurance"],
        qualified_profiles=frozenset({"bounded"}),
        supported_preservation_classes=frozenset({"immutable_operation_binding"}),
        supported_boundaries=frozenset({cap["boundary"]}),
    )
    result = check_static_coverage([clause], [provider])
    return {
        "outcome": result.outcome,
        "deployment_ready": result.outcome == "COMPATIBLE_AND_QUALIFIED",
    }


def obligations(data):
    service = ObligationAutomaton()

    def at(seconds):
        return NOW + timedelta(seconds=seconds)

    for event in data["events"]:
        kind = event["event"]
        if kind == "commit":
            service.effect_committed(
                trigger_effect_id=event["effect"],
                rule_id=event["rule"],
                responsible="fixture",
                required_outcome="verified",
                t_commit=at(event["at"]),
                deadline_sec=event["due"],
                t_assess=at(event["at"]),
                evidence_delivery_deadline_sec=event["delivery_due"],
            )
        elif kind == "tick":
            service.clock_tick(at(event["at"]))
        elif kind == "receipt":
            service.fulfillment_received(
                trigger_effect_id=event["effect"],
                rule_id=event["rule"],
                evidence_id="fixture-receipt",
                subject="fixture",
                outcome="verified",
                t_occ=at(event["occurrence"]),
                t_issue=at(event["issue"]),
                t_ingest=at(event["ingest"]),
            )
        elif kind != "proposal":
            raise ValueError("unsupported duty event")
    result = {"duties": len(service.duties)}
    if service.duties:
        item = next(iter(service.duties.values()))
        result.update(
            fulfillment=item.fulfillment_status,
            delivery=item.evidence_delivery_status,
            overdue=item.overdue_alert_recorded,
        )
    return result


def trust(data):
    kind = data["condition"]
    trusted = frozenset({"test-issuer"})
    verifier = TrustedWitnessVerifier({"test-issuer": b"fixture-only-test-key"})
    claim = UntrustedWitnessClaim(
        clause_id="clause",
        rule_id="permit",
        mandatory_semantic_id="mandatory-1",
        action_descriptor_id="descriptor",
        operation_content_digest="fixture-content",
        unique_operation_id="operation",
        idempotency_scope="scope",
        resource_id="target",
        resource_incarnation="incarnation",
        principal="operator",
        provider_id="fixture",
        provider_version="1",
        authority_epoch=4,
        evidence_id="evidence",
        trusted_issuer="test-issuer",
        preservation_class="revocable_authority",
        consistency_boundary="test-boundary",
        t_eval=NOW,
        fenced_epoch_at_commit=4,
    )
    if kind == "expired":
        claim = replace(
            claim,
            preservation_class="non_revocable_lease",
            lease_non_revocable_contract=True,
            t_valid_until=NOW,
        )
    if kind == "unfavorable":
        claim = replace(claim, claimed_verdict="UNFAVORABLE")
    replay = kind == "single-use-replay"
    if replay:
        claim = replace(
            claim, evidence_reusability="SINGLE_USE", single_use_protected_fencing=True
        )
    signature = verifier.sign_claim(claim)
    if kind == "issuer":
        claim = replace(claim, trusted_issuer="unenrolled")
    try:
        verified = verifier.verify(
            claim,
            "invalid" if kind == "signature" else signature,
            trusted_issuers=trusted,
        )
    except WitnessVerificationError:
        return {"admissions": [False]}
    if kind == "self-asserted":
        verified = replace(verified, _seal=None)
    with TemporaryDirectory() as directory:
        store = (
            SQLiteSingleUseEvidenceStore(Path(directory) / "witness.sqlite")
            if replay
            else None
        )

        def admit():
            return admit_verified_witnesses(
                {"clause": "permit"},
                [verified],
                commit_op_id="other" if kind == "operation" else "operation",
                commit_action_descriptor_id="descriptor",
                commit_content_digest="fixture-content",
                commit_idempotency_scope="scope",
                commit_principal="operator",
                commit_delegated_authority_id="M1",
                commit_resource_id="target",
                commit_resource_incarnation="other"
                if kind == "incarnation"
                else "incarnation",
                commit_mandatory_semantic_id="other"
                if kind == "governance"
                else "mandatory-1",
                commit_authority_epoch=5 if kind == "epoch" else 4,
                commit_boundary="test-boundary",
                t_eff=NOW + timedelta(seconds=1),
                trusted_issuers=trusted,
                qualified_providers={}
                if kind == "no-verifier"
                else {("fixture", "1"): frozenset({"clause"})},
                single_use_store=store,
                require_durable_single_use=replay,
            ).admitted

        return {"admissions": [admit(), admit()] if replay else [admit()]}


def main():
    request = json.load(sys.stdin)
    reply = {"protocol": request.get("protocol"), "id": request.get("id")}
    adapters = {
        ("CORE", "snapshot"): evaluate_snapshot,
        ("CORE", "choice"): preference,
        ("PROJECTION", "coverage"): coverage,
        ("OBLIGATION-MODEL", "obligations"): obligations,
        ("TRUST", "trust"): trust,
    }
    key = request.get("profile"), request.get("input", {}).get("scenario")
    if request.get("protocol") == "acac-conformance/2" and key in adapters:
        reply.update(status="OK", observed=adapters[key](request["input"]))
    else:
        reply.update(
            status="UNSUPPORTED",
            reason="adapter does not implement this profile and scenario",
        )
    print(json.dumps(reply))


if __name__ == "__main__":
    main()
