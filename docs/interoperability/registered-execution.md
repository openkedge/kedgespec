# Registered execution profile

`acac-registered/0.1` adds an opt-in conformance suite over
`acac-conformance/2`. The legacy and current draft vector identities
remain available. The [requirement catalog](../../conformance/registered/requirements.json)
maps every added requirement to its executable vectors.

| ID | Requirement | Scope |
| --- | --- | --- |
| REG01 | A deployment accepts an exact scoped descriptor and artifact only under an independently accepted provider and qualification binding | Pure record and validation semantics |
| REG02 | A tenet-only edit preserves established mandatory identity. A changed hard constraint requires its own mandatory identity | Named local digest domain |
| APP01 | An operation-specific approval discharges only its typed requirement under exact current operation, authority epoch, scope, time and consumption checks | State trace contract. Native effect qualification depends on the provider |
| REC01 | Recover the original result and retain uncertain liability. Release a possible uncommitted dispatch only after terminal fencing in the qualified profile | Bounded native SQLite restart, outside the portable abstract approval claim |

The registered reference retains existing MAY, MUST, SHOULD and obligation
semantics. Qualification identifies the exact provider artifact, resource
scope, evidence source, authority model, accounting model and protection
boundary. User documents identify data and requirements. Installation,
code loading and trust-root acceptance are separate host operations.
The approval frame authorizes a single exact operation within its
configured expiry interval. Independent admission still evaluates the
current mandate and constraints.

The reference capability and qualification documents are closed schemas.
Provider-specific digest domains retain their meaning. Receiving a valid
record through `acac-interchange/1` or an advisory response through
`acac-decisions/1` confers no authority. Providers without a qualified
behavior report it as unsupported. Native replay returns an original
receipt or a typed uncertainty and never grants a replacement attempt.

Run the registered suite with the existing runner.

```sh
python conformance/current/run.py --suite conformance/registered --profile APPROVAL-STATE \
  --profile NATIVE-LOCAL-RECOVERY --implementation native --output registered-native.json \
  -- python conformance/registered/kedgespec_adapter.py
python conformance/current/run.py --suite conformance/registered --profile APPROVAL-STATE \
  --implementation node --output registered-node.json -- node examples/independent-core/registered.mjs
```

The Node implementation is independent of the Python evaluator and still
developed within the project. It checks record compatibility and the
abstract approval transition contract. Native testing exercises enrollment,
approval verification, SQLite target state and durable duty independently.
The suite grants no operational certification.

## Integrating a separate application

Use the [qualified wheel or source archive](../guides/adoption/README.md)
and the bundled provider, descriptor and qualification schemas. Start
with the [registered quickstart](../../examples/extensible-governed-execution/README.md)
for the public function names and the
[standalone allocation trial](../../examples/independent-provider-trial/README.md)
for a separate consumer.

1. Build the descriptor using `kedgespec.execution.extension.descriptor`.
   Use closed required scalar parameters and typed facts. Hash the
   separately installed implementation bytes with SHA-256. Use
   `kedgespec.serialization.digest` for the canonical manifest identity
   in the qualification. Match the action ID and version in all three
   records. Compute the proposed pin with `registration_pin`.
2. Supply the operator's reviewed pin set to `Registry` and call
   `register_descriptor` and `register_provider`. Qualification scope,
   principals and resources must be concrete. Facts use
   `target_transaction`. In 0.9.0a2 the exact contracts are
   `bound_authority: local_credential_epoch`, `accounting: none`,
   `receipt: same_transaction`, and
   `approval: local_operation_single_use`. Pin digests attribute
   qualification inputs. Operational verification still depends on
   evidence from the actual implementation and boundary.
3. Compile with `Registry.compile(provider, unit, declaration, projections)`.
   Pass normalized governance and a native Cedar projection provider.
   `RegisteredAction.compatibility()` reports the static fit. To evaluate
   agent-side discovery and preference, supply a harness provider as
   well. Call `registered.compilation.write(directory)` and load the
   generated `harness.bundle.json` with
   `kedgespec.sdk.Harness.from_file`. `Harness.capabilities` reports
   matching delegations and `Harness.compare_candidates` reports advice.
4. Construct the exact request with `RegisteredAction.operation`.
   Retain the operation document and its original registration and
   policy identity. `validate_operation` validates shape and identity.
   The provider compares the document's `mandatory` digest with
   `RegisteredAction.enforcement` before mutation and verifies the
   enrolled principal, workload and authority epoch at the effect boundary.
5. Use `Observation`, `Snapshot` and `Proposal` from `kedgespec.case`.
   Build the admission proposal from
   observations verified by the provider. Call `RegisteredAction.authorize`
   for native Cedar and inspect `Judgment.to_dict()` for the verdict and
   determining policy. Its requirement list includes selector matches.
   For conditional applicability, evaluate `Harness.requirements` using
   the same verified snapshot and require the returned requirements to
   match the provider's supported contract. Native authorization and
   fulfillment of outstanding requirements are separate admission checks.
6. Implement the effect, approval consumption, receipt, duty and recovery
   within the declared provider boundary. After a lost response, use the
   same operation ID and digest. The trial reconstructs the request via
   `RegisteredAction.operation` under the original registered
   compilation and checks the digest before asking for the receipt.
   Preserve the original receipt after recovery. A receipt lookup
   without a result does not certify non-commit or authorize reissue.

The 0.9.0a2 qualification schema accepts typed `approval` requirements.
A declared budget fails registration-aware compilation. A typed
`fresh_evidence` requirement fails coverage under this provider, even
when the application signs its observations. The trial enforces its
physical limit and verifies observations inside the application-owned
transaction. Those checks are outside the registered normative
requirement set. Use the
[compatibility matrix](compatibility.md) for the built-in local composition
and the external PostgreSQL leaf.

## Registered single-writer composition

`registered-local-atomic/0.1` extends the existing registration envelope.
The qualification binds the action descriptor, provider artifact, NIR
profile, exact requirement payloads, reviewed issuer bindings, shared
capacity, duty, receipt, failure model and original-query contract to one
provider writer. Supply the reviewed composition ID separately from the
operator installation pin via `Registry(approved, qualified_compositions=...)`.
Enrollment recognizes a scoped qualification. Behavioral evidence for the
exact artifact still comes from the provider campaign.

Compilation accepts one shared `concurrent_occupancy` budget with positive
integer quantities mapped from a declared fact and operation parameter,
resource-bound fresh evidence, conditional exact approval and one durable
commit-triggered duty. The provider verifies the runtime bindings and owns
the allocation liability and transaction. It may refuse stale versions,
insufficient capacity or a draining budget even after a static compatible
result. A capability label cannot establish the common boundary.

Persist the original operation document before dispatch. Use
`RegisteredAction.restore_original(document)` to decode and verify its
binding, then query the provider for the exact operation. A receipt from the
provider is the authoritative result. An absent result remains uncertain.
The profile supplies no terminal fence or safe reissue. [Independent consumer exercise](../../examples/independent-provider-trial/README.md#portable-composition-trial)
