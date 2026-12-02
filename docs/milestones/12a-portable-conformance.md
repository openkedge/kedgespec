# M12A current-generation portable conformance

The reviewed baseline is `1481a34bd14da48286c1586c65df83eee69d346c`, KedgeSpec 0.8.0a4, `acac-spec/0.8-draft`. That checkout includes the distinct Revision 7.1 harness patch `24e9313` and retains the frozen Revision 7 publication identities. Baseline product tests passed 175/175 locally with CPython 3.13.9, Cedar 4.12.2, OPA 1.23.0, LangGraph 1.2.24, OpenAI Agents SDK 0.26.2, PyYAML 6.0.3 and jsonschema 4.26.0. The local runtime used the exact research dependency versions in the existing lock plus the two pinned framework versions. Unsupported native profiles remain documented in M10 and M11. [Research lock](../../eval/requirements.lock), [Publication freeze](09d-publication-freeze.md), [Remote qualification](10-distributed-operational-qualification.md), [Brownfield baseline](11-brownfield-adoption.md)

The baseline GitHub product, native preview, packaging and legacy portable jobs completed successfully. The separate disposable SQL job was still executing the protected native fixture during these checks. It is tracked separately from the regression gate. [Reference CI](https://github.com/openkedge/kedgespec/actions/runs/46805996882), [Legacy conformance](https://github.com/openkedge/kedgespec/actions/runs/46805996904), [Disposable SQL](https://github.com/openkedge/kedgespec/actions/runs/46805996770)

## Profiles and evidence

`acac-portable/0.2` exercises selected current-draft requirements. Protocol `acac-conformance/2` adds explicit category and request correlation. The response includes the same protocol and case ID. The legacy suite remains independently runnable as `acac-portable/0.1` over `acac-conformance/1`. [Legacy suite](../../conformance/README.md), [Current profile](../../conformance/current/profile.json), [Requirement traceability](../../conformance/current/requirements.json)

| Implementation | Claimed and passed | Outside the claim |
|---|---|---|
| Native KedgeSpec adapter | CORE, PROJECTION, TRUST and OBLIGATION-MODEL, 38 vector passes | 27 vectors for preservation, aggregate and reuse models |
| Internally developed independent Node adapter | CORE, PROJECTION, PRESERVATION-MODEL, AGGREGATE-MODEL and REUSE-MODEL, 48 vector passes | 17 vectors for native trust and obligation scenarios |

Pure vectors cover scoped mandates, precedence, unknown or mistyped facts, advisory-only tenets, conflicts, SCCs and coverage outcomes. Stateful vectors exercise concrete before/after preservation, witness decisions and durable local single-use, terminal holds, receipts, unknown liability, refusals, draining and recovery, along with obligation clocks and reuse. The preservation and aggregate adapters are abstract models. Their outputs carry no provider qualification. Actual fault injection, target observation, trusted storage, and failure domains have separate acceptance inputs. [Current vectors](../../conformance/current/vectors.json), [Operational requirements](../../conformance/current/operational.json)

A concrete edge can preserve a currently true condition even when that transition type may invalidate it elsewhere. The vectors exercise all seven classes, including required quantity increases and accounting epoch changes. A prior witness is insufficient for admission-time or atomic-target validation. Fresh revalidation is separately represented. Aggregate checks assert liability, credit and outcomes alongside the mode flag, so recomputing a watermark cannot hide an invalid transition. The finite cases check safety and favorable progress traces. Liveness remains conditional on the required recovery, fencing or capacity changes. [Preservation classes and Proposition 3](../../SPEC.md)

Both adapters consume scenario inputs only. Expected outcomes are explicit fixture assertions. The runner checks typed JSON, including nested values, and fails claims for missing, unsupported or incorrect observations. An unclaimed profile is reported separately. One pure vector permits conservative denial on insufficient evidence. The runner rejects an excessive-admission mutation. CI executes legacy, current-native and current-independent profiles in separate jobs.

## Run locally

```sh
python conformance/current/run.py --implementation kedgespec-local \
  --profile PROJECTION --profile TRUST --profile OBLIGATION-MODEL \
  --output current-native.json -- python conformance/current/kedgespec_adapter.py
python conformance/current/run.py --implementation independent-node \
  --profile PROJECTION --profile PRESERVATION-MODEL --profile AGGREGATE-MODEL --profile REUSE-MODEL \
  --output current-independent.json -- node examples/independent-core/current.mjs
```
