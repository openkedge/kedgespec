# Portable ACaC conformance vectors

The suite targets the `acac-portable/0.1` semantic profile defined at the [M9B specification revision](https://github.com/openkedge/kedgespec/blob/dfc9859631ef336f13ab3b2c4d154c66bf1de98c/SPEC.md). It uses the stable `acac-conformance/1` JSON exchange. The runner needs Python 3.11 or newer and the standard library. The external adapter can use any implementation language.

The [0.8 draft](../SPEC.md) retains the v0.1 IDs for traceability. Reports identify the portable profile and explicitly scope out draft P1–P6 conformance. In particular, the legacy aggregate vectors assume a fixed bound or conservative contraction. The draft separately defines dynamic draining. [Profile compatibility](specification-version.json), [Requirement-level evidence](requirements.json)

```sh
python conformance/run.py --implementation my-engine@revision --profile CORE \
  --output core-report.json -- ./my-acac-adapter
```

Repeat `--profile` for multiple claims. The runner invokes the command once per vector in the claimed dependency closure. It sends one UTF-8 JSON object on stdin with the protocol, vector ID, profile, requirement IDs and input. Expected observations stay in the runner. Read the whole stdin stream, emit exactly one response object on stdout, and send diagnostics to stderr.

Return `{"status":"OK","observed":{...}}`. Required fields use the exact names and types in the vector's `expected` object. Array order is significant; sort rule and requirement references lexicographically. Additional observation fields are allowed. A vector's `allowed_variations` lists whole values permitted for that observation, such as either concurrent winner. Return `UNSUPPORTED` or `SKIPPED` with a reason if necessary. A missing observation, malformed response, timeout, crash, unsupported case or skip within the claimed closure fails the claim. The report logs each vector and its profile. A passing report establishes agreement on this finite suite.

## Interchange

A `snapshot` input declares Boolean fact names and a list of rules. Omitted observations are unknown. Mistyped supplied observations are invalid. Each rule has an ID, modality and either selected action types or a preference pair. `when` and `condition` name Boolean facts; absent `when` is true. Apply the declared rule set to the named candidate and optional alternative. Authorization categories are `PERMITTED`, `DENIED`, `UNKNOWN` and `INVALID_EVIDENCE`. The expected justification lists evaluated rule IDs. Named requirements remain outstanding until discharged separately.

Other inputs describe bounded scenario protocols. Set up the declared initial state, apply events in order or simultaneously where specified, and collect the stated observations directly from the adapter's own records or authoritative boundary. Traces use relative seconds. A committed event is an authoritative fixture input unless the scenario explicitly requires execution to establish it. For effect and accounting scenarios, model results should be labelled as such in the implementation identity and associated qualification materials. For provider-backed claims, execute the operations and inspect the actual target.

For the provided KedgeSpec CORE adapter, install the package and run

```sh
python conformance/run.py --implementation kedgespec-local --profile CORE \
  --output core-report.json -- python conformance/kedgespec_adapter.py
```

The [traceability matrix](traceability.md) distinguishes the portable CORE adapter from product-specific implementation tests for the other profiles.
