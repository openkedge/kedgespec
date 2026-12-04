# M20B — Release identity and distribution

The `0.9.0a3` candidate passed local build, install, semantic and formal
verification. Public readiness is `BLOCKED_CI`. As of December 4, 2026,
GitHub had zero qualifying runs for the exact successor SHA; the Linux
peer fixture also refused local execution on macOS. M19B remains scoped to
its separately tested native source pair.

| Identity | Source or observed status |
| --- | --- |
| Published `v0.9.0a2` GitHub prerelease | `b3d184e55c4417fe653f55357850a78f2870b612` |
| Former README source preview | `999458332fe0af330d4d258a235d06e0de65c8c6` |
| Reviewed post-M19B source before new packaging | `ebb6d0635691b714e896f26e54d89dc815a43d4e` |
| `0.9.0a3` candidate source and intended tag target | `ad0d4aeca3989eb4de3b5bbbe30f079a7c62ff69` |
| PyPI version endpoints | HTTP 404 for `0.9.0a2` and `0.9.0a3` |

The original version and its checksums remain tied to the published GitHub
assets. The successor assigns a new alpha version to the newer adapter and
release tooling. It retains the `acac-spec/0.8-draft` semantic baseline and
existing public registered action contract. The README points to the
published package. The installation guide identifies the separate
source-preview and contributor paths. [Published M18A release](https://github.com/openkedge/kedgespec/releases/tag/v0.9.0a2) · [Candidate notes](../releases/0.9.0a3.md)

## Artifact and regression results

Two clean detached builds from `ad0d4ae` produced byte-identical artifacts
on macOS arm64 with CPython 3.13.12, pip 26.3, build 1.6.1,
setuptools 84.1.0, wheel 0.48.0, packaging 26.4 and pyproject-hooks 1.3.3.
The archive audit verified package metadata, the 48 bundled schemas,
the SDK, examples, reference specification and portable kits. Twine
6.2.0 strict metadata validation passed. The generated files, build
manifest, dependency inventory and evidence are under `build/m20b-candidate`.

| Artifact | SHA-256 |
| --- | --- |
| `kedgespec-0.9.0a3-py3-none-any.whl` | `cc074c8cf5e06a51fe7e7bd2d225114701e2083f578367d78244ed4e260ad704` |
| `kedgespec-0.9.0a3.tar.gz` | `70628e82a2a36a838c402867a2bd355f59500c3f63471253847cc0e24e0cd6e4` |

Both artifacts passed clean core and optional-framework runs on Python
3.11.15, 3.12.13 and 3.13.9. The twelve reports include version, doctor,
workspace initialization and planning, Observe, Compile, Assure, registered
provider, local atomic restart and the separate allocation consumer.
The wheel's 219-test regression passed with zero skips, including Cedar
4.12.2, OPA 1.23.0, the OpenAI Agents SDK 0.26.2 and LangGraph 1.2.24.
Five portable profile commands, the independent Node 25.2.1 interchange
client, and the TLC 1.7.4, Z3 4.15.4.0 and bounded formal checks passed.
Frozen manuscript bytes and evaluated identities remain unchanged. The
reference checker verified all 71 Revision 7.1 checks. [M20A evidence](20a-reproducible-upstream-qualification.md)

The original disposable KedgeFlow workflow uses the public baseline
`abfe6a403f6bad56c49637b71c64d4ef64d6b69c`. Its exact-successor local
attempt exited `BLOCKED_ENVIRONMENT` at the non-root Linux peer fixture
check. The full hosted gate requires this job alongside the seven other
workflows. M20A exercised M19B on its original source pair with direct SQL
reads. The successor includes the adapter with that bounded classification.

## Maintainer commands after authorization

Publish a candidate branch at the exact source and dispatch each gate on
that branch. Verify its head before dispatch. The prep workflow then
validates all eight exact-source runs, rebuilds and uploads a verified
candidate for review.

```bash
set -euo pipefail
repo=openkedge/kedgespec
source=ad0d4aeca3989eb4de3b5bbbe30f079a7c62ff69
version=0.9.0a3
ref=codex/m20b-0.9.0a3
read -r -p "Type approve $source to push its qualification branch: " answer
test "$answer" = "approve $source"
git push origin "$source:refs/heads/$ref"
test "$(git ls-remote origin "refs/heads/$ref" | cut -f1)" = "$source"
for gate in ci specification-conformance interchange governed-frameworks extensible-execution operational-governance formal-verification kedgeflow-qualification; do
  gh workflow run "$gate.yml" --repo "$repo" --ref "$ref"
done
# Wait for all eight runs to finish with success before preparing the assets.
GH_TOKEN="$(gh auth token)" python tools/verify_public_release.py ci --commit "$source" --output /tmp/kedgespec-a3-ci.json
gh workflow run public-prerelease.yml --repo "$repo" --ref "$ref" -f version="$version" -f source_commit="$source"
```

Select the successful preparation run and verify its commit and downloaded
candidate before the explicit publication step.

```bash
read -r -p 'Verified preparation run ID: ' run_id
candidate=$(mktemp -d)
test "$(gh run view "$run_id" --repo "$repo" --json headSha,conclusion --jq '.headSha+" "+.conclusion')" = "$source success"
gh run download "$run_id" --repo "$repo" --name "verified-prerelease-$version" --dir "$candidate"
(cd "$candidate" && shasum -a 256 -c PUBLIC-SHA256SUMS)
tag=v0.9.0a3
read -r -p "Type approve $tag $source to create the tag and prerelease draft: " answer
test "$answer" = "approve $tag $source"
git tag -a "$tag" "$source" -m "KedgeSpec $version developer prerelease"
git push origin "refs/tags/$tag"
test "$(git ls-remote origin "refs/tags/$tag^{}" | cut -f1)" = "$source"
files=("$candidate/PUBLIC-SHA256SUMS")
while read -r checksum name; do files+=("$candidate/$name"); done < "$candidate/PUBLIC-SHA256SUMS"
gh release create "$tag" "${files[@]}" --repo "$repo" --verify-tag --draft --prerelease \
  --title "KedgeSpec $version" --notes-file "$candidate/RELEASE-NOTES.md"
gh release view "$tag" --repo "$repo" --json tagName,isDraft,isPrerelease,assets
read -r -p "Type publish $tag to publish the verified GitHub prerelease: " answer
test "$answer" = "publish $tag"
gh release edit "$tag" --repo "$repo" --draft=false --prerelease
```

PyPI requires separate approval and a maintainer-authenticated `twine
upload` of the identical wheel and source archive after `twine check
--strict`. The GitHub preparation workflow only uploads Actions artifacts.
