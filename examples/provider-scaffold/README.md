# Provider scaffold

The example explicitly installs a trusted OPA adapter, extends its capability and trust declaration with a local provider identity, prepares a native projection, and returns a structured snapshot judgment. Its manifest leaves the effect action registry empty. The program prints the provider contract, verified artifact identity, assumed observation boundary and scenario-level qualification.

```sh
python examples/provider-scaffold/demo.py --binary /path/to/opa
```

The binary must report OPA 1.23.0. For an independent provider, replace the implementation behind `compile`, `prepare` and `authorize` with that provider's interfaces. Declare exact supported profile and action ranges and use the lifecycle contract when the provider participates in installation. Add provider-native scenarios that exercise uncovered inputs, approval, failures and provenance at the actual boundary. The scaffold's local preparation validates a native artifact. Its report covers snapshot authorization only. Executable providers are enrolled in a trusted program by explicit configuration. [Provider development](../../spec/provider-development.md), [Portable vectors](../independent-core/README.md)
