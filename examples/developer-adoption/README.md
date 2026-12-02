# Governance review in CI

The [non-deploying workflow](../../.github/workflows/governance-review-example.yml)
validates and normalizes the [concise declaration](governance.yaml),
compiles compatible Cedar and harness projections, checks their content
against reviewed hashes, runs current portable conformance, and uploads
the plan and authority witnesses. The PR summary flags a witnessed or
unknown authority expansion for governance reviewers.

To adapt it, copy the workflow and the
[ownership template](CODEOWNERS.example) into your governance repository.
Change the paths and team names. Require the workflow and code-owner review
in your protected branch rules. Restrict deployment to a separately
approved environment and require the owner to review the exact generated
plan, provider scope and artifact hashes before deploying. The example
has read-only access and never calls apply.

Run the checks locally with a core installation from the checkout root.

```sh
review=$(mktemp -d)
source=examples/developer-adoption/governance.yaml
providers=examples/cross-plane-sre/providers.yaml
execution=examples/governed-execution/provider.yaml
kedgespec compile "$source" --providers "$providers" --execution "$execution" --out "$review/generated"
hashes="$PWD/examples/developer-adoption/projections.sha256"
(cd "$review/generated" && LC_ALL=C shasum -a 256 *) > "$review/actual-projections.sha256"
diff -u "$hashes" "$review/actual-projections.sha256"
python conformance/current/run.py --implementation local-review --profile PROJECTION \
  --output "$review/conformance.json" -- python conformance/current/kedgespec_adapter.py
```

A fingerprint mismatch blocks the check. For an intended change, regenerate
into an empty directory, examine the policy, bindings, source map and
change plan, and update the fingerprints in the same reviewed pull
request.

```sh
(cd "$review/generated" && LC_ALL=C shasum -a 256 *) > "$hashes"
```

The hashes cover the generated outputs, including the source map and
manifest. Reviewers should compare source intent and scope independently.
An initial change without a tracked PR baseline is compared with an
explicit empty declaration. A manual workflow run compares the checked-out
revision with itself.
