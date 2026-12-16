# M22 local replay handoff

Keep this archive private. It contains both repositories' pinned Git history,
including ten unpublished KedgeFlow commits after the public baseline
`abfe6a4`. No upload, push or hosted dispatch is part of restoration.
The handoff covers a disposable single-host fixture. Cross-host approval
and independent participant results remain open.

## Verify and restore

Check the archive SHA-256 against the digest supplied separately by the
maintainer before extracting it or running code. The internal checksums
detect file changes after extraction. They cannot authenticate the sender.
The example assumes a POSIX shell, Git, Python 3.11 or newer and shasum.

```sh
set -eu
archive="$PWD/kedgespec-m22-b5f72e6.tar.gz"
test "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" = "${APPROVED_ARCHIVE_SHA256:?}"
umask 077
work=$(mktemp -d)
tar -xzf "$archive" -C "$work"
kit="$work/kit"
(cd "$kit" && shasum -a 256 -c SHA256SUMS)
python3 "$kit/restore_m22.py" --kit "$kit" --out "$work/replay" \
  --source b5f72e65d89ed1a3ce14f84429d58f3d96bc984a
```

Expect `VERIFIED_LOCAL_SOURCES` and wheel SHA-256
`a6b70dd63f189fbf1f4b9b08fbdcf0313b593e8653ade296855fe4c71ab8e0e7`.
The restore checks all release files, both source bundles, the KedgeFlow
delivery and implementation commits, their ancestry and the implementation
tree. It creates new detached checkouts without adding a remote. It refuses
to reuse a destination. Keep the original archive and use a new directory
if verification fails.

## Reproduce the local tests

Source restoration works offline. Replay also needs the pinned runtime and
build dependencies. Supply them from an approved mirror or an environment
with access to the dependency registries. Use CPython 3.13.9, Node 25.2.1,
Rust 1.98.0, PostgreSQL 18.3, etcd 3.6.5 and OPA 1.23.0. Select absolute
paths to verified executables and a private disposable database directory.
Keep the peer service and database on the same host. Never use production
credentials or targets for fault injection.

```sh
upstream="$work/replay/source/kedgeflow"
product="$work/replay/source/kedgespec"
out="$work/results"
wheel="$kit/distribution/kedgespec-0.9.0a6.dev0-py3-none-any.whl"
python3 -m venv "$work/venv"
. "$work/venv/bin/activate"
unset PYTHONPATH
python -m pip install "${wheel}[agents,langgraph,team]"
python -m pip check
cd "$product"
export KEDGESPEC_REQUIRE_NATIVE=1 KEDGESPEC_REQUIRE_GOVERNED=1
export KEDGESPEC_OPA="${KEDGESPEC_OPA:?absolute path to OPA}"
export ETCD_BINARY="${ETCD_BINARY:?absolute path to etcd}"
postgres_bin="${POSTGRES_BIN:?absolute path to PostgreSQL bin}"
python -m unittest discover -s tests -v
python qualification/m22d/model.py
python qualification/m22d/run.py --upstream "$upstream" \
  --postgres-bindir "$postgres_bin" --out "$out"
```

Continue with the signed issuer, native control and shared journal commands
in `$product/qualification/m22d/README.md`. Use the same installed interpreter
throughout. The overlay modifies a disposable copy of the provider fixture.
Keep the resulting logs private. Compare the results to `verification.json`
in this kit. The expected local observations include 272 tests with zero
skips, 23 SQL regressions, two rejected model mutants, one native installation
and one recovery query. The prior writer must be fenced.

The GitHub push jobs in the report cover KedgeSpec `b5f72e6`. Their
disposable SQL workflow used KedgeFlow `abfe6a4`. The M22 signed replay
used the bundled provider locally. The archived source also contains
historical reports from earlier candidates. Use the kit's top-level
`verification.json` for the identities and scope of this handoff.
