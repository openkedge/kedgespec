# Bring a governed operation to both frameworks

The host supplies a [GovernedOperations](../../src/kedgespec/adapters/governed.py)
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

The [allocation adapter](../../examples/independent-provider-trial/allocation_trial/adapter.py)
uses an existing registered action and passes only units to the SDK. New
framework tools can start with this shape. The restart adapter keeps the
existing candidate and credential calling convention. Run the conformance
exercise in a fresh environment with the development wheel and the agents and
langgraph extras installed.

## Review an offline wheel

```bash
export KEDGESPEC_MIRROR="$PWD/build/provider-mirror"
python -m pip wheel --no-deps -w "$KEDGESPEC_MIRROR" examples/independent-provider-trial
wheel=$(find "$KEDGESPEC_MIRROR" -name '*.whl' -print -quit)
shasum -a 256 "$wheel"
# Compare to the independently reviewed digest before installation.
test "$(shasum -a 256 "$wheel" | cut -d ' ' -f 1)" = "$APPROVED_SHA256"
python -m pip install --no-index --no-deps "$wheel"
kedgespec providers qualify "$(basename "$wheel")" --sha256 "$APPROVED_SHA256" \
  --module allocation_trial.conformance > provider-report.json
```

Qualification executes trusted installed package code in an isolated Python
interpreter. Use a disposable runner without service credentials. Python
isolation does not sandbox arbitrary plugins. Only this explicit step runs
the provider module. The module emits a JSON object with provider, profile,
pin and passed. Read the report and inspect the implementation before accepting
its statements. This is maintainer evidence. Independent qualification requires
another author and their results. Missing required scenarios exit 3 and cannot
be locked. The catalog covers parameter checks, denial, commit, original
receipt, one duty, refusal of an unsupported composition and both frameworks.

Use the reviewed report ID as PACKAGE_PIN. In a copy of a v0.8 workspace run

```bash
kedgespec lock governance.yaml --providers providers.yaml --execution execution.yaml \
  --package-pin "$PACKAGE_PIN"
kedgespec plan --workspace . --review --format text
```

A normal lock refresh retains the package set. To replace a pin include
--upgrade-packages and repeat --package-pin for the full desired set. Mirror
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

```bash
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

The consumer must be scoped to the enrolled environment. Use sweep on startup
and periodically to record missed deadlines. The outbox preserves an event
until delivery is acknowledged. Deduplicate at the sink by event ID. An
acknowledgement leaves the duty open. Late proof retains the missed deadline.
Unmatched proofs are rejected until the original effect arrives. Retry only
the proof after verifying delivery of that effect. An identical proof is
idempotent across restarts. External delivery remains an operator integration.
