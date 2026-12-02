"""Collect observed outcomes from the actual configuration and restart providers."""

import json
import runpy
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.execution.extension import Registry, registration_pin
from kedgespec.serialization import ValidationError, digest

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
EXT = EXAMPLES / "extensible-governed-execution"


class Clock:
    instant = datetime(2026, 12, 1, tzinfo=UTC)

    def now(self):
        return self.instant


def observe(data, root):
    sys.path.insert(0, str(EXT))
    fixture = runpy.run_path(str(EXT / "demo.py"))
    source, provider, actor, owner = fixture["setup"](root / "configuration.db")
    candidate = fixture["operation"]
    scenario = data["scenario"]
    if scenario == "installation":
        action, manifest, qualification = fixture["registration"](
            digest("portable installation fixture")
        )
        manifest["trust_boundary"] = data["provider"]["boundary"]
        qualification["provider"] = (
            digest(manifest)
            if data["qualification"]["artifact"] == data["provider"]["artifact"]
            else digest("other fixture")
        )
        qualification["resources"] = data["qualification"]["resources"]
        registry = Registry(
            {registration_pin(manifest, qualification)}
            if data["operator_approved"]
            else set()
        )
        if data["descriptor"] in data["registered_descriptors"]:
            registry.register_descriptor(action)
        try:
            registry.register_provider(EXT / "provider.py", manifest, qualification)
        except ValidationError:
            return {"accepted": False}
        return {"accepted": len(registry.capabilities()) == 1}
    if scenario == "identity":
        documents = []
        for portable in (data["before"], data["after"]):
            declaration = deepcopy(source)
            declaration["revision"] = portable["revision"]
            declaration["tenets"][0]["modality"] = portable["tenet_direction"]
            declaration["hard_policies"][0]["condition"]["value"] = portable[
                "hard_prohibition"
            ]
            documents.append(declaration)
        outcomes = [
            provider.registry.compile(
                "test-configuration", "portable", document, provider.projections
            ).enforcement
            for document in documents
        ]
        return {"same_mandatory_identity": outcomes[0] == outcomes[1]}
    if scenario == "local-recovery":
        operational = runpy.run_path(str(EXAMPLES / "operational-governance/demo.py"))
        result = operational["restart"](root / "restart")
        return {
            "original_outcome_known": bool(result["original_outcome"]),
            "unknown_hold_retained": result["retained_uncertainty"]["phase"]
            == "DISPATCH_PENDING",
            "draining_mode": result["draining"]["mode"],
            "draining_liability": result["draining"]["liability"],
            "new_availability": result["draining"]["available"],
            "final_mode": result["after_verified_recovery"]["mode"],
            "final_liability": result["after_verified_recovery"]["liability"],
            "terminal": result["fenced"],
        }
    if scenario != "approval":
        raise ValueError("unsupported portable scenario")
    provider.clock = Clock()
    provider.activate(source, provider.plan(source)["id"])
    resource = data["resource"]
    operation = candidate(provider, "fixture", resource=resource)
    grant = None
    states = []
    for step in data["steps"]:
        if step == "grant":
            request = provider.request_approvals(operation, actor)[0]
            grant = provider.decide(request, operation, owner, lifetime=15)
        elif step == "revoke":
            provider.decide(grant["request"], operation, owner, decision="REVOKED")
        elif step == "expire":
            provider.clock.instant += timedelta(seconds=15)
        elif step == "change_parameters":
            operation = candidate(
                provider, "other-intent", value="substituted", resource=resource
            )
        elif step == "invoke":
            result = provider.invoke(
                operation, actor, grants=[grant["id"]] if grant else []
            )
            states.append(result["code"] or result["phase"])
        else:
            raise ValueError("unsupported step")
    with provider.target.transaction() as db:
        version = db.execute(
            "SELECT version FROM config_resource WHERE id=?", (resource,)
        ).fetchone()["version"]
        duties = db.execute("SELECT COUNT(*) AS count FROM duty").fetchone()["count"]
    return {"statuses": states, "effects": version, "durable_duties": duties}


if __name__ == "__main__":
    frame = json.load(sys.stdin)
    reply = {"protocol": frame["protocol"], "id": frame["id"]}
    if frame["protocol"] != "acac-conformance/2":
        print(
            json.dumps({**reply, "status": "UNSUPPORTED", "reason": "unknown protocol"})
        )
    else:
        with TemporaryDirectory() as directory:
            print(
                json.dumps(
                    {
                        **reply,
                        "status": "OK",
                        "observed": observe(frame["input"], Path(directory)),
                    }
                )
            )
