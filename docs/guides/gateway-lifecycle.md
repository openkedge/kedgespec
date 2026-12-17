# Manage a KedgeFlow gateway

This development profile manages one control slot in a pre-enrolled M22
installation. PostgreSQL remains authoritative for effects and liabilities.
The gateway operator must provide the signed control records and an authenticated
control session. The local Cedar and harness group stays separate. This profile
never changes tool visibility, activates a local pointer or submits a reservation.

Place the following workspace beside your reviewed declaration, provider
inventory and v0.5 execution configuration. Use the real component, target
IDs, current publication ID and M22 enrollment. The sample pin is illustrative.

```yaml
version: "0.5"
unit: reservations
environment: prod
owner: platform
activation: kedgeflow_gateway
approval: local_explicit
source: governance.yaml
providers: providers.yaml
execution: execution.json
state_dir: .kedgespec
targets: {cedar: snapshot-cedar, harness: reservation-harness}
binding:
  address: prod/reservations/gateway-a
  component: gateway-a
  publication: "1111111111111111111111111111111111111111111111111111111111111111"
```

Use a private operator-owned directory (mode 0700) and Unix socket outside
the checkout. The operator's broker receives one newline-delimited JSON
enforcement control frame per connection. Return one correlated frame followed
by a newline. The broker must authenticate the upstream endpoint, enforce its
mTLS and OAuth/DPoP role and verify the signed records. Keep private keys
there. The native authority checks signatures on apply. A file containing
a snapshot cannot establish a live observation. A separately selected observer
JSON file names absolute `psql` and `socket` paths, `server_account`,
`database`, `login` and optional `port`. Enroll a peer read role with
access to the scoped authority row. The operator owns these paths and client
binaries. Never take them from PR content.

Supply a JSON mapping from publish_policy, register_descriptor and install
to the canonical signed strings. For adoption use the original installation
records. For a new revision the independently managed writer must already
confirm the exact new policy and ownership epochs. This closes older grants
at the writer before changing the gateway. A missing fence blocks rollout.
Review the writer change separately before advancing it.

```sh
gateway() {
  kedgespec binding "$1" --workspace "$WORK" --control "$SOCKET" \
    --observer "$OBSERVER" --journal "$JOURNAL" "${@:2}"
}
gateway plan --adopt-only --signed "$SIGNED" --out plan.json
kedgespec show plan.json
# For a PR, compare with the summary from the proposed workspace.
kedgespec review --against summary.json --plan plan.json --check-deployed-base
# Inspect the saved observations, then supply the reviewed plan ID.
gateway apply plan.json --signed "$SIGNED" --plan-id "$ID" --operator "$USER"
gateway plan --detailed-exitcode
kedgespec state list --workspace "$WORK" --journal "$JOURNAL"
kedgespec state show prod/reservations/gateway-a --workspace "$WORK" --journal "$JOURNAL"
gateway drift
gateway recover
```

This Bash example assumes an existing installation. The saved
`--adopt-only` constraint permits ADOPT and NO_CHANGES. Inspect
`adoption.differences` for an absent installation or mismatched fields.
Apply rechecks the constraint automatically. To attach an import review,
follow the [brownfield adoption procedure](brownfield-adoption.md#adopt-an-existing-reservation-gateway).
Omit `--adopt-only` when deliberately planning a new installation or update.

Generate summary.json with
`kedgespec review --base "$BASE" --workspace "$WORK" > summary.json` from
the reviewed inputs. The summary identifies the proposed workspace,
providers, execution, lock and compilation. A mismatch, blocked plan or
pending recovery exits 3 during comparison. With `--check-deployed-base`,
changes to an existing binding also require the PR base to match its last
verified release. First adoption reports `NO_DEPLOYMENT` because the
journal has no prior owner. Inspect the existing native installation
separately. Gateway plans retain fingerprints without local authority
witnesses, so `authority.planned` is null. The offline commands check the
saved content. Only a live apply can revalidate adoption and the current
journal against an approved plan.

Planning rechecks the workspace, dependency pins and journal after the
native reads. Apply checks again after approval, before recording intent.
If these checks return `STALE_PLAN`, read the current state and replan.
If drift reports `JOURNAL_CHANGED`, repeat the observation against the
new journal head. A SQLite journal sealed during team migration remains
readable with `state list` and `state show`. Use the successor backend
for current plans and deployment.

Select one SQLite journal across all workspaces
that share ownership. The default is workspace-local. The installation key
uses tenant, conflict domain and gateway component. Adoption verifies the
original envelope digests and native registration without calling apply on
the gateway. A clean rerun needs no signed files. Plan exit codes in detailed
mode follow the local convention. The recorded history includes evidence
digests and retains the last verified observation during partial installation.

For a rename edit only the address and pass --move-from OLD on plan and
apply. For a change of owner edit only owner and pass --handoff FILE on
both commands. Its fields are from, to, holds, receipts, duties and protections.
The last four must all be retain. The successor assumes the existing records.
Deletion, revocation without a provider retirement fence, resource replacement
and joint visibility rollout are unsupported. Removing YAML cannot remove a
remote guard. To revert a policy, prepare a higher revision and valid new epochs.

After interruption restore the original control and observer connections and
run recover. It never sends a write. A missing install, unsolicited replacement
or stale acknowledgement keeps recovery pending. If the target never installed
the operation, reconcile it with the authority operator. No automatic retry
or unverified journal reset is supported. See the [replay boundaries](../../qualification/m22d/README.md).
