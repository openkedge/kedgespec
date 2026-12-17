# Bring a governed operation to both frameworks

The host supplies a `kedgespec.adapters.governed.GovernedOperations`
implementation. It owns the mapping from tool labels to original operation
identities, parameters and credentials. Implement these methods in the provider
package and pass the instance to `build_graph(adapter)` or
`build_governed_agent(adapter, model=model)`.

| Method | Responsibility |
| --- | --- |
| labels | Return stable, distinct host-bound choices. |
| parameters | Return the exact JSON scalar parameters for a choice. Keep epochs and credentials private. |
| guidance | Return the guidance and registered_capabilities keyed by label. |
| inspect | Describe the candidate or return a refusal. The model cannot supply a grant. |
| invoke | Validate the original operation and current authority at the writer. Return result and obligations. |
| lookup | Authenticate and query the original operation after a lost response. |

Pass only a host-bound choice to the graph, for example
`graph.invoke({"choice": "small"})`. The graph rejects caller-supplied
results and duty lists. It passes the full inspection dictionary to
`invoke` and returns the standard governance fields to the caller. Keep
credentials and grants out of inspections, graph traces and tool results.
Both helpers recheck the registered parameters after inspection. The
provider still owns the final admission decision at the writer.

If a provider raises after dispatch, both helpers return `OUTCOME_UNKNOWN`.
Use `adapter.lookup(label)` with the original host-held operation. Retain
liability if the query is inconclusive. The allocation exercise drops the
first successful response in each framework, queries its original receipt,
then checks that replay returns the same duty and leaves one allocation.

The [allocation adapter](../../examples/independent-provider-trial/allocation_trial/adapter.py)
uses an existing registered action and passes only units to the SDK. New
framework tools can start with this shape. The restart adapter keeps the
existing candidate and credential calling convention. Run the conformance
exercise in a fresh environment with the development wheel and the agents and
langgraph extras installed.

## Review an offline wheel

Start at the extracted [provider kit](adoption/README.md#install) root with
the matching development wheel installed. Provision the agents and langgraph
extras, setuptools 84.1.0 and wheel 0.48.0 before disconnecting. Build only
reviewed package source in a disposable environment. If the operator
supplies a prebuilt wheel, place it alone in a fresh mirror and skip the build.

```bash
export KEDGESPEC_MIRROR="$(mktemp -d)"
python -m pip wheel --no-index --no-deps --no-build-isolation \
  -w "$KEDGESPEC_MIRROR" examples/independent-provider-trial
wheel="$KEDGESPEC_MIRROR/kedgespec_capacity_allocation_trial-1.1.1-py3-none-any.whl"
shasum -a 256 "$wheel"
```

After review, set APPROVED_SHA256 to the independently accepted hex digest.
Keep the mirror and report for subsequent plans and upgrades.

```bash
test "$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)" = "${APPROVED_SHA256:?}" || exit 1
python -m pip install --no-index --no-deps "$wheel"
python -m pip check
kedgespec providers qualify "$(basename "$wheel")" --sha256 "$APPROVED_SHA256" \
  --module allocation_trial.conformance > provider-report.json
python -I -m allocation_trial --composition --expected-version 0.9.0a6.dev0 plan > registration.json
```

Qualification executes trusted installed package code in an isolated Python
interpreter. Use a disposable runner without service credentials. Python
isolation does not sandbox arbitrary plugins. The isolated interpreter checks
the wheel contents and engine again before loading the conformance module.
The module emits a JSON object with provider, profile,
pin and passed. Read the report and inspect the implementation before accepting
its statements. This is maintainer evidence. Independent qualification requires
another author and their results. Missing required scenarios exit 3 and cannot
be locked. The catalog covers parameter checks, denial, commit, original
receipt, one duty, refusal of an unsupported composition and both frameworks.
The allocation package also reports `lost_reply`. Check this case explicitly
when reviewing its recovery behavior. Older eight-case reports do not
establish response-loss recovery through the two framework helpers.

Compare `report.pin` in provider-report.json with `pin` in registration.json.
Use the reviewed report's top-level `id` as PACKAGE_PIN. In this example
the restart workspace tracks the allocation package as a dependency.
The registered allocation application runs separately through the SDK.

```bash
workspace=$(mktemp -d)
cp -R examples/developer-adoption/. "$workspace/"
cd "$workspace"
kedgespec lock governance.yaml --providers providers.yaml --execution execution.yaml \
  --package-pin "${PACKAGE_PIN:?}"
kedgespec plan --workspace . --review --format text
```

Expect `CREATE` and `READY_FOR_EFFECT_ADMISSION`. A normal lock refresh
retains the package set. A new `--out` file inherits the workspace pins.
Subsequent refreshes use that file's own pins. To replace a pin include
`--upgrade-packages` and repeat `--package-pin` for the full desired set.
Use `--upgrade-packages --clear-packages` to remove the last pin. Mirror
the wheel and hash-named JSON report together. Resolution rechecks the
installed wheel contents, compatibility range, exact engine version, report,
provider registration and profile. No automatic download occurs. A package
pin cannot confer deployment authority. Each application's registry still
checks the action descriptor, composition review and operator enrollment.

## Settle a historical external duty

The effect consumer saves the original native receipt and creates a duty in
one transaction. Use a protected consumer SQLite file and the team extra.
The scope authority owns the trust file. Each fulfiller has a distinct
Ed25519 key, role fulfiller, allowed environments and a scopes array of
objects with tenant, rule, responsible and outcome.

Before handing a new consumer to the delivery service, the operator creates
the journal with `EffectJournal(path)` and enrolls it once. Protect both the
journal and the trust file's directory from untrusted writes. The bootstrap
operator chooses the environment and the resolved absolute trust path.
Repeating the same enrollment is safe. Keep that path stable on restore and
replace the file there to rotate keys or revoke actors. Each new proof checks
the live file. The proof sender must have no access to change either store.

```bash
kedgespec external-duty enroll --consumer "$DB" --environment "$ENV" --trust "$TRUST"
kedgespec external-duty terms "$DUTY" --consumer "$DB"
# The authorized fulfiller verifies the real outcome and signs the returned subject.
kedgespec team sign --actor "$ACTOR" --role fulfiller --key "$KEY" \
  --environment "$ENV" --subject "$SUBJECT" --out proof.json
kedgespec external-duty fulfill "$DUTY" --consumer "$DB" --environment "$ENV" \
  --trust "$TRUST" --proof proof.json
kedgespec external-duty sweep --consumer "$DB"
kedgespec external-duty outbox --consumer "$DB"
# Only after a trusted operator sink has accepted this event ID
kedgespec external-duty ack "$EVENT" --consumer "$DB"
```

When upgrading an existing journal, check its provenance and retained receipts
before enrollment. A prior proof from another environment blocks enrollment.
Isolate mixed histories for operator review. Until enrollment, inspection,
deadlines and escalation continue to work, and fulfillment is disabled.
An exact retry returns the original decision even after key revocation.

Use sweep on startup
and periodically to record missed deadlines. The outbox preserves an event
until delivery is acknowledged. Deduplicate at the sink by event ID. An
acknowledgement leaves the duty open. Late proof retains the missed deadline.
Unmatched proofs are rejected until the original effect arrives. Retry only
the proof after verifying delivery of that effect. An identical proof is
idempotent across restarts. External delivery remains an operator integration.
