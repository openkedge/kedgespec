"""Run data-only assertions. Native cases share one isolated, disposable writer."""

from datetime import timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory

from .case import load_case
from .compiler.pipeline import compile_governance
from .evaluation import evaluate
from .execution.admission import LocalRestart
from .execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from .execution.operations import restart
from .language import resolve
from .lifecycle.apply import apply
from .lifecycle.approval import LocalApproval
from .lifecycle.plan import create
from .lifecycle.workspace import Workspace, initialize, write_json
from .nir import load_governance
from .serialization import ValidationError, read_document, validate_structure


class DisposableRestart:
    def __init__(self, root, unit, source, providers, execution):
        work = initialize(root, unit=unit, execution=True)
        for name, doc in (
            ("source", source),
            ("providers", providers),
            ("execution", execution),
        ):
            write_json(work.path(name), doc)
        targets = {row["adapter"]: row["id"] for row in providers["providers"]}
        write_json(root / "workspace.yaml", {**work.config, "targets": targets})
        work = Workspace.load(root)
        plan = create(work)
        LocalApproval().approve(work, plan, plan["id"])
        if apply(work, plan)["status"] != "DEPLOYED":
            raise ValidationError("could not deploy the disposable restart profile")
        self.issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
        self.runtime = LocalRestart(work, HmacEvidenceVerifier({"health": self.issuer}))
        self.credentials = {}
        self.resources = set()

    def run(self, proposal, index, mode):
        action = proposal.action
        actor, resource = action["principal"], action["resource"]
        workload = f"spiffe://test/{actor}"
        if actor not in self.credentials:
            self.credentials[actor] = token_bytes(32)
            self.runtime.target.enroll(actor, workload, self.credentials[actor])
        if resource not in self.resources:
            self.runtime.target.create(resource, "test")
            self.resources.add(resource)
        credential = self.credentials[actor]
        op = restart(
            self.runtime.current_contract(),
            id=f"test-{index}",
            principal=actor,
            workload=workload,
            resource=resource,
            incarnation="test",
            state_version=self.runtime.target.resource(resource)["version"],
            scope=action["scope"],
        )
        binding = self.runtime.prepare(op, credential)["binding"]
        hold = self.runtime.reserve(op, binding, credential)
        result = {"reservation": hold.get("code", hold["status"])}
        if mode == "execute" and hold["status"] == "RESERVED":
            now = self.runtime.clock.now()
            evidence = tuple(
                attest(
                    op,
                    "health",
                    self.issuer,
                    value=row.value,
                    observed_at=now,
                    expires_at=now + timedelta(minutes=1),
                )
                for row in proposal.snapshot.observations
                if row.fact == "instance_unhealthy" and row.resource in (None, resource)
            )
            response = self.runtime.execute(op, binding, credential, evidence)
            result["effect"] = response.get("code", response["status"])
            with self.runtime.target.transaction() as db:
                result["duties"] = [
                    row[0]
                    for row in db.execute(
                        "SELECT state FROM duty WHERE operation_id=? ORDER BY id",
                        (op.id,),
                    )
                ]
        return result


def run_suite(
    source, suite, *, providers=None, execution=None, unit=None, profile="offline"
):
    suite = read_document(suite)
    validate_structure("policy-tests", suite)
    provider_doc = read_document(providers) if providers else None
    execution_doc = read_document(execution) if execution else None
    resolved = resolve(source, providers=provider_doc, execution=execution_doc)
    if resolved.lock:
        if unit and unit != resolved.lock["unit"]:
            raise ValidationError("test unit differs from the declaration")
        unit = resolved.lock["unit"]
    if execution and not providers:
        raise ValidationError("--execution requires --providers")
    compiled = None
    if provider_doc is not None:
        compiled = compile_governance(
            resolved.document, provider_doc, execution=execution_doc, unit=unit
        )
    spec = compiled.spec if compiled else load_governance(resolved.document)
    cases = []
    names = set()
    for test in suite["tests"]:
        if test["name"] in names:
            raise ValidationError("duplicate test name")
        names.add(test["name"])
        case = load_case(test["case"])
        if "native" in test:
            if (
                profile != "disposable-restart"
                or not compiled
                or not compiled.effect_ready
            ):
                raise ValidationError(
                    "native tests require --profile disposable-restart and a compatible execution configuration"
                )
            if (
                not case.proposal
                or case.proposal.action["type"] != "restart_instance"
                or not spec.budgets
            ):
                raise ValidationError(
                    "native tests require an aggregate restart proposal"
                )
        cases.append((test, case))

    results = []
    with TemporaryDirectory() as directory:
        runtime = None
        for index, (test, case) in enumerate(cases):
            judgments = evaluate(spec, case)
            actual = {}
            for judgment in judgments:
                name = judgment.type.value
                if name == "obligation":
                    actual.setdefault("obligation", []).append(judgment.verdict.value)
                else:
                    actual.setdefault(name, judgment.verdict.value)
            if compiled:
                actual["coverage_gaps"] = sorted(
                    {row["code"] for row in compiled.manifest["unsupported"]}
                )
            if "native" in test:
                if runtime is None:
                    runtime = DisposableRestart(
                        Path(directory),
                        unit,
                        resolved.document,
                        provider_doc,
                        execution_doc,
                    )
                actual.update(runtime.run(case.proposal, index, test["native"]))
            failures = {
                key: {"expected": expected, "actual": actual.get(key)}
                for key, expected in test["expect"].items()
                if actual.get(key) != expected
            }
            results.append(
                {"name": test["name"], "actual": actual, "failures": failures}
            )
    return {
        "status": "FAILED" if any(row["failures"] for row in results) else "PASSED",
        "profile": profile,
        "governance": spec.digest,
        "tests": results,
    }
