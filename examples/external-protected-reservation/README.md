# Protected PostgreSQL reservation

This example compiles one NIR declaration for agent deliberation, reference evaluation, snapshot Cedar and the pinned KedgeFlow admission ABI. The operation sets the reservation string on one resource, conditional on incarnation, version and fencing at the target.

## Inspect the compilation

```sh
python -m pip install .
python examples/external-protected-reservation/demo.py
```

The demo prints two structured candidates, the harness guidance, their snapshot feasibility and local Cedar decisions, and the separate KedgeFlow policy pin. Both candidates can pass the same mandatory rules. The lower-consumption choice receives the preference judgment. Illustrative observation values and public pins in this mode establish static compatibility. Qualification is reported as `UNQUALIFIED`.

## Run the disposable provider qualification

The [qualification workflow](../../.github/workflows/kedgeflow-qualification.yml) provisions Node 25.2.1, Rust 1.98.0, etcd 3.6.5 and PostgreSQL 18.3 on a Linux runner. It verifies the etcd and PostgreSQL distribution hashes. A non-root Linux host with those same dependencies can run the equivalent command.

```sh
git clone https://github.com/openkedge/kedgeflow.git /tmp/kedgeflow-m5
git -C /tmp/kedgeflow-m5 checkout --detach abfe6a403f6bad56c49637b71c64d4ef64d6b69c
npm ci --prefix /tmp/kedgeflow-m5/tests/sdk
rustup toolchain install 1.98.0 --profile minimal
python examples/external-protected-reservation/qualify.py \
  --upstream /tmp/kedgeflow-m5 \
  --etcd /path/to/etcd-3.6.5/bin/etcd \
  --postgres-bindir /path/to/postgresql-18.3/bin \
  --out /tmp/kedgespec-m5-results
```

Use the checksummed downloads and PostgreSQL build commands from the workflow on a fresh host. The runner uses `git archive` to isolate source changes to a temporary checkout. An overlay at the pinned fixture seams feeds the actual registered action, scope, signer role, question and result pins into the compiler. The native Rust fixture recomputes the generated policy and evidence identities before it publishes or uses them. The original upstream checkout remains available for subsequent runs.

The loopback fixture uses separate ephemeral signing roles and the official Node Agent Adapter. KedgeFlow performs native signed publication and installation, gateway acknowledgement, authenticated evidence collection, admission, issuance, claim, broker-mediated dispatch and execution. Independent SQL reads check the retained state. One run loses the target response and uses the original attempt's query. The fixture preserves the original attempt after revocation and expiry, with one broker mint and one target call. An applicable source prohibition must produce HTTP admission denial, zero token mints and zero target writes.

The runner also requires upstream tests for missing, stale, unapproved or violated evidence, operation substitution, version guards, independent SQL outcome lookup, replay and claim concurrency, and revocation before dispatch. These tests exercise the upstream boundary using upstream fixture policies. The generated-policy cases separately require success, denials, original-attempt recovery and historical lineage verification. Local tests cover tenet non-interference and uncertain adoption.

`qualification.json` is the result. A successful disposable run reports `QUALIFIED_DISPOSABLE_FIXTURE`. Missing prerequisites report `BLOCKED_ENVIRONMENT` with exit code 3. A failing or skipped required native case reports `QUALIFICATION_FAILED`. The graph, public trust and lineage artifacts describe ephemeral fixture operations. The native verifier retains explicit missing links and the qualification excludes independent enterprise acceptance.

See [portable execution and its assurance boundaries](../../spec/portable-execution.md).
