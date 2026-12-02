# Get started with KedgeSpec

| Your work | Quickstart | First useful result |
| --- | --- | --- |
| Security or governance review | [A · Observe](observe.md) | A replayable discrepancy between exposed tools and native gateway decisions |
| Platform engineering | [B · Compile](compile.md) | Native authorization and harness projections plus a machine-readable change review |
| Agent development | [C · Assure](assure.md) | A governed native tool call, an actual local effect, and a durable duty |

## Install

Use a KedgeSpec source checkout or an unpacked source distribution with
the examples. Run the commands in a shell from its root. The product CI
matrix targets CPython 3.11–3.13. A supported OS and architecture need a
wheel for the pinned native Cedar dependency. The quickstarts use a
POSIX shell and disposable directories.

```sh
python3 --version
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
kedgespec --version
kedgespec doctor
```

The core installation includes PyYAML, jsonschema, and native
`cedarpy==4.12.2`. Cedar is required for the supported gateway and compile
paths. Install only the extra for the framework you use. The Assure
quickstart exercises both.

| Integration | Setup |
| --- | --- |
| OpenAI Agents SDK 0.26.2 | `python -m pip install '.[agents]'` |
| LangGraph 1.2.24 | `python -m pip install '.[langgraph]'` |
| OPA 1.23.0 | Provision the matching native executable and check it with `kedgespec doctor --opa-binary /absolute/path/to/opa` |
| Telemetry | `python -m pip install '.[telemetry]'` if your app exports telemetry |

`kedgespec doctor` reports platform, installed versions, bundled editor
schema availability, and selected optional runtimes. Use
`kedgespec doctor --integration agents --integration langgraph` after adding
the framework extras. OPA is optional for these tasks.

## Installation or authoring problems

- **Python or command unavailable.** Check the interpreter version before
  creating the virtual environment. Activate the environment and retry
  with `python -m kedgespec doctor` if the console command is off PATH.
- **The installer cannot resolve Cedar or load its extension.** Check your
  interpreter, OS, and CPU architecture. Use CPython 3.11–3.13 on a
  platform with the pinned native wheel and reinstall. Run
  `python -m pip check` in the same environment to inspect dependencies.
- **A framework or OPA is missing.** Run the relevant doctor check.
  Select the documented extra or pass the version-pinned executable.
- **Editor completion is missing.** The example YAML references the bundled
  schema. For a copied declaration, run
  `kedgespec schema authoring > authoring.schema.json` and point the editor's
  YAML schema setting at that local file. `kedgespec validate FILE` checks
  rules, expressions, and module inputs.
- **A module import fails.** Check the import location and the module's
  declared input names and types. Review changed dependencies before
  running `kedgespec lock FILE --providers CONFIG` with the matching
  execution configuration if one is in use.

For a real deployment, start with its
[qualified capabilities](../../interoperability/compatibility.md).
[Design-partner packages](../../adoption/design-partners/README.md) provide
tasks and exit criteria for existing installations.
