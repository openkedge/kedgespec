# Governed execution demonstration

Run from the repository root after installing the package.

```sh
kedgespec compile examples/governed-execution/governance.yaml \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/governed-execution/provider.yaml --unit sre --out build/target-contract
python examples/governed-execution/demo.py --out build/governed-execution-demo
kedgespec explain build/governed-execution-demo/reasoning.json
```

The demo approves and activates the same declaration used by the harness and native Cedar. The protected effect changes a SQLite-backed instance, increments its version and restart count, and produces a receipt tied to the admitted operation. The demonstration uses an admission-side test clock and ephemeral HMAC test issuer credentials. It covers stale evidence, prior authority revocation, changed state, substituted parameters, concurrent replay, a tenet update, unsupported reservation semantics and an unqualified KedgeFlow mapping.

The target's state database lives inside the temporary or explicitly selected output workspace. The provider interface is Python. Enrollment and out-of-band state changes in the demonstration are administrative fixture operations.
