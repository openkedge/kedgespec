# Publish the verified 0.9.0a2 candidate

The product source and intended tag are fixed for this prerelease. The
release tooling and updated public notes live in the M18A control
revision. The package, source archive and companion bundles come from
the product source. Both commits are named in
`public-release-manifest.json`.

## Prepare an artifact set

The locally verified candidate is available in `build/m18a-verified-candidate`.
Use it directly after checking `PUBLIC-SHA256SUMS`, or dispatch the workflow
from the same reviewed release-control commit to prepare a hosted candidate.
The local `build/m18a-release-control.bundle` contains that control commit.
After approval, maintainers can make the control revision reachable on GitHub
with the following commands. This branch carries the release tooling and docs.

```bash
set -euo pipefail
control_ref=codex/m18a-release-control
git bundle verify build/m18a-release-control.bundle
git fetch build/m18a-release-control.bundle "refs/heads/$control_ref"
control_sha=$(git rev-parse FETCH_HEAD)
read -r -p "Type approve $control_sha to push the reviewed release control: " approval
test "$approval" = "approve $control_sha"
git push origin "$control_sha:refs/heads/$control_ref"
```

With the workflow available in GitHub Actions, dispatch it from the
reviewed M18A branch. The workflow has read-only repository and Actions
permissions. It confirms the eight product workflows at the requested
source, builds from two clean checkouts, verifies the distributions, and
installs them in the supported matrix before uploading a verified
candidate. Set the branch or tag that contains the reviewed M18A tooling.

```bash
set -euo pipefail
repo=openkedge/kedgespec
version=0.9.0a2
source=b3d184e55c4417fe653f55357850a78f2870b612
control_ref=codex/m18a-release-control
control_sha=$(gh api "repos/$repo/commits/$control_ref" --jq .sha)

gh workflow run public-prerelease.yml --repo "$repo" --ref "$control_ref" \
  -f version="$version" -f source_commit="$source"
gh run list --repo "$repo" --workflow public-prerelease.yml --event workflow_dispatch \
  --json databaseId,headSha,status,conclusion,url
```

Choose the run ID for that dispatch and confirm its control revision.
Use a new candidate directory.

```bash
read -r -p 'Reviewed workflow run ID: ' run_id
gh run watch "$run_id" --repo "$repo" --exit-status
test "$(gh run view "$run_id" --repo "$repo" --json headSha --jq .headSha)" = "$control_sha"
candidate=$(mktemp -d)
gh run download "$run_id" --repo "$repo" --name "verified-prerelease-$version" --dir "$candidate"
(cd "$candidate" && shasum -a 256 -c PUBLIC-SHA256SUMS)
python3 - "$candidate/public-release-manifest.json" "$source" "$version" "$control_sha" <<'PY'
import json
import sys
from pathlib import Path

manifest_file, source, version, control = sys.argv[1:]
manifest = json.loads(Path(manifest_file).read_bytes())
expected = {
    "status": "READY_FOR_PUBLIC_PRERELEASE",
    "source_commit": source,
    "version": version,
    "release_control_commit": control,
    "intended_tag": f"v{version}",
}
for key, value in expected.items():
    if manifest[key] != value:
        raise SystemExit(f"Unexpected candidate {key}")
print(f"Verified candidate {version} at {source} with release control {control}")
PY
```

Review `ci-gates.json`, `distribution-audit.json`, the installation
reports and the release notes. Use the same checks on a candidate
assembled by the documented local process. Seek explicit maintainer
approval of the exact source and checksums before creating the public
tag or release.

## Reproduce the distributions locally

Run from the reviewed release-control checkout with Python 3.13.12. Use
a fresh build directory. Two builds on the same platform and toolchain
must produce identical files. Builder inventory records the platform for
each artifact set.

```bash
set -euo pipefail
control=$(pwd)
source=b3d184e55c4417fe653f55357850a78f2870b612
version=0.9.0a2
stage=$(mktemp -d)
python3.13 -m venv "$stage/builder"
builder="$stage/builder/bin/python"
test "$("$builder" -c 'import platform; print(platform.python_version())')" = 3.13.12
"$builder" -m pip install pip==26.3 build==1.6.1 packaging==26.4 pyproject-hooks==1.3.3 setuptools==84.1.0 wheel==0.48.0
for attempt in primary repeat; do
  git clone --no-checkout "$control" "$stage/$attempt"
  git -C "$stage/$attempt" checkout --detach "$source"
  (cd "$stage/$attempt" && "$builder" tools/prepare_release.py --no-isolation --output "$stage/$attempt-artifacts")
done
"$builder" tools/verify_public_release.py distribution --commit "$source" --version "$version" \
  --source "$stage/primary" --directory "$stage/primary-artifacts" --rebuild "$stage/repeat-artifacts" \
  --output "$stage/distribution-audit.json"
```

For a local candidate, run the exact-source CI check, the wheel and source
install jobs and their optional Assure checks on CPython 3.11–3.13, and the
metadata and frozen research checks using the same commands as the workflow.
Then run its assembly command. Assembly requires the checksummed
distributions and all twelve installation reports.

## GitHub prerelease after approval

Use Bash with `gh` and Git authenticated as a maintainer. Run from the
repository with its GitHub remote configured. Set `candidate` to the
already verified directory and retain the same source and version. For the
local candidate, set `candidate="$PWD/build/m18a-verified-candidate"`.

```bash
set -euo pipefail
repo=openkedge/kedgespec
version=0.9.0a2
source=b3d184e55c4417fe653f55357850a78f2870b612
tag="v$version"
(cd "$candidate" && shasum -a 256 -c PUBLIC-SHA256SUMS)
python3 - "$candidate/public-release-manifest.json" "$source" "$tag" <<'PY'
import json
import sys
from pathlib import Path

manifest = json.loads(Path(sys.argv[1]).read_bytes())
if (manifest["source_commit"], manifest["intended_tag"], manifest["status"]) != (
    sys.argv[2], sys.argv[3], "READY_FOR_PUBLIC_PRERELEASE"
):
    raise SystemExit("Candidate identity or readiness differs from the approved release")
PY
read -r -p "Type approve $tag $source to authorize the GitHub tag and draft: " approval
test "$approval" = "approve $tag $source"
git cat-file -e "$source^{commit}"
git tag -a "$tag" "$source" -m "KedgeSpec $version developer prerelease"
test "$(git rev-parse "$tag^{}")" = "$source"
git push origin "refs/tags/$tag:refs/tags/$tag"
test "$(git ls-remote origin "refs/tags/$tag^{}" | cut -f1)" = "$source"

files=("$candidate/PUBLIC-SHA256SUMS")
while read -r digest name; do
  test -n "$digest"
  files+=("$candidate/$name")
done < "$candidate/PUBLIC-SHA256SUMS"
gh release create "$tag" "${files[@]}" --repo "$repo" --verify-tag --draft --prerelease \
  --title "KedgeSpec $version" --notes-file "$candidate/RELEASE-NOTES.md"
gh release view "$tag" --repo "$repo" --json url,tagName,isDraft,isPrerelease,assets
read -r -p "Type publish $tag to make the reviewed GitHub prerelease public: " approval
test "$approval" = "publish $tag"
gh release edit "$tag" --repo "$repo" --draft=false --prerelease
```

If the tag already exists, stop and verify its peeled commit on both the
local repository and GitHub before reusing it. Resume from the existing
draft if a prior attempt created one. Use the verified asset set for both
distribution channels.

## PyPI after separate approval

Run this only with ownership of the `kedgespec` PyPI project and explicit
approval for that channel. Use a dedicated release environment with
Twine installed and provide credentials through its secure prompt or
configured keyring.

```bash
set -euo pipefail
version=0.9.0a2
wheel="$candidate/kedgespec-$version-py3-none-any.whl"
sdist="$candidate/kedgespec-$version.tar.gz"
(cd "$candidate" && shasum -a 256 -c PUBLIC-SHA256SUMS)
python -m twine check --strict "$wheel" "$sdist"
read -r -p "Type publish $version to PyPI to authorize upload: " approval
test "$approval" = "publish $version to PyPI"
python -m twine upload --repository-url https://upload.pypi.org/legacy/ "$wheel" "$sdist"
```
