# Normative Execution Contract v0.4

The compiler derives a Normative Execution Contract (NEC) from typed NIR and a compatibility profile. The NEC describes what must be established for a protected effect. A governed operation binds one concrete action to that contract. Provider-issued approval or binding evidence and a committed target receipt are separate records. Preferences and snapshot judgments remain inputs to deliberation.

| Identity | Bound data |
| --- | --- |
| Source | Governance unit, revision and canonical NIR digest |
| Enforcement projection | Cedar policies, schema and bindings, execution clauses, provider configuration and action schema |
| NEC | Source and enforcement identities, applicable rule IDs, typed requirements, required capabilities and effect/outcome profile |
| Governed operation | Principal and workload, action and version, resource and incarnation, expected state version, typed parameters, audience, scope, and original NEC |
| Authority binding | Exact operation, original NEC, current policy epoch and enrolled authority epoch |
| Effect receipt | Exact operation, independent admission, current NEC, verified evidence, resource transition, parameters and resulting version |

The first local action is `restart_instance` version `1`. Its closed parameters contain `mode` with either `graceful` or `force`. The local mutation records the requested mode, increments the restart counter and state version, and marks the isolated instance healthy.

```yaml
id: current-health
kind: fresh_evidence
payload:
  fact: instance_unhealthy
  subject: action_resource
  source_profile: trusted_monitoring
  max_age_seconds: 30
```

The local executor checks a declared freshness requirement on each restart mandate. The supported target predicates reference the trusted health fact and closed action and resource fields. Typed reservations, external approvals, unresolved facts, and durable obligations yield explicit coverage gaps. They cannot make an artifact ready merely because generic evidence checking or stateless authorization exists.

KedgeSpec hashes the canonical JSON `{"domain": "kedgespec/<purpose>/v0.4", "body": ...}` with SHA-256. The existing canonical encoder orders keys by Unicode scalar value, escapes non-ASCII, and uses compact UTF-8 JSON. Each closed document has its own digest domain. Its digest excludes the field that stores that digest. Runtime state versions are JSON integers from zero through the exact safe range. Digests identify contents. Authentication uses separate credentials or evidence verification.

A tenet-only edit can alter the source and NEC identities while retaining the enforcement-projection digest and existing execution binding. The current effect provider checks its authoritative projection and policy epoch rather than selecting policy from the original NEC. See the [operation schema](../schemas/governed-operation-v0.4.schema.json) and [contract schema](../schemas/execution-contract-v0.4.schema.json).
