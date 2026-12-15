# Install KedgeSpec

KedgeSpec is the reference implementation of Agent Controls as Code.
The developer prerelease was tested with CPython 3.11, 3.12 and 3.13.
Use a platform with a wheel for the pinned native Cedar dependency.
The commands below use a POSIX shell.

## Install

Get the wheel or source archive, the examples bundle and `SHA256SUMS`
from the GitHub release or the verified candidate directory.
For the `0.9.0a6.dev0` participant exercise, use the matching provider
kit in place of the examples bundle. It includes all the examples.
Use the source archive to build the package locally. [Release assets](https://github.com/openkedge/kedgespec/releases) · [Release qualification](https://github.com/openkedge/kedgespec/blob/main/docs/milestones/18a-public-release.md)

```sh
cd /path/to/downloaded/release-assets
release=$(pwd)
version=0.9.0a2  # For a candidate, use the version from its verified manifest.
package="kedgespec-$version-py3-none-any.whl"
# package="kedgespec-$version.tar.gz"
examples="kedgespec-examples-$version.tar.gz"
# For the development participant exercise instead, set
# examples="kedgespec-provider-kit-$version.tar.gz"
python3 - "$package" "$examples" <<'PY'
import hashlib
import sys
from pathlib import Path

expected = dict((name, digest) for digest, name in (
    line.split(maxsplit=1) for line in Path("SHA256SUMS").read_text().splitlines()
))
for name in sys.argv[1:]:
    actual = hashlib.sha256(Path(name).read_bytes()).hexdigest()
    if actual != expected[name]:
        raise SystemExit(f"Checksum mismatch for {name}")
    print(f"{name} verified")
PY

work=$(mktemp -d)
python3 -m venv "$work/venv"  # Use CPython 3.11, 3.12 or 3.13.
. "$work/venv/bin/activate"
python -m pip install "$release/$package"
python -m pip check
kedgespec --version
kedgespec doctor
tar -xf "$release/$examples" -C "$work"
cd "$work"
```

Expect `kedgespec` followed by the selected version and ready checks for PyYAML, jsonschema,
native Cedar and the bundled authoring schema. Pip resolves public runtime
dependencies and the source archive's build dependencies. Work through the
examples from the extracted bundle. A source checkout, paid inference and
production credentials are unnecessary.

## Source preview and contributor installation

Set `preview_revision` to the full, reviewed commit SHA you intend to test.
This installs a GitHub source snapshot. Record the commit with feedback.

```sh
uv tool install --python 3.13 "kedgespec @ https://github.com/openkedge/kedgespec/archive/${preview_revision}.tar.gz"
```

For contributor changes in a source checkout, use an isolated editable install.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
```

## Choose an adoption path

| Path | First useful result |
| --- | --- |
| [Observe existing governance](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/observe.md) | `AUTHORITY_DRIFT` for a visible restart tool whose native Cedar decision is `DENY` |
| [Compile one normative declaration](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/compile.md) | `READY_FOR_EFFECT_ADMISSION` and a `WITNESSED` contraction after the prohibition expands |
| [Assure protected execution](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/assure.md) | A refused proposal and a committed alternative in both native framework fixtures, plus an inspected OpenAI Agents SDK duty |

### Observe and Compile

```sh
review=$(mktemp -d)
sample=examples/brownfield-adoption
existing=examples/governance-lifecycle
kedgespec import cedar "$existing/existing.cedar" --bindings "$existing/bindings.yaml" > "$review/policy.json"
kedgespec import harness "$sample/existing-tools.yaml" > "$review/tools.json"
kedgespec analyze "$review/policy.json" "$review/tools.json" --inventory "$sample/inventory.json" --format text

declaration=examples/developer-adoption/governance.yaml
kedgespec compile "$declaration" \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/governed-execution/provider.yaml --unit restart-adoption \
  --out "$review/compiled" > "$review/compile.json"
python -c 'import json,sys; print(json.load(open(sys.argv[1]))["deployment_status"])' "$review/compile.json"

sed -e 's/revision: restart-1/revision: restart-2/' \
  -e 's/resources: instance-console/resources: [instance-console, instance-b]/' \
  "$declaration" > "$review/next.yaml"
kedgespec plan "$declaration" "$review/next.yaml" \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/governed-execution/provider.yaml --unit restart-adoption \
  --finite --review > "$review/plan.json"
python -c 'import json,sys; print(json.load(open(sys.argv[1]))["review"]["authority"]["contraction"])' "$review/plan.json"
```

Observe includes `AUTHORITY_DRIFT`. Compile prints
`READY_FOR_EFFECT_ADMISSION` and writes the Cedar policies, harness
bundle and execution contract. Planning the expanded prohibition prints
`WITNESSED` for the contraction in delegated authority.

### Assure and register a provider

The core examples need no framework dependencies.

```sh
python examples/extensible-governed-execution/demo.py > "$work/provider.json"
python examples/compositional-governance/demo.py > "$work/composition.json"
python - "$work" <<'PY'
import json
import sys
from pathlib import Path

work = Path(sys.argv[1])
provider = json.loads((work / "provider.json").read_text())
print(provider["missing_approval"], provider["reconciled"]["phase"], provider["resource"]["version"])
profile = json.loads((work / "composition.json").read_text())
print(profile["composition"]["status"], profile["alternative"], profile["revoked"])
PY
```

Expect `REQUIREMENT_OUTSTANDING HISTORICAL_RESULT 1` from the registered
provider and `QUALIFIED_ATOMIC_COMPOSITION EFFECT_COMMITTED APPROVAL_REVOKED`
from the composed restart. The reports include receipts, duties and
independently observed target state.

Install the optional framework extras from the same distribution to exercise
both native framework paths. The Assure fixture uses a deterministic local
model substitute.

```sh
python -m pip install "$release/${package}[agents,langgraph]"
kedgespec doctor --integration agents --integration langgraph
python examples/interoperable-agent-governance/demo.py --out "$work/assure" > "$work/assure.json"
kedgespec obligations --workspace "$work/assure/sdk" list --status pending
```

The Assure JSON reports `RESERVATION_INELIGIBLE` for the denied action,
a `COMMITTED` alternative, and one observed restart for each framework.
The SDK workspace shows one pending `health_verified` duty.

The framework extras are independently selectable as `[agents]` and
`[langgraph]`. Telemetry is available as `[telemetry]`. For the separate
OPA snapshot profile, provision OPA 1.23.0 and run
`kedgespec doctor --opa-binary /absolute/path/to/opa`.

## Installation and migration

If import fails, run `python -m pip check` and `kedgespec doctor` in the
active virtual environment. Check the Python version, platform, and Cedar
wheel availability. Export the bundled editor schema with
`kedgespec schema authoring > authoring.schema.json`.

Review the [0.9 migration guide](https://github.com/openkedge/kedgespec/blob/main/docs/guides/upgrade-0.9.md)
before opening an existing workspace. See the
[provider compatibility matrix](https://github.com/openkedge/kedgespec/blob/main/docs/interoperability/compatibility.md)
for qualified deployment boundaries.
