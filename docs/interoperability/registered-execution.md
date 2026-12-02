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
