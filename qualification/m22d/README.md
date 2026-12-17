# Disposable external composition qualification

The [protected review replay](results/review-handoff.json) covers KedgeSpec
`1d9f220` and the signed local gateway. Verify the private archive
`kedgespec-m22-1d9f220.tar.gz` against SHA-256
`e8d79ebcf615e9490c02d35ab35f8661aa7f3e49d0771f941e2e826075cb2343`
before extraction. Follow `kit/README.md` and use the [operator checklist](../remote/README.md#m22-operator-handoff)
in this checkout or the matching files in `kit/qualification/remote`.
Earlier checklists in the bundled Git history identify other builds.
The deployment workflow rehearsal ran the final shell step locally with
synthetic reviews. It did not run a hosted job or exercise hosted approvals.

The [framework replay](results/framework-handoff.json) covers KedgeSpec
`d557972` with consumer enrollment and allocation provider 1.1.1.
Verify the private archive `kedgespec-m22-d557972.tar.gz` against SHA-256
`0058da270c272342924241f6a59d36b1748ccb6f32627009d0f9e4f26bd3842b` before extraction.
Follow its enclosed `kit/README.md` for source and wheel checks.

The earlier [settlement replay](results/settlement-handoff.json) covers
`9995092` and includes consumer enrollment. Verify archive SHA-256
`cd069860b4465217990e0a6feef44183182e5c269dd8a4802f585d664fe73614`
before extracting `kedgespec-m22-9995092.tar.gz`. Follow the enclosed
`kit/README.md` for its exact source and wheel pins. See the separate
[cross-host checklist](../remote/README.md#m22-operator-handoff) for operator inputs.

For the private `b5f72e6` replay, start with the [offline source handoff](local-handoff.md).
The archive is kept outside version control. Verify the external SHA-256
`be9a2169f47dda7dc089b4f836dfd1e7af3b7c27fefed9263d1a52ee49d22649`
before extraction. The [record](results/local-handoff.json) identifies the
exact distribution, Git bundles, hosted push jobs and local native results.

Install the candidate KedgeSpec wheel with the team extra in a separate environment. The native
fixtures take the verified KedgeFlow delivery checkout at
`9d43ef3cff1c6ed3b39d1a27e1d142874dd9f307`. They verify the pinned provider
manifest, implementation tree and all three joint issuer/effect evidence
digests before launching the disposable target.

Set `upstream` to the absolute provider checkout, `postgres_bin` to a verified
PostgreSQL 18.3 bin directory, and `out` to a new absolute result directory.
The launcher creates its own Unix-socket peer database.

```sh
python qualification/m22d/run.py --upstream "$upstream" \
  --postgres-bindir "$postgres_bin" --out "$out"
python qualification/m22d/model.py
```

The SQL campaign tests a compiled operation, exact scoped native observations,
concurrent reservations, terminal fencing, approval/evidence custody, the
outbox-to-duty path and verified recovery. It uses explicit fixture-side
source custody to stage operation coordinates.

The signed-issuer campaign connects the same installed adapter to the native
test harness. The overlay changes only fixture code. The native Rust issuer,
etcd transaction, SQL migrations and protected writer come from the pinned
provider source. The bridge sends the exact staged issuance request to the
fixture's real mTLS/DPoP client and receives its correlated response.

```sh
overlay="$out/issuer-fixture"
bridge="$PWD/qualification/m22d/issuer_bridge.py"
python qualification/m22d/issuer_overlay.py --upstream "$upstream" --out "$overlay"
export KF_TEST_M22D_BRIDGE="$bridge"
export KF_TEST_M22D_PYTHON="$(command -v python)"
export KF_TEST_TERMINAL_OCCUPANCY=1
# Set ETCD_BINARY to a verified etcd 3.6.5 executable.
cd "$overlay"
bash "$upstream/scripts/start-etcd.sh" -- python "$upstream/scripts/test-postgres.py" \
  --bindir "$postgres_bin" --peer --command cargo +1.98.0 test --locked --test control -- \
  --exact postgres_terminal::native_terminal_proof_gates_successor_issuance_and_one_protected_effect --nocapture
```

Expect `KEDGESPEC_NATIVE_ISSUANCE`, one passing signed test, and 23 legacy
SQL regressions. Verify its retained native receipt, exact original
resolution, witness consumption and distinct occupancy records.
The database and etcd instances are disposable same-host fixtures.

For an operator installation, review the exact peer and RPC role enrollment
before validating the declaration with `kedgespec providers enroll`.
Configure the issuer's target lineage reader against the protected socket.
Use the installed adapter from an authenticated client authorized for the
provider's existing admission and issuance endpoints. The catalog and
configuration tooling operate on data files and do not start an executable
provider. The cross-host handoff remains separately gated.

The SQL replay also starts a private fault-injection gateway using synthetic
control envelopes. It launches separate CLI processes to adopt the installation,
attempt an update before writer verification, lose the install response and
recover by query. The writer authority table and peer observer are native. The
gateway double does not qualify the native control transport or its signatures.
The replay compares business rows before and after the lifecycle campaign.

The fulfillment campaign enrolls the consumer before dispatch, replays the
original event, rejects an unknown duty, a substituted receipt and a signature
for a different environment, advances a controlled clock to the deadline,
reopens the outbox across acknowledgements and submits the same signed late
fulfillment twice. The report retains one escalation ID and one late outcome.
The trust key is an ephemeral fixture key. No operator is contacted.

## Native control replay

After the issuer replay, keep the same environment and overlay directory.
Run a separate PostgreSQL and etcd campaign for the governance service.

```bash
export KF_TEST_M22D_GATEWAY=1
export KF_TEST_M22D_MIGRATIONS="$PWD/migrations/postgres"
bash "$upstream/scripts/start-etcd.sh" -- python "$upstream/scripts/test-postgres.py" \
  --bindir "$postgres_bin" --peer --command cargo +1.98.0 test --locked --test governance -- \
  --exact kedgespec_gateway_roundtrip --nocapture
```

Require KEDGESPEC_NATIVE_GATEWAY, generation 2 and one passing test. The
fixture loads the compiled policy before the native service constructs its
registration. An operator client uses the fixture's mTLS and DPoP credentials
and a separate gateway key acknowledges each installation. The Python group
adopts revision 1, checks a clean plan and detects an expired acknowledgement.
A reviewed revision change reinstalls the same enforcement policy. The
bridge discards the successful response after native installation and
acknowledgement. A reopened journal recovers by one authenticated query.
The PostgreSQL peer separately confirms the writer floor. A physical read
checks the exact resource incarnation, version, fence, reservation and active
flag before and after recovery. The fixture leaves the enforcement epoch
unchanged. The separate fault-injection campaign advances writer policy epochs.
Both campaigns use one host and fixture credentials.

### Shared journal with the signed gateway

Set KF_TEST_M22D_TEAM=1 and repeat the native control command in a fresh
fixture. The runner needs the team extra. The campaign creates three more
databases in the disposable cluster for the deployment journal, checkpoint
and restore. The operator fixture signs migration, deployment, recovery and
restore with distinct ephemeral role keys. Two processes read the same
reviewed update before racing. Only the winner can publish. The bridge
kills that process immediately after the native installation and gateway
acknowledgement, before the process sees the response. The fenced runner
receives a recovery signature and must recover with exactly one query.

Check the team field in KEDGESPEC_NATIVE_GATEWAY for exit codes [-9, 0],
one install, one recovery query, four restored events and a fenced prior
writer. A read-only database role checks the original approvals and
recovery proof. The restored workspace must plan cleanly. This replay
uses one OS user and one cluster with an empty runtime inventory. The
separate [journal exercise](../team/run.sh) covers stale restores, revoked
signatures and a nonempty illustrative inventory. Neither exercise
establishes independent host or operator isolation.

### Restore with a retained hold and pending duty

The SQL campaign pins the descriptor of the enrolled resource and uses a
query-only gateway double for this step. After a protected operation commits,
the consumer keeps the original receipt and a pending duty. A later
operation loses its evidence before commit. While its outcome is unknown
and capacity is still reserved, the campaign migrates and restores the
deployment journal using a signed inventory from those stores.

The liability_restore result records the hold, unresolved attempt, receipt
digest and duty ID. The test rereads them at their authoritative stores
after cutover, checks the physical row and compares the checkpoint's
inventory with the original. The duty uses the settlement test's controlled
clock. Only after those checks does the consumer accept late proof and
the native resolver establish non-commit for the unresolved attempt.
