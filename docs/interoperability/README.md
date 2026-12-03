# ACaC provider interoperability kit

Start with the [reference specification](../../SPEC.md) and the
[normative decision contract](normative-decisions.md). The
[compatibility matrix](compatibility.md) shows where each reference
integration participates. The [integration inventory](integrations.json)
records versions, configuration, evidence, and explicit limits.

1. Pick an observable profile and operation domain. For an effect
   provider, describe the protected mutation, required evidence, enrolled
   issuers, authority and accounting epochs, replay behavior, and failure
   model. Declare whether the profile supports observation, authorization,
   coordination, admission, reconciliation, or duty monitoring.
2. Fill in the [capability envelope](provider-capability.example.json).
   Validate it with `kedgespec interchange FILE` or an implementation of
   the bundled JSON Schemas. Use the [existing scaffold](../../examples/provider-scaffold/README.md)
   for KedgeSpec compiler registration. A capability manifest records a
   claim and its limits.
3. Implement the [portable runner protocol](../../conformance/current/profile.json).
   Consult the [requirement-to-vector table](../../conformance/current/requirements.json)
   before claiming a profile. A conforming service handles input cases and
   returns their correlated observable outcomes. The runner holds the
   expected results.
4. Run the independent [Node adapter](../../examples/independent-core/current.mjs)
   as an example and the [Node decision client](../../examples/independent-core/decisions-client.mjs)
   for a real exchange. Both use the documented contracts directly.
5. Publish a scoped qualification record with the exact version and
   preserved inputs, run artifacts, limitations, and the measured result.
   The capability template embeds an example qualification report.
   Use the same normative schema's `provider_qualification` fragment
   for a standalone report. Preserve separate reports for operational
   and portable verification.

```sh
python conformance/current/run.py --implementation candidate@1 \
  --profile CORE --output candidate-report.json -- ./candidate
```

The [operational requirement catalog](../../conformance/current/operational.json)
lists checks that need native target, trust, and fault-domain evidence.
Use the [proposed standards process](standards-process.md) for extensions
and compatibility questions.

For an executable custom provider, use the
[registered configuration example](../../examples/extensible-governed-execution/README.md)
and [registered conformance profile](registered-execution.md). The
[standalone capacity trial](../../examples/independent-provider-trial/README.md)
starts with the qualified package and exercises registration and
recovery in a separate application.
