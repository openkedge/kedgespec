# Compositional governance

Three enrolled clients share five units of disposable restart capacity. An
urgent restart needs three units and a separate operator decision. An
alternative can use one unit under its own mandate. Each committed restart
updates an isolated SQLite resource and creates a receipt and recovery duty.

Run from the source distribution or extracted examples bundle after installing
the candidate wheel or source distribution into a virtual environment.

```sh
python examples/compositional-governance/demo.py
```

Expect the preferred candidate to report `REQUIREMENT_OUTSTANDING`, the
alternative to report `EFFECT_COMMITTED` and exactly one concurrent request to
reserve three units. The operator revokes that winning grant and reconciliation
fences the original restart. Another approved candidate commits after a
tenet-only revision. The fixture drops its reply, recovers the original
receipt and counts exactly one duty for it. A separate read-only SQLite
connection observes the two actual mutations. The demo concludes with an
unsupported configuration which blocks activation.

Compile the source and inspect its static composition report.

```sh
review=$(mktemp -d)
kedgespec compile examples/compositional-governance/governance.json \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/compositional-governance/provider.json \
  --unit sre \
  --out "$review/compiled" > "$review/compile.json"
python -c 'import json, sys; print(json.load(open(sys.argv[1]))["execution"]["composition"])' "$review/compile.json"
```

The report should show `QUALIFIED_ATOMIC_COMPOSITION` at
`sqlite_restart_commit`. The source uses existing NIR requirements. Manage
enrollment and grant decisions from an operator-controlled host. See
[admission and recovery](../../docs/interoperability/compositional-execution.md)
and the [public registration exercise](../../docs/adoption/design-partners/custom-provider.md)
for the separate custom action path.
