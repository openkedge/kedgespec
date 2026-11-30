# Governance lifecycle demo

From the repository root after installation, run:

```sh
python examples/governance-lifecycle/demo.py --out build/lifecycle-demo
kedgespec explain build/lifecycle-demo/reasoning.json
```

Use a fresh output location for each run. The demo writes the workspace, saved plans, drift report, brownfield witnesses and mixed-plane reasoning records. It exercises actual local Cedar and harness loading. The deployed and inspected provider artifacts can be found under the workspace's `.kedgespec/releases/` directory.

The demo verifies initial authorization and explicit prohibition, a discretionary guidance update, a stricter mandatory limit applied to an older proposal, out-of-band artifact drift followed by reviewed reconciliation, stale-plan rejection, unsupported operational semantics, and finite brownfield witnesses.

The brownfield sample deliberately exposes a delete tool that the gateway prohibits. It also omits a failover tool that the gateway permits when unhealthy. The declarations specify no expectation of gateway mirroring, so the findings are potential authority drift and potential autonomy loss. The witnesses include the action, fact and determining rules.
