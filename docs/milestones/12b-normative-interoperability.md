# M12B | Normative interoperability

The [exchange contract](../interoperability/normative-decisions.md) specifies
transport-independent methods, typed verdicts, scope and temporal bindings,
and verification obligations. The additive record kinds use the existing
`acac-interchange/1` envelope. Requests use `acac-decisions/1`.

Run the independent Node client against the installed Python implementation.

```sh
node examples/independent-core/decisions-client.mjs examples/multi-agent-governance/governance.json
```

The client negotiated the version, obtained `FEASIBLE_AT_SNAPSHOT`,
received distinct reservation and fresh-evidence requirements, retrieved the
bound explanation, and received `UNSUPPORTED` for independent
authorization. Tests cover comparison, stale bindings, response correlation,
declaration identity across a tenet-only revision, issuer and scope
checks, replay consumption, and the separation of structural acceptance and
trusted verification. The process history is local and bounded to 256
judgments. No remote trust relationship or effect protection was exercised
by this exchange.
