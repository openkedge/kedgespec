# Independent capacity allocation trial

For the M23 participant packet, follow the
[two-framework exercise](../../docs/guides/provider-portability.md) with
provider wheel 1.1.1 and the packet's own KedgeSpec wheel. The test loses
one successful response in each framework and queries the original receipt.
Keep this environment for the participant exercise. The M18B and M21
commands below reproduce earlier trials in their own environments.

## Historical M18B trial

Register `resource.allocate_capacity@1` using the qualified KedgeSpec
`0.9.0a2` package. This standalone consumer performs local allocations
against a disposable SQLite database. It uses no model, service account,
production credential, cloud resource or repository-relative KedgeSpec
import. The recorded trial was run by a maintainer. Independent
participant feedback requires separate authorization.

## Install the consumer outside the KedgeSpec checkout

Get `kedgespec-m18b-allocation-trial.tar.gz` and the qualified M18A wheel.
Set `assets` to their absolute download directory. The wheel SHA-256
below is for the reviewed M18A source
`b3d184e55c4417fe653f55357850a78f2870b612`.

```sh
assets=/absolute/path/to/downloaded/assets
trial=$(mktemp -d)
tar -xf "$assets/kedgespec-m18b-allocation-trial.tar.gz" -C "$trial"
cd "$trial/examples/independent-provider-trial"
python3 -m venv .venv
. .venv/bin/activate
wheel="$assets/kedgespec-0.9.0a2-py3-none-any.whl"
python - "$wheel" <<'PY'
import hashlib
import sys
from pathlib import Path

expected = "b2da004446876fd0c8b5db4919d29633b6ccc28e8e2a69b968ce08199653975a"
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != expected:
    raise SystemExit("Wheel checksum mismatch")
PY
python -m pip install "$wheel"
python -m pip check
kedgespec --version
unset PYTHONPATH
```

Use CPython 3.11–3.13 on a platform with the pinned Cedar wheel.
The run was recorded with CPython 3.13.9. A source-archive installation
of the same version is also accepted by the consumer.

## Review, run and inspect

```sh
python -m allocation_trial plan > review.json
cat review.json
printf '%s\n' 'Review the action, provider artifact, requirement set and qualification basis. Paste the approved pin.'
IFS= read -r approved_pin
python -m allocation_trial run --approved-pin "$approved_pin" --out session > session-result.json
```

The plan supplies the descriptor, provider manifest, qualification and
exact pin. The operator reviews the bounded
[qualification basis](allocation_trial/qualification-basis.json),
[governance](allocation_trial/governance.json), projection configuration
and provider artifact before selecting the pin. Registration with a
different pin is rejected. The separately enrolled operation approver
authorizes high-impact allocations during the run.

Inspect `session/trial.json`, `session/original-operation.json` and the
generated projections. The task uses three test pools, two independently
enrolled schedulers, and a seven-unit physical ceiling.

| Task | Expected observation |
| --- | --- |
| Discover scope and compare candidates | The harness finds both delegations and prefers the priority pool. |
| Try an excessive per-pool allocation | Native Cedar reports `CEDAR_DENIED` with the determining rule `pool-hard-limit`. |
| Compare the preferred and admissible alternative | The four-unit preferred request needs exact approval. The ordinary two-unit allocation commits. |
| Approve two four-unit requests and contend | One commits and consumes its approval. Capacity refuses the other and leaves its approval unused. Independently observed usage reaches six of seven units. |
| Lose the response and reconcile | The provider reconstructs the original request from the client record with the same binding, retrieves the identical receipt and rejects a different digest using the same ID. |
| Release only completed work | Missing proof and another job's valid proof both fail. The enrolled verifier's exact proof releases four units, satisfies the linked duty and leaves the historical receipt available. |
| Request registered freshness and shared reservations | The normative freshness and accounting declarations are rejected. The combined declaration is rejected too. |

The application owns its HMAC observation and job-completion envelopes,
its physical capacity check, the SQLite transaction and the duty and
receipt tables. Qualification uses `accounting: none` and covers exact
approval for this registered action. The current SDK cannot register
the app-specific checks as normative freshness or shared reservations.
The fixture uses a local trusted clock and trusted SQLite owner. It
demonstrates one recovery outcome and has no external escalation
consumer or cross-host coordination.

## Independent participant exercise

Start a timer when you receive the exercise. Record the install,
registration, compilation and first protected effect before opening
the maintainer's result. Change one supported field in the policy or
descriptor, review a fresh pin, and repeat. Then try adding a typed
freshness or reservation requirement and record the exact refusal.
Trace the recovered receipt to the original operation and its duty.
The [feedback template](feedback.md) captures problems and assistance.

Share only sanitized reports with consent. Keep the SQLite file,
fixture credentials and any local context private.

## Portable composition trial

The historical M21 trial uses the `0.9.0a4.dev0` development wheel and the bundled
`composition-governance.json`. Use a fresh environment outside the source
checkout. Set `assets` to the directory containing the verified M21 build.

```sh
trial=$(mktemp -d)
python3 -m venv "$trial/venv"
. "$trial/venv/bin/activate"
python -m pip install "$assets/kedgespec-0.9.0a4.dev0-py3-none-any.whl"
tar -xf "$assets/kedgespec-examples-0.9.0a4.dev0.tar.gz" -C "$trial"
cd "$trial/examples/independent-provider-trial"
python -m allocation_trial --composition --expected-version 0.9.0a4.dev0 plan > review.json
cat review.json
IFS= read -r approved_pin
IFS= read -r reviewed_composition
python -m allocation_trial --composition --expected-version 0.9.0a4.dev0 run \
  --approved-pin "$approved_pin" --reviewed-composition "$reviewed_composition" --out trial
```

The first input is the operator installation pin shown as `pin`. The second
is the reviewed composition ID shown as `qualification.composition.id`.
Review the declared mandate, freshness, accounting, duty and pinned provider
before entering them. Expect `QUALIFIED_ATOMIC_COMPOSITION`, one winner for
the contending requests, `HISTORICAL_RESULT` for the lost reply and
`RELEASED` after verified completion. The losing approval remains unused.
The read-only fixture observer confirms allocations, versions and duties
independently of the invocation responses. The process refuses an enlarged
budget without matching qualification and reports an unknown outcome when
an original receipt is absent. [M21 report](../../docs/milestones/21-portable-requirement-composition.md)
