# Operate the isolated reference deployment

Use a POSIX host with Python 3.11–3.13 and core KedgeSpec. The restart
workspace and registered configuration provider have separate SQLite
files. Their management and effect roles share a host and a filesystem
trust boundary. The distribution opens no network listeners.

```sh
python -m pip install .
root=$(mktemp -d)
python examples/operational-governance/demo.py --out "$root/local" > "$root/operation-report.json"
kedgespec operations --workspace "$root/local/restart" --format text deployment
python examples/operational-governance/manage.py "$root/local/configuration" deployment
```

The run displays a lost reply, recovered receipt, compatible tenet update,
pending operation affected by a mandatory edit, rejected budget update,
draining with retained liability, and recovery to normal after verified
capacity credit. It runs configuration management actions as separate
short-lived CLI processes using the same durable state.

## Inspect and approve a configuration operation

Use a new empty parent directory. Each step prints JSON. Copy the exact
plan ID, approval request ID and grant ID from the previous outputs.
Fixture credentials are generated as owner-only files.

```sh
root=$(mktemp -d)
python examples/operational-governance/manage.py "$root/config" init
python examples/operational-governance/manage.py "$root/config" activate --plan-id "$REVIEWED_PLAN_ID"
python examples/operational-governance/manage.py "$root/config" invoke original --value example
python examples/operational-governance/manage.py "$root/config" review "$APPROVAL_REQUEST_ID"
python examples/operational-governance/manage.py "$root/config" decide "$APPROVAL_REQUEST_ID" GRANTED
python examples/operational-governance/manage.py "$root/config" invoke original --approval "$APPROVAL_GRANT_ID"
python examples/operational-governance/manage.py "$root/config" reconcile original
python examples/operational-governance/manage.py "$root/config" approvals
```

On subsequent invocations the original operation supplies its own parameters.
The operator can deny a request or revoke an outstanding grant with
`decide REQUEST_ID DENIED` or `decide REQUEST_ID REVOKED`. An operator
inspects the exact parameters and authority context before granting.
`plan --source FILE` reports approval impact. Activate only the
exact reviewed plan. Keys and pins are independent from the user-authored
declaration. A real deployment should separate the operator's credential
custody from the invoking process.

## Inspect and resolve a restart

`kedgespec operations --workspace WORKSPACE runtime --principal PRINCIPAL
--workload WORKLOAD --scope SCOPE --credential-file FILE` lists the
specified actor and scope's prepared requests, uncertain dispatches,
reservations and duties. Pass `--plan WORKSPACE_PLAN` for pending
mandatory-identity impact. `explain OPERATION_ID` and
`reconcile OPERATION_ID` accept the same scope and credential flags.
Supply `--operation-file FILE` for a binding created before persisted
operation documents. A missing file or uninspectable policy is unknown.
Read only the disclosed rule, evidence and dependency references.

Reconcile an uncertain effect before considering another action.
The local restart target fences a pending dispatch before releasing its
uncommitted reservation. An already committed outcome retains its original
receipt and occupancy until the independently enrolled recovery verifier
supplies recovery evidence. An authorization or approval reference cannot
serve as a receipt. Reconcile a deployment with the separate
`kedgespec recover --workspace WORKSPACE` after inspecting adoption.

## State custody, backups and teardown

Keep each workspace private to its host service account and keep credential
files owner-only. Assign the management, admission, evidence, recovery,
approval and observation owners before enrollment. The only covered target
writers are the fixture transactions and explicit test recovery functions.
File owners, database administrators, backup and restore utilities, and
host root belong to the trusted boundary.

Stop all writers before taking a consistent backup. Preserve the workspace
configuration, active generation and journal, the SQLite databases, provider
enrollment pins and credential custody separately. Restore into an isolated
location, validate recorded source and provider hashes, and reconcile
outstanding bindings before dispatch resumes. Read-only observations do not
establish authority across another host. Stop all processes before removing
the disposable output directory.

Optional `kedgespec.operations_cli.emit_metrics` emits counts to an
application-supplied OpenTelemetry tracer. Traces do not carry approval
credentials, operation parameters or evidence payloads. Provider journals
remain the durable source.
