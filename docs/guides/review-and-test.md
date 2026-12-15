# Test a policy and review a release

Use data files in the repository. A suite contains unique names, v0.2 cases and
nonempty expectations. The first proposal's verdicts and ordered obligation
verdicts are checked independently. A failed assertion exits 1, invalid input
exits 2 and success exits 0. Missing evidence can be the expected outcome.

```sh
demo=examples/developer-adoption
kedgespec test "$demo/governance.yaml" "$demo/tests.yaml"
kedgespec test "$demo/governance.yaml" "$demo/coverage-tests.yaml" \
  --providers "$demo/providers.yaml" --unit restart-adoption
kedgespec test examples/multi-agent-governance/governance.json \
  examples/multi-agent-governance/native-tests.yaml --unit fleet \
  --providers examples/cross-plane-sre/providers.yaml \
  --execution examples/governed-execution/provider.yaml --profile disposable-restart
```

The last command provisions a fresh temporary SQLite writer. Native steps run
in order in one suite. The fixture enrolls synthetic workloads and attests
health observations at the test clock. It checks reservation, actual execution
and committed duty states. Use offline traces for historical deadline semantics.
No credentials or production targets are needed.

## Review both input sets

```sh
kedgespec review --base "$BASE/$demo" --workspace "$demo" --out private.json > summary.json
kedgespec plan --workspace "$TARGET" --finite --review --out target.json --format text
kedgespec review --against summary.json --plan target.json
kedgespec show target.json
```

The first command independently resolves each workspace, including its lock
and execution profile. Only the summary is suitable for uploading. A coverage
gap exits 3. The private report contains normalized rule differences, line
numbers, evidence changes, witnesses and bounds. An unknown direction needs
manual review. The search stops at 256 cases. Supply a replayable case with
`--witness FILE`. Tenets can change without expanding authorization.

The PR cannot attest to active state, local capacity or duties. Inspect the
fresh plan on the operator host. A changed fingerprint exits 3 and lists the
differing inputs. A blocked or recovery-required plan also exits 3.
For a [gateway workspace](gateway-lifecycle.md), use the saved output of
`kedgespec binding plan` for the same offline show and review commands. Obtain a new review for those inputs. Even a matching
fingerprint still requires approval of the exact deployment plan.

Set KEDGESPEC_WORKSPACE to the repository-relative workspace path. Use a
dedicated protected runner labeled kedgespec-operator with a trusted installed
CLI, gh, jq and persistent KEDGESPEC_TARGET directory. Require designated
reviewers and default-branch-only access to the kedgespec-deployment
environment. Dispatch governance-deploy with the successful review run
number and the target plan ID after reading the private plan. It downloads
only the summary, regenerates the plan and refuses a mismatch. Treat PR
artifacts as untrusted input. The protected operator and environment are the
trust boundary. Local explicit approval records operator intent.
