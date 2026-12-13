"""Exercise the external consumer against a retained historical native receipt."""

from kedgespec.adapters.kedgeflow.composition import EffectJournal
from kedgespec.adapters.kedgeflow.duties import ExternalDuties
from kedgespec.lifecycle.team import crypto, sign
from kedgespec.lifecycle.workspace import write_json
from kedgespec.serialization import ValidationError, digest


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
                    "environments": ["test"],
                    "public": private.public_key().public_bytes_raw().hex(),
                    "scopes": [{**scope, "tenant": "sandbox"}],
                }
            },
        },
    )
    clock = duty["occurred_at_ms"]

    def reopen():
        return ExternalDuties(
            EffectJournal(directory / "consumer.sqlite"),
            trust,
            "test",
            clock=lambda: clock,
        )

    identifier = duty["id"]
    service = reopen()
    assert service.sweep()[0]["state"] == "PENDING"
    terms = service.terms(identifier)

    def attestation(value):
        return sign(
            private.private_bytes_raw(),
            "auditor",
            "fulfiller",
            "test",
            digest(value),
            issued=clock,
            expires=clock + 10000,
        )

    for wrong, data in (
        ("unknown", terms),
        (identifier, {**terms, "receipt": "another"}),
    ):
        try:
            service.fulfill(wrong, attestation(data))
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
