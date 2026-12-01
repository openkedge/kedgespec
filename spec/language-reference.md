# Concise YAML authoring v0.8

The frontend declares `api: kedgespec/v0.8`, `kind: governance`, a unit and a revision. It lowers into canonical NIR v0.2, or v0.6 when declaring budgets or durable duties. Versioned NIR JSON and YAML remain direct inputs. YAML authoring has no runtime evaluator of its own.

```yaml
api: kedgespec/v0.8
kind: governance
unit: example
revision: local-restart-1
actions: [restart_instance, delete_customer_data]
facts:
  unhealthy: boolean
mandates:
  - id: repair
    match: {principals: sre, actions: restart_instance, scopes: isolated}
    when: fact.unhealthy
hard_policies:
  - id: protect-data
    match: {actions: delete_customer_data}
    must_not: true
tenets:
  - id: local-first
    advice: Consider the local repair first.
```

Selectors take strings or lists for principals, actions, resources and scopes. An omitted dimension is a wildcard. A mandate declares MAY. A hard policy specifies exactly one of `must` or `must_not`, with optional `when` on either rule. A tenet uses `prefer` or `avoid` and `over` for a structured preference, and can include `when`, `unless`, `advice` and `deviation_justification`. A duty uses `after`, `outcome`, `within`, `responsible` and `on_violation`. To request durable verification, declare `escalate_to` for the supported target recovery profile. Durations accept positive exact seconds or suffixes `s`, `m`, and `h`.

Expressions use Boolean names `true` and `false`, scalar literals, `fact.NAME`, `action.type`, `action.principal`, `action.scope`, `resource.id`, parentheses, `not`, `and`, `or`, comparisons and homogeneous literal membership lists. Comparisons use NIR types. Function calls, general arithmetic, attribute chains, arbitrary expressions and executable YAML tags are outside the grammar. Built-in actions and locally declared action labels are available to selectors. An action label alone establishes no provider capability.

Requirements are typed rows under `require`. Use `fresh_evidence` with fact, source and age, `reservation` with a shared budget, unit and quantity, `target_precondition` with a predicate, or `approval` with an approval type and authority. Provider coverage still determines execution readiness. See the [working aggregate module](../examples/agent-controls-as-code/modules/autonomous-sre.yaml) and [reference semantics](aggregate-governance.md).

Validation points at the authored file and rule span where available. `compile` writes `source.map.json` with each rule's module, authored range and syntax, normalized rule and generated artifact references. Keep that sidecar with a copy of the authored source when an audit needs original wording. `fmt` prints deterministic YAML and only writes with `--write`. Its YAML serialization preserves values and discards comments and hand formatting. A formatting change to an imported file changes its locked bytes, so review and update its lock explicitly.

[Module composition and locks](module-composition.md) · [Developer guide](../docs/guides/developer-preview.md)
