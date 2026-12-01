# Agent Controls as Code flagship

From a checkout, the sdist, or the example bundle, with the preview wheel installed:

```sh
kedgespec --version
python examples/agent-controls-as-code/demo.py --out build/preview
```

The example uses a local SQLite target and native Cedar. It needs no model API, cloud service, or production credentials. Use a new output directory for every run or omit `--out` to use a temporary workspace.

The declaration grants role-specific mandates, adds mandatory policies, guides choices with tenets, and reuses local modules for capacity and recovery. The example locks dependencies, emits agent and gateway projections, approves and deploys an exact plan, then starts three local clients. One initial capacity reservation wins. The others receive authoritative refusals and one replans to a smaller restart. Two protected effects create duties. The first operation reconciles a lost response through its original receipt. A tenet change invalidates preference support and a budget edit expands the limit. The example injects artifact drift, observes it and restores synchronization through an approved plan.

The console reports two capacity refusals, two durable duties, restored synchronization and the new limit of six. `demonstration.json` records `PASSED_LOCAL_FLAGSHIP` and `repaired: IN_SYNC`. Client scheduling and identity hashes can vary. Explore the artifacts with:

```sh
kedgespec budget --workspace build/preview/workspace inspect disruption
kedgespec obligations --workspace build/preview/workspace list --status pending
kedgespec drift --workspace build/preview/workspace
```

The fixture imports sibling examples and the adjacent modules directory. Extract the whole example bundle if those files are absent. If an output directory already has fixture state, choose a new path. If wheel installation reports Cedar unavailable, verify the interpreter and platform have a compatible cedarpy 4.12.2 distribution. [Developer quickstart](../../docs/guides/developer-preview.md)
