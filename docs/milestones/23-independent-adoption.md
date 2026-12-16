# M23 — Independent adoption gate

Status `BLOCKED_INDEPENDENT_PARTICIPANTS`. The maintainer replay ran the
separate M21 allocation consumer from the installed `0.9.0a5.dev0` candidate
wheel. This run supplies an operational baseline for prospective participants.
Completion requires three actual independent users and authorization to
recruit them and collect their feedback.

## Separate consumer replay

The replay used CPython 3.13.9 in a fresh, offline environment with the
reviewed runtime dependencies. It kept the existing allocation application
code, operator pin and reviewed M21 composition identity. Changing the
candidate version selected by the public invocation was sufficient.
The existing public SDK surface covers descriptor and pin construction,
registry enrollment, compilation, governed operation construction and checks,
status and recovery, compatibility, and harness explanations.

Five prepared runs observed one winning allocation, one preserved unused
approval on capacity refusal, a historical receipt on response loss, and
verified release of the original liability. The run refused an enlarged
budget without matching qualification and a missing independent review.
The original-outcome receipt and duty remained traceable to their native
operation. The process-level and first-compilation timings measure a
prepared fixture. Human integration and recovery effort remain unmeasured.
From fixture entry, the median first registration took 7.13 ms, the median
first useful compilation took 15.98 ms, and the median first protected effect
took 52.64 ms. The respective ranges were 6.76–7.81 ms, 15.41–39.66 ms, and
52.18–78.91 ms.
[Separate allocation consumer](../../examples/independent-provider-trial/README.md#portable-composition-trial)
· [Five installed candidate replays](../../qualification/m22d/results/adoption-replay.json)

The concrete workflow issue was the separation between the artifact and
composition pins and the configuration needed to exercise them. The new
catalog, explicit enrollment command and compiled-profile inspection cover
that path for the M22 external adapter. Record whether those tools reduce
assistance before adding a broader SDK surface. The external package
profile, peer role setup and native freshness/lease boundaries should be
explained before participants attempt Assure.

## Design-partner protocol

Provide released or explicitly approved artifacts, their checksums and the
public documentation. Start timing when the participant receives those
materials. Capture the first successful install and first useful governance
result before sharing a maintainer run. Assign the path by the participant’s
need. Preserve unsuccessful outcomes and distinguish assistance, environment
setup and work on application code.

### Prepare a separate participant archive

Use a clean, approved KedgeSpec distribution. Keep the private M22 source
handoff and operational logs with the operator. In an environment with
the selected wheel installed directly from the distribution, set
`SOURCE` to the reviewed full commit and `DIST` to the release directory.
From the checkout containing the packet builder, run

```sh
set -eu
python tools/prepare_m23.py --distribution "$DIST" --source "$SOURCE" \
  --output participant.tar.gz > participant.tar.gz.sha256
shasum -a 256 -c participant.tar.gz.sha256
```

The builder checks the release identity, both artifacts and the installed
wheel digest, then exercises three proposed changes using the installed CLI.
The archive contains the original wheel and provider kit, four workspace
directories, a neutral exercise, a blank session record and checksums.
Only the facilitator needs the builder. Give each consenting participant
the same archive and supply its digest separately through an approved
channel. Record their first answer and any assistance before discussing
the result. Report a retest separately. The builder collects no feedback.

### Assign the exercise

| Persona | Exercise | Observable success |
| --- | --- | --- |
| Agent application developer | Use Observe with an existing agent case and inspect the advisory and mandatory decisions. If dispatch authority is required, compile one supported operation. | Can identify which result is advisory, when current native authority is required, and whether the first useful output was observed before any integration help. |
| Authorization or platform engineer | Use Compile on an exact enrolled profile and Assure a supported scenario. Add a mandatory reservation lease deadline or unmatched approval. | Finds the unsupported rule in source and explains the native deadline/authority boundary. Confirms unknown liability remains conservative and observes the authentic original effect or terminal proof. |
| Execution provider developer | Use catalog and enrollment tooling for the portable allocation exercise or the documented external profile. Change one supported enrollment field, compare the result, then recover one interrupted operation. | Separately verifies the provider artifact, compiled coverage, physical effect, original receipt and a recovery refusal. Records any integration code changes required. |

For each session collect participant-reported install success, first useful
result, elapsed integration effort, incorrect assumptions about authority,
unsupported capability needs, exact diagnostic usefulness and user-reported
defects. Request only sanitized outputs and obtain consent before collecting
them. The [existing feedback template](../../examples/independent-provider-trial/feedback.md)
can be used to capture tooling and documentation gaps.

**Acceptance.** Each of the three personas must perform the evaluation as an
independent user with an identified artifact and documented result. A replay
by a maintainer or fixture qualifies software behavior only. Record participant
results separately from disposable native and hosted qualification evidence.
