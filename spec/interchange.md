# ACaC record interchange

The `acac-interchange/1` envelope carries a versioned JSON record and the producer's stated identity. The receiver lists its supported envelope and record schemas with `kedgespec interchange`. A producer chooses a shared protocol and payload version before exchanging data. A receiver that cannot handle an envelope, kind or version returns `UNSUPPORTED` with its supported catalog. A recognized payload with invalid fields is rejected.

| Kind | Payload |
|---|---|
| `governance` | [NIR v0.2](../schemas/nir-v0.2.schema.json) or [v0.6](../schemas/nir-v0.6.schema.json) declaration |
| `provider` | [Provider capabilities v0.2](../schemas/provider-v0.2.schema.json) |
| `projection` | [Compilation manifest v0.2](../schemas/compilation-manifest-v0.2.schema.json), [v0.4](../schemas/compilation-manifest-v0.4.schema.json), or [v0.5](../schemas/compilation-manifest-v0.5.schema.json) |
| `judgment` | [Normative judgment v0.2](../schemas/judgment-v0.2.schema.json) |
| `reasoning` | [Reasoning record v0.7](../schemas/reasoning-record-v0.7.schema.json) |
| `evidence_reference` | [Reference v0.1](../schemas/evidence-reference-v0.1.schema.json) carrying ID, named source and content digest |
| `requirement` | `#/$defs/requirement` in the selected NIR schema |
| `conformance` | [Portable report v0.1](../schemas/conformance-report-v0.1.schema.json) for the legacy conformance protocol, with per-profile and per-vector results |

Wrap a record using the [envelope schema](../schemas/interchange-v0.1.schema.json). For example, an evidence reference has the following shape.

```json
{
  "protocol": "acac-interchange/1",
  "kind": "evidence_reference",
  "schema_version": "0.1",
  "producer": "inventory-reader",
  "record": {
    "id": "observation-21",
    "source": "ops-ledger",
    "digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }
}
```

Run `kedgespec interchange packet.json` for a structural check. Both the catalog and accepted-payload output record authority as `UNVERIFIED`. Field validation establishes version and shape compatibility. Trust requires separate issuer authentication, content validation, scope, applicability and freshness checks at the relevant boundary. Versions of the operational protocols, conformance vectors and schemas keep their own identities. Unknown features require explicit negotiation or an unsupported result. Any implementation can use the published JSON Schemas and the [portable conformance exchange](../conformance/README.md).

## Normative decision exchange

The additive [normative decision contract](../docs/interoperability/normative-decisions.md) introduces correlated request and reply messages over `acac-decisions/1`. Its portable identity, operation, capability, qualification, reservation and judgment records also fit the existing interchange envelope.
