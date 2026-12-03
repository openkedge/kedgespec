# Register a governed configuration action

Run from the extracted examples bundle in a virtual environment after
installing the [qualified wheel](../../docs/guides/adoption/README.md).
Set `KEDGESPEC_WHEEL` to its absolute path.

```sh
python examples/extensible-governed-execution/demo.py
python -m pip install "$KEDGESPEC_WHEEL[agents,langgraph]"
python examples/extensible-governed-execution/demo.py --frameworks --out build/configuration-provider
kedgespec explain build/configuration-provider/configuration-reasoning.json
```

The example provisions an isolated SQLite value and exercises an exact
operation approval held by a separate enrolled test operator. It denies a
substituted value and a prohibited operation for which an approval was
issued. An independently authorized change commits with one receipt and
one durable duty. The lost acknowledgment is reconciled with the original
operation identity. Each optional native framework invokes the same
provider entry point. Output paths must be fresh.

## Extension interface

An operator assembles four independent identities.

1. Use `kedgespec.execution.extension.descriptor` to define a versioned
   action, closed required scalar parameters, typed target facts, an
   outcome shape, and target and recovery contracts. The
   [existing action descriptor schema](../../schemas/action-descriptor-v0.5.schema.json)
   is reused. This extension profile supports exact incarnation plus
   integer target version and an original-operation query.
2. Register the descriptor with an explicit `Registry`. Register an
   already installed artifact using the
   [provider manifest](../../schemas/extension-provider-v0.1.schema.json),
   [qualification](../../schemas/extension-qualification-v0.1.schema.json)
   and independently configured operator pins. A matching capability name
   alone conveys no trust. The registration pins the source artifact,
   observed capability contracts and qualified scope.
3. `Registry.compile` checks the selected provider's projection and
   requirement coverage and emits an existing
   [normative execution contract](../../schemas/execution-contract-v0.5.schema.json).
   `RegisteredAction.compatibility` gives the source projection and
   qualification identities. The standalone compiler treats the extra
   approval and duty requirements as gaps until this binding is supplied.
4. Keep admission in the provider. Use `RegisteredAction.operation` and
   `validate_operation` for typed, canonical binding and
   `RegisteredAction.authorize` for Cedar control-plane decisions.
   Independently verify actor, approval, audience, and target state at the
   effect boundary. Retain the operation, receipt and duty atomically
   where the profile requires it. Native effect and reconciliation are
   provider responsibilities.

For a provider in your own codebase, use the
[registered SDK integration notes](../../docs/interoperability/registered-execution.md#integrating-a-separate-application).
They show how to load a harness bundle and distinguish native Cedar
authorization, applicable requirements and provider-owned runtime
checks. The [independent capacity trial](../independent-provider-trial/README.md)
uses these interfaces from the released package.

The fixture's operator approves its locally constructed installation
pin after explicitly selecting the [bounded qualification](qualification.json).
In a managed deployment the approved pin must be supplied independently
from a reviewed artifact and evidence record. Application configuration
documents contain data only. The registry neither loads packages nor
executes code identified by the declaration.

## Trust and ordering

The enrolled approver reviews a request tied to the exact operation
digest, parameter set, resource incarnation, principal and workload,
authority and policy epochs, mandatory identity and audience. The
credential stays in the operator process. A grant is a reference
to the provider's durable approval and issuer records. At admission
the provider rechecks proof of current approval, its half-open validity
interval and single-use state after the Cedar decision. It consumes,
writes the value, stores the receipt and creates the duty in one
transaction. The local operator may deny a pending request or revoke
an unused grant. Changing the approver enrollment epoch invalidates
outstanding grants.

The registered action profile uses `accounting: none`. The built-in
[local restart composition](../compositional-governance/README.md)
qualifies approval plus occupancy for that exact provider boundary.
Registered custom actions need a separate qualification contract for
shared accounting, evidence and recovery. Cross-store approvals,
arbitrary effects and privileged direct writers are outside this fixture.
