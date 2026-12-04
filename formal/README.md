# Formal verification

This suite follows *Agent Controls as Code: Declarative Governance for
Autonomous AI Systems* by Jun He and Deying Yu. The TLA+ models use the
reservation and single-use rules in [the execution implementation](../src/kedgespec/execution/)
and the reference transitions in [the reservation oracle](../eval/oracles.py)
and [the distributed composition checker](../eval/verify_distributed_composition.py).

## Run locally

Use Python 3.11 or newer and a JDK on `PATH`. CI uses Temurin 21.

```sh
python -m pip install . z3-solver==4.15.4.0
python formal/run_formal_checks.py --bounded-composition --report formal-evidence.json
```

On the first run the runner downloads TLC 1.7.4, verifies its SHA-256, and
caches the jar under `${XDG_CACHE_HOME:-$HOME/.cache}/kedgespec/formal/`.
For offline use, supply a local jar with `--tla-jar /path/to/tla2tools.jar`
or set `TLA_JAR`. The supplied jar must match the published pin. Add `--verbose` to see TLC's counterexample traces and
state counts. The runner exits nonzero for an unexpected outcome. Each TLC
mutant configuration selects its intended invariant so an unrelated TLC
failure cannot satisfy the control.

To check the emitted Cedar policy for a different stateless NIR document, run

```sh
python formal/smt/verify_nir_refinement_z3.py --governance path/to/governance.yaml
```

## Verification scope

- **Reservation draining.** TLC explores one budget and resource incarnation,
  two immutable eight-field reservation identities with quantities 1 and 2,
  capacities 0 through 3, and one authority revocation. Commit receipts can
  credit any positive quantity through the reserved quantity. Liability
  remains the full reserved quantity until release or reconciliation. `L`,
  `X`, the drain flag, and `W` are derived from the current holds and
  capacity. Physical occupancy is tracked separately. Lease expiry and
  operation-bound physical recovery are environmental steps, while fencing,
  terminal releases, revocation, and capacity updates are governance steps.
  TLC checks both reject and drain contraction policies. The transition safety
  checks cover arbitrary interleavings in this finite graph. Draining
  termination in Proposition 4 requires separate progress assumptions.
- **Split-store recovery.** TLC explores one revocation ID, two authority fence
  epochs (the model's `policy_epoch`), one mandatory semantic identity rollover,
  and one allowed replacement for
  the original logical intent. A second intent competes for the original
  evidence token. The channel retains up to one issued witness per operation
  and can deliver witnesses repeatedly in any order. The models cover recovery
  enabled and disabled. The exact crash window is represented by durable
  consumption in Store 1 and an in-flight transaction that has yet to insert
  in Store 2. Target crash clears that transaction while preserving durable
  state. Historical commits retain the epoch and barrier state at the
  commitment boundary so a later revocation does not invalidate them.
- **NIR-to-Cedar refinement.** Z3 compares symbolic NIR admission with the
  Cedar AST parsed from the running compiler's output, under complete, aligned
  inputs. It uses mathematical integers, Boolean values, and symbolic
  identifiers and sets. For set reasoning, every membership test, literal set
  element, and witness to unequal sets contributes an element to a finite
  support. Restricting a satisfying model to that support preserves the truth
  of every set predicate and yields concrete finite sets in the reported
  counterexample. The checks quantify over inputs to each given compiled
  policy set. The proof uses Cedar's comparison and authorization semantics in
  this fragment. Native Cedar request integers have signed 64-bit
  representation, and the repository's bounded refinement evaluation also
  exercises the native evaluator. Partial evidence, requirements,
  obligations, and stateful provider behavior are outside the SMT check.

## Paper-to-check mapping

| Check | Paper result or boundary exercised |
| --- | --- |
| `ReservationDraining.TypeOK` | Proposition 4 and §7.2 reservation state and quantity domain |
| `AdmitSafety` | Proposition 4 (16)(i) and Corollary 4 (2), fresh admission disabled during draining |
| `NormalModeBound` | Proposition 4 (16)(v) and Corollary 4 (2), physical and accounted normal-mode bounds |
| `DrainingModeBound` | Corollary 4 (2), physical occupancy bounded by accounted liability, with the Proposition 4 watermark |
| `RejectModeBound` | Corollary 4 (1), global bound under reject-mode contraction |
| `UnknownReleaseRequiresFence`, `ReservationDraining.FenceCommitDisjointness` | Proposition 4 and Corollary 4, terminal reconciliation and physical correspondence |
| `NonExpansion`, `NoDrainLoad` | Proposition 4 (16)(ii)–(iv) and Corollary 4 (2), action safety and fixed-capacity draining monotonicity |
| `SingleUseExclusivity`, `CommitBinding` | Theorem 1 (C1, C4) and Theorem 2 (E2, E4b), operation, evidence, epoch and semantic-identity binding |
| `NoStaleEpochCommit`, `BarrierAcknowledged` | Lemma 1 preservation premise for the modeled revocation and semantic-identity edges, Theorem 1 (C3–C4), and Theorem 2 (E4b) Option A barrier |
| `LogicalIntentAtMostOnce`, `SplitStoreRecovery.FenceCommitDisjointness`, `ReissueRequiresPolicyAndFence`, `BurnedTokenFailClosed` | Theorem 2 split-store qualification and §7.1 Verify-Fence-Reissue, including lost in-flight commits |
| Unbounded §11.1 refinement and finite-set extension | Corollary 2 and §11.1, admissibility equivalence for emitted policies including mandate union, default deny, requirements imposed by `MUST`, and prohibition precedence |
| Tenet edit | Corollaries 1 and 3, syntactic tenet independence and identical mandatory Cedar artifacts after reversing the tenet |
| H1 dropped, H2 threshold tightened, H1 exception dropped, M1 selector relaxed | §11.1, witnesses to authorization drift or discretion loss under the four deterministic policy defects |
| T1 hardened | Corollaries 1 and 3 and §11.1, a witness to discretion loss when a preference leaks into mandatory authorization |

The split-store model exercises the epoch and semantic-identity conditions of
Lemma 1 and Theorems 1–2 for this boundary. Other preservation classes and
provider qualification premises remain part of the paper's assumptions.

The JSON report binds Java, TLC and Z3 identities, model and configuration
SHA-256 values, exhaustive results, named mutant outcomes and observed
traces. The separate bounded composition gate records Models A and B and
their mutant controls. Those finite models do not establish refinement
of the new single-store configuration provider. That boundary is
exercised by the native concurrent and rollback regression.

## Local atomic requirement composition

`AtomicRequirementComposition` checks a finite abstraction of two possible
operations sharing one unit of capacity. Approval is exact and single-use.
The commit captures current authorization, target identity, reservation and
freshness. Failure before SQLite commit is modeled as stuttering. Queries
may recover a lost acknowledgment. Verified recovery or terminal fencing can
free liability. The historical receipt and commit-triggered duty persist.

Four negative controls remove the approval check, accept stale evidence,
release unresolved liability, or consume approval outside the atomic
transition. Each must fail its named invariant. This model uses symbolic
epochs and freshness and abstracts the native Cedar and database engines.
The native composition tests check the actual transaction, clocks, receipt
and independently observed target state. The existing bounded split-store
models and Z3 refinement checks retain their original scopes.

## External effect delivery

`ExternalEffectDelivery` models two native outbox events and one subscriber.
Effect publication and its time sample occur together. Reading the next
position and losing a connection leave durable state intact. KedgeSpec
persists the trigger before acknowledging the position. TLC checks cursor
and duty invariants and catches early acknowledgement and observation-time
deadline mutants. The model assumes ordered native delivery and an
authenticated original outcome. The PostgreSQL and consumer fault campaigns
exercise those boundaries. The existing split-store models still represent
consumption and reissue contracts that the external provider cannot refine.

### Registered composition

`RegisteredComposition` checks reviewed readiness, a common writer, exact
operation binding and the presence of both receipt and duty after commit.
Four mutants bypass one of those conditions. The existing
`AtomicRequirementComposition` model continues to check mandatory approval,
fresh evidence, atomic consumption and preserved liability. The allocation
provider campaign maps those transitions to its protected SQLite transaction
and verifies target state independently. The abstract checks are scoped to
these transition assumptions. [Registered composition report](../docs/milestones/21-portable-requirement-composition.md)
