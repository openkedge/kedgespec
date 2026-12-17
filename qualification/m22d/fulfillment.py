"""Exercise the external consumer against a retained historical native receipt."""

from kedgespec.adapters.kedgeflow.composition import EffectJournal
from kedgespec.adapters.kedgeflow.duties import ExternalDuties
from kedgespec.lifecycle.team import crypto, sign
from kedgespec.lifecycle.workspace import write_json
from kedgespec.serialization import ValidationError, digest


def enroll(directory, journal):
    trust = directory / "trusted-fulfillers.json"
    write_json(trust, {"revoked": [], "keys": {}})
    ExternalDuties(journal, trust, "test").enroll()


def campaign(directory, duty):
    private = crypto()[0].generate()
    trust = directory / "trusted-fulfillers.json"
    scope = {k: duty[k] for k in ("rule", "responsible", "outcome")}
    write_json(
        trust,
        {
            "revoked": [],
            "keys": {
                "auditor": {
                    "role": "fulfiller",
                    "environments": ["test", "other"],
                    "public": private.public_key().public_bytes_raw().hex(),
                    "scopes": [{**scope, "tenant": "sandbox"}],
                }
            },
        },
    )
    clock = duty["occurred_at_ms"]

    def reopen(environment="test"):
        return ExternalDuties(
            EffectJournal(directory / "consumer.sqlite"),
            trust,
            environment,
            clock=lambda: clock,
        )

    identifier = duty["id"]
    service = reopen()
    assert service.sweep()[0]["state"] == "PENDING"
    terms = service.terms(identifier)

    def attestation(value, environment="test"):
        return sign(
            private.private_bytes_raw(),
            "auditor",
            "fulfiller",
            environment,
            digest(value),
            issued=clock,
            expires=clock + 10000,
        )

    for wrong, data, environment in (
        ("unknown", terms, "test"),
        (identifier, {**terms, "receipt": "another"}, "test"),
        (identifier, terms, "other"),
    ):
        try:
            reopen(environment).fulfill(wrong, attestation(data, environment))
        except ValidationError:
            pass
        else:
            raise AssertionError("accepted substitution")
    clock = duty["due_at_ms"]
    assert service.sweep() == reopen().sweep()
    assert service.sweep()[0]["state"] == "OVERDUE"
    (event,) = reopen().pending()
    reopen().acknowledge(event["id"])
    reopen().acknowledge(event["id"])
    assert not reopen().pending() and reopen().sweep()[0]["state"] == "OVERDUE"
    proof = attestation(terms)
    result = reopen().fulfill(identifier, proof)
    assert result["state"] == "FULFILLED_LATE" and result == reopen().fulfill(
        identifier, proof
    )
    assert reopen().sweep() == [result]
    return result
