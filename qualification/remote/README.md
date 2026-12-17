# Remote qualification

## M22 operator handoff

Use the [pending template](m22-environment.example.json) in a private
directory. Its source and wheel pins come from the [local replay](../m22d/results/settlement-handoff.json).
Keep the status pending. Enter stable account IDs and references to private
evidence. Keep credentials, access tokens, keys and raw logs out of this file.

```sh
python qualification/remote/check_m22.py "$PRIVATE_DIR/m22-environment.json"
```

The offline check reads JSON and prints the file digest and missing inputs.
Exit 3 means incomplete, 1 means invalid, and 0 means ready for manual
review. The tool never contacts hosts, injects faults or grants permission.
It cannot verify who controls an account, whether the writer inventory is
exhaustive or whether a referenced approval is genuine.

Each list contains objects with the fields below. Use nonempty strings
except for the clock bound. SHA-256 values use lowercase hex without a prefix.

| List | Required fields and scope |
| --- | --- |
| `authorized_hosts` | `host`, failure `domain` and `authorization` reference per host. |
| `provider_instances` | `role`, `host`, authenticated `identity` and `binary_sha256` for each of `control`, `consumer`, `peer` and `postgres`. Separate the first two and the protected target into three failure domains. Run the peer service on the PostgreSQL host. |
| `trust_roots`, `identity_owners` | For each instance `identity`, supply `root_sha256` in the first list and `owner` in the second. |
| `database_owners`, `effect_writers` | List each `database` and its accountable `owner`. For every effect writer list its `identity`, `database` and `owner`. Include administrative writers. |
| `measured_clock_bounds` | `host`, nonnegative integer `max_error_ms` and `evidence` reference to the measurement and its validity window for each host. |
| `recovery_owners` | Accountable `owner` for recovery. |
| `independent_target_observers`, `acceptance_authorities` | `owner` and `read_only_evidence` for target access. Keep both roles independent of operational owners. |

Under `authorized_fault_boundaries` each entry names the `case`, authorized
`host`, exact `boundary` and `authorization` reference. Record `partition`
and `delayed_delivery` under `network`, `interruption` and `restore` under
`storage`, and `revoke` under `revocation`. Leave any unapproved case
missing. Do not run a fault based on a successful structural check.

Before execution, the accepting operator must review the file digest, actual
binary hashes, access grants, fault limits and recovery arrangements.
For each approved case retain the original operation, before and after
target observations, receipt or terminal proof, remaining liabilities and
duties, recovery actions and the independent observer's verdict. Preserve
failed or unresolved outcomes. A cross-host result requires separate
acceptance against that evidence.

## M10 remote qualification kit

The selected profile is one KedgeFlow PostgreSQL reservation leaf, `postgres.reservation.set.v1@1.0`, at upstream commit `abfe6a403f6bad56c49637b71c64d4ef64d6b69c`. KedgeSpec supplies the governance declaration, compiled policy, provider binding, plan and observations. KedgeFlow and PostgreSQL retain authority over native admission and execution. [Profile](profile.json), [Qualification report](../../docs/milestones/10-distributed-operational-qualification.md)

## Run the disposable campaign

Use a non-root disposable Linux account with a private workspace. Provision the exact PostgreSQL 18.3, etcd 3.6.5, Node 25.2.1, Rust 1.98.0 and pinned SDK dependencies from the existing disposable fixture workflow. The workflow publishes the distribution checksums and build flags. Install this KedgeSpec checkout in a fresh Python environment. The runner writes only to a new private evidence directory and uses the native fixture's ephemeral identities and test processes. [Provisioning workflow](../../.github/workflows/kedgeflow-qualification.yml), [Fixture setup](../../examples/external-protected-reservation/README.md)

```sh
git clone https://github.com/openkedge/kedgeflow.git /path/to/disposable-kedgeflow
git -C /path/to/disposable-kedgeflow checkout --detach abfe6a403f6bad56c49637b71c64d4ef64d6b69c
npm ci --prefix /path/to/disposable-kedgeflow/tests/sdk
python -m pip install .
python qualification/remote/run.py \
  --upstream /path/to/disposable-kedgeflow \
  --etcd /path/to/etcd-3.6.5/etcd \
  --postgres-bindir /path/to/postgresql-18.3/bin \
  --output /path/to/new-m10-evidence
```

The command records individual portable checks and then invokes the existing native fixture runner. A successful native run exits 0 and reports Q1. A passing portable campaign with missing native prerequisites exits 3 and reports Q0 and the missing prerequisites. A failed required check exits 1. Review `qualification.json` and the run logs. The native runner can emit signed fixture records and local paths. Keep those in the private evidence directory and publish only reviewed evidence. Cross-host work is reported as `BLOCKED_REMOTE_ENVIRONMENT` by this disposable runner.

## Observe adoption from enrolled control clients

Use the existing `lifecycle.external.prepare` and `Adoption.install` for each assigned registration. Bind approval to the exact plan, compiled policy and inspected native predecessor. The provider verifies signed records, performs its native revision CAS, and receives an acknowledgement from its gateway under that gateway's enrolled identity. Maintain one protected SQLite journal per native registration and provide one authenticated control query transport per enrolled target. The transport supplies the native mTLS and OAuth/DPoP credentials and verifies its endpoint. Configure a request timeout. [Native adoption interface](../../spec/portable-execution.md#adoption-and-revocation)

```python
from kedgespec.lifecycle.external import Adoption, observe_deployment

report = observe_deployment(
    approved_source_identity,
    {
        "provider-a": (Adoption(journal_a), authenticated_control_a),
        "provider-b": (Adoption(journal_b), authenticated_control_b),
    },
)
```

Pass the full required inventory. Each observer issues only a native `query` request and records the response in the corresponding journal. Results include the approved source identity, enforcement digest, provider revision, policy epoch, ownership epoch and acknowledgement validity when available. An expired or future-dated acknowledgement, distinct predecessor, local storage failure or unreachable provider has its own diagnostic. The same registered component and workload pair counts once. `ALL_TARGETS_OBSERVED` describes the fresh observations in that report. It conveys no global activation or live authority verdict.

| Operator field | Authoritative evidence |
|---|---|
| Adoption and installed governance | Fresh native control snapshot correlated to the approved source, compiled enforcement identity and installed revision. |
| Effective authority and pending revocations | Control ledger and target fence/acknowledgement evidence for the advertised revocation contract. The adoption report returns effective authority as `UNOBSERVED`. |
| Outstanding reservations and unknown outcomes | Original authoritative reservation and attempt records. The SQL leaf has a per-resource reservation and outcome, with no shared budget inventory. |
| Pending duties and recovery status | Durable monitor duty records where an enrolled monitor exists, the original attempt's outcome, and the bound recovery/approval journal. |
| Evidence freshness | The qualified authority or target validity decision with observed time and expiry. Track clock offsets and request latency as telemetry. |

Correlate diagnostics with the prepared plan ID, the compiled contract's rule and requirement IDs, and the original native attempt. An unavailable evidence source leaves that field unresolved.

## Recover without introducing a new effect

1. Preserve the approved plan, original operation and attempt identities, and last verified observations. After uncertain installation, query the enrolled provider and retain unresolved state for missing or different records. Treat lower epochs, conflicting equal revisions or a missing previously observed head as a recovery incident. Restore and reconcile the authorized provider state and review the journal with the provider operator before approving new work.
2. During a revocation, record the durable control acceptance separately from each target fate. The selected native leaf establishes a pre-dispatch revocation boundary. Continue querying outstanding attempts. An Option A deployment would require a durable target acknowledgement from every required target before reporting effectiveness.
3. After dispatch ambiguity, query the exact original attempt over the native outcome interface. Ask the read-only observer to compare the retained attempt row and resource incarnation, version and fence with the signed lineage. A timeout or missing row while a request can still commit leaves outcome unknown. Keep any outstanding liability and avoid issuing a new attempt.
4. Confirm receipt and historical lineage separately from obligation registration. The pinned leaf does not supply atomic effect-to-duty continuity. Keep the corresponding requirement unresolved until qualified evidence exists. If administrative recovery is needed, require the named recovery operator and DB owner to record their actions and verify the resulting authoritative state with the independent observer.
5. On a clock or storage incident, suspend affected readiness claims until the provider records its clock bound or durable storage state and revalidates the outstanding evidence. Retain historical outcomes with their original event identities and timestamps.
