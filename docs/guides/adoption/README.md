# Install KedgeSpec 0.9.0a2

KedgeSpec is the reference implementation of Agent Controls as Code.
The developer prerelease was tested with CPython 3.11, 3.12 and 3.13.
Use a platform with a wheel for the pinned native Cedar dependency.
The commands below use a POSIX shell.

## Install

Use the [one-line quickstart](../../../README.md#quickstart) to install the
standalone CLI. If uv reports that its bin directory is missing from `PATH`,
run `uv tool update-shell` and open a new shell.

### Run the examples from source

Use a checkout and its Python environment to run the examples in this guide.

```sh
work=$(mktemp -d)
git clone https://github.com/openkedge/kedgespec.git "$work/kedgespec"
python3 -m venv "$work/venv"
. "$work/venv/bin/activate"
cd "$work/kedgespec"
python -m pip install .
kedgespec doctor
```

### Install from release artifacts

For a published release, download your choice of package distribution, the
examples bundle, and `SHA256SUMS` from the [KedgeSpec releases page](https://github.com/openkedge/kedgespec/releases).
Set `package` to the source archive if you want to build the package locally.

```sh
cd /path/to/downloaded/release-assets
release=$(pwd)
package=kedgespec-0.9.0a2-py3-none-any.whl
# package=kedgespec-0.9.0a2.tar.gz
examples=kedgespec-examples-0.9.0a2.tar.gz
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
python3 -m venv "$work/venv"
. "$work/venv/bin/activate"
python -m pip install "$release/$package"
python -m pip check
kedgespec --version
kedgespec doctor
tar -xf "$release/$examples" -C "$work"
cd "$work"
```

Expect `kedgespec 0.9.0a2` and ready checks for PyYAML, jsonschema,
native Cedar and the bundled authoring schema. Pip resolves public runtime
dependencies and the source archive's build dependencies. Work through the
examples from the extracted bundle. A source checkout, paid inference and
production credentials are unnecessary.

## Choose an adoption path

| Path | First useful result |
| --- | --- |
| [Observe existing governance](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/observe.md) | `AUTHORITY_DRIFT` for a visible restart tool whose native Cedar decision is `DENY` |
| [Compile one normative declaration](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/compile.md) | `READY_FOR_EFFECT_ADMISSION` and a `WITNESSED` contraction after the prohibition expands |
| [Assure protected execution](https://github.com/openkedge/kedgespec/blob/main/docs/guides/adoption/assure.md) | A refused proposal, a committed alternative, and a durable duty in each optional native framework fixture |

### Observe and Compile

```sh
review=$(mktemp -d)
sample=examples/brownfield-adoption
existing=examples/governance-lifecycle
kedgespec import cedar "$existing/existing.cedar" --bindings "$existing/bindings.yaml" > "$review/policy.json"
kedgespec import harness "$sample/existing-tools.yaml" > "$review/tools.json"
kedgespec analyze "$review/policy.json" "$review/tools.json" --inventory "$sample/inventory.json" --format text

kedgespec compile examples/developer-adoption/governance.yaml \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/governed-execution/provider.yaml --unit restart-adoption \
  --out "$review/compiled" > "$review/compile.json"
python -c 'import json,sys; print(json.load(open(sys.argv[1]))["deployment_status"])' "$review/compile.json"
```

Observe includes `AUTHORITY_DRIFT`. Compile prints
`READY_FOR_EFFECT_ADMISSION` and writes the Cedar policies, harness
bundle and execution contract.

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

To exercise both optional native framework paths, download the wheel
alongside the other assets. The Assure fixture uses a deterministic local
model substitute.

```sh
KEDGESPEC_WHEEL="$release/kedgespec-0.9.0a2-py3-none-any.whl"
python -m pip install "$KEDGESPEC_WHEEL[agents,langgraph]"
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
