# Operate one shared deployment stream

Install the development wheel with the team extra. Use one [external
workspace](gateway-lifecycle.md) and one protected writer per stream. Set
`approval: ed25519_team`. The default local Cedar and harness workspace
still publishes through its local filesystem. Only the gateway deployment
history moves into the shared PostgreSQL journal.

## Enroll the team

The operator provisions independent PostgreSQL databases for the journal
and its checkpoint. Configure KEDGESPEC_JOURNAL_DSN and
KEDGESPEC_CHECKPOINT_DSN in the runner's secret manager. Keep the checkpoint
outside the backup failure domain. For a brand-new stream run
`kedgespec team init` once with schema creation rights. To migrate or restore
use the cutover procedure below instead. Reserve DDL and checkpoint
administration for the owner. The trusted deployment service reads both
databases, inserts into ks_journal and advances the checkpoint head. Grant
observers SELECT only. Restrict direct access to the deployment service.
Role verification runs in the CLI. A database administrator or a process
with both writer credentials is part of the trusted boundary.

Set KEDGESPEC_TRUST to an operator-controlled JSON file with a keys mapping
and a revoked array of actor names. Each actor has a distinct Ed25519 public
key (32 bytes in hex), one role and an environments array. For example,
one entry is `"jo":{"role":"reviewer","public":"<64 hex digits>","environments":["staging"]}`.
Use separate author, reviewer, deployer and recovery actors. Keep the private
keys off the deployment host. This pilot reads a 32-byte raw key from a
private file. Signatures expire in ten minutes by default, one hour maximum.

1. Generate an environment-bound binding plan. Inspect its scope, native
   predecessor, writer evidence, backend instance and journal head.
2. Each of author, reviewer and deployer independently signs the exact ID.
   Use `kedgespec team sign --actor jo --role reviewer --environment staging --subject "$ID" --key "$PRIVATE" --out review.json` for the reviewer.
3. Supply all three files to binding apply with repeated --proof arguments
   and --plan-id. The current trust file is checked before each native write.
   Approval here cannot authorize a runtime action.
4. On lost response the recovery actor signs the original pending plan ID.
   Supply that single --proof to binding recover. The recovery actor authorizes
   observation only. Its actor and signing key must be independent of
   all three original signers, including after trust rotation. Historical
   approval evidence stays attached to the original intent. Inspect the full chain with team audit and state show.
5. Run `kedgespec team promote staging/ production/` to compare the resolved
   governance, provider, execution, lock and compilation inputs. It only
   checks pins. Use a separate destination backend, reobserve the installation,
   plan and collect new environment-specific proofs.

## Change backends

- For a verified local gateway run `kedgespec team migrate --local "$DB" --out backup.json`.
  This is a dry run. Save the returned backup ID separately and retain the
  source. For a shared journal use `kedgespec team backup --out backup.json`.
  Pending or unverified deployments prevent export.
- Select a fresh empty journal database. Keep the same checkpoint for a
  shared restore. For local migration use an empty checkpoint. Run
  `kedgespec team restore --snapshot backup.json --id "$BACKUP_ID"`.
  The inserted history is inactive. The checkpoint rejects a superseded head.
- Configure the destination workspace for team approval with the original
  deployment pins, address and owner. Cutover checks provider, execution,
  lock and compilation identities and the selected projection targets. Query live heads and compare the
  current operator inventory using `kedgespec team cutover --workspace "$WORK" --control "$SOCKET" --observer "$OBSERVER" --inventory "$INVENTORY"`.
  Inventory contains identity (the binding key), at_ms (Unix milliseconds)
  and arrays of holds, unknown outcomes, duties and receipts named holds,
  unknown, duties and receipts. Supply current ID strings from the original
  writers. The reviewer and recovery actor attest the inventory's completeness
  and retention by signing the cutover ID. The CLI verifies scope and
  freshness within five minutes. It cannot discover missing runtime records.
- Repeat cutover with --enable ID, both --proof files and, for migration,
  --local DB. Local cutover seals that SQLite stream before enabling the
  successor. Retry with the same successor after interruption. A successful
  restore fences the previous instance. Validate team audit and a new clean
  plan. Existing holds and duties stay at their authoritative stores.

Checkpoint and journal commits are separate. If the process dies after
advancing the checkpoint but before committing the matching journal row,
writes stop. Preserve both stores and reconcile from the verified event
and independent native observations with the database owners. Never reset
the checkpoint to an older backup. This pilot does not provide automatic
disaster recovery or multi-binding migration.

## Read-only monitoring

Run team monitor with the same workspace, control, observer and inventory
arguments plus --operator NAME. A monitoring collector can supply objects
with id and since_ms for unknown operations and id and due_at_ms for duties.
The report names the operator and includes evidence hashes, age or deadline
diagnostics and follow-up actions. Exit 3 requires investigation. Configure
the optional hourly drift-monitor workflow on a dedicated read-only runner
with a query-only broker, the two read-only DSNs and KS_WORKSPACE,
KS_OBSERVER, KS_QUERY_SOCKET and KS_INVENTORY. Set KEDGESPEC_ONCALL,
configure that operator's workflow failure notifications and set
KEDGESPEC_MONITOR_ENABLED to true. No repair job runs.

Keep each private inventory snapshot until its alerts are resolved.
The monitor records the journal head and a digest of the full inventory.
Each hold, unknown outcome and duty needs a nonempty ID. The shared alert
contains a reference to the exact entry. On the operator host, select
the original snapshot and resolve the reference locally.

```sh
kedgespec team evidence --inventory "$KS_INVENTORY" --reference "$REFERENCE"
```

This returns the original ID and follow-up instructions. It requires no
database or broker credentials and refuses a different snapshot. Verify
the current outcome with the original writer before acting. A pending
deployment requires a recovery signature over the reported plan ID, even
when a gateway acknowledgement has arrived. A journal change during
sampling calls for another observation. No monitor command applies a plan.

Run `bash qualification/team/run.sh` with PostgreSQL binaries on PATH
to replay migration, a two-process race, process death, query-only recovery,
signature refusals, monitoring, separate-reader verification, restore and
promotion. The promotion test uses a second pair of databases and a local
gateway double labeled prod. It never contacts a production service.
See the [native test procedure](../../qualification/m22d/README.md#shared-journal-with-the-signed-gateway)
for the signed gateway race and the separate live inventory test.
