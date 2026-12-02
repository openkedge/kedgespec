# Disposable brownfield walkthrough

Follow the [public workflow](../../docs/guides/brownfield-adoption.md) for manual review and approval. To reproduce the scripted fixture from this repository after installation, use a fresh output path.

```sh
python examples/brownfield-adoption/check.py --out /path/to/new-results \
  --opa /path/to/opa
```

Omit `--opa` for Cedar-only execution. The script compares local policy and catalog copies, records an attempt to apply without approval, approves exact fixture plans within a new workspace, and tests the authorization withdrawal.

For the additional SDK observation, install the explicit optional dependency and export the registered tool catalog. This constructs local SDK objects and never invokes them.

```sh
python -m pip install '.[agents-observe]'
python examples/brownfield-adoption/agents_catalog.py > tools-sdk.json
kedgespec import harness tools-sdk.json > subjects.json
```

Use the resulting harness import with the Cedar or Rego policy report in `kedgespec analyze`. [Qualification report](../../docs/milestones/11-brownfield-adoption.md)
