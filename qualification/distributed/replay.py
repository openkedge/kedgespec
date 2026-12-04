"""Run and attest the exact-source disposable distributed qualification."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

UPSTREAM = '493989c606a0e51b81c2d0af36b86a26ade47e6f'
LOCKS = ('Cargo.lock', 'rust-toolchain.toml', 'tests/sdk/package-lock.json')


def capture(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def checkout(path, expected):
    actual = capture('git', 'rev-parse', 'HEAD', cwd=path)
    require(actual == expected, f'{path.name} source differs from {expected}')
    subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--'], cwd=path, check=True)
    return capture('git', 'rev-parse', 'HEAD^{tree}', cwd=path)


def run(log, *command, cwd=None, env=None):
    with log.open('w') as output:
        subprocess.run(command, cwd=cwd, env=env, stdout=output,
                       stderr=subprocess.STDOUT, check=True)


def provider_campaign(args, scope, count, target):
    log = args.out / f'provider-{scope}.log'
    run(log, sys.executable, 'scripts/test-postgres.py', '--bindir', str(args.postgres_bindir),
        '--peer', '--command', sys.executable, f'scripts/qualify-postgres-{scope}.py',
        cwd=args.upstream, env={**os.environ, 'KF_COMPOSITION_TARGET_BIN': str(target)})
    lines = log.read_text().lstrip()
    decoder = json.JSONDecoder()
    campaign, end = decoder.raw_decode(lines)
    regression = json.loads(lines[end:])
    require(campaign['status'] == 'passed' and len(campaign['cases']) == count,
            f'incomplete {scope} campaign')
    require(regression['status'] == 'passed' and regression['passed'] == 23,
            f'incomplete protected SQL regression for {scope}')
    return {'campaign': campaign, 'legacy_sql_regression': regression}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'downstream', 'postgres-bindir', 'etcd', 'out'):
        parser.add_argument(f'--{name}', required=True, type=lambda value: Path(value).resolve())
    parser.add_argument('--downstream-commit', required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    require(not any(args.out.iterdir()), 'use an empty evidence directory')
    upstream_tree = checkout(args.upstream, UPSTREAM)
    downstream_tree = checkout(args.downstream, args.downstream_commit)
    versions = {
        'rust': capture('rustc', '--version', cwd=args.upstream),
        'node': capture('node', '--version'),
        'etcd': capture(str(args.etcd), '--version').splitlines()[0],
        'postgres': capture(str(args.postgres_bindir / 'postgres'), '--version'),
    }
    for program, version in {'rust': '1.98.0', 'node': '25.2.1', 'etcd': '3.6.5',
                             'postgres': '18.3'}.items():
        require(version in versions[program], f'unexpected {program}: {versions[program]}')
    require((args.upstream / 'tests/sdk/node_modules').is_dir(), 'run npm ci for the SDK')
    target_dir = Path(os.environ.get('CARGO_TARGET_DIR', args.out.parent / 'cargo-target')).resolve()
    env = {**os.environ, 'CARGO_TARGET_DIR': str(target_dir)}
    env.pop('M19_FIXTURE_SOURCE', None)
    run(args.out / 'provider-build.log', 'cargo', 'build', '--locked', '-p', 'kedgeflow',
        '--bin', 'kf-postgres-target', cwd=args.upstream, env=env)
    target = target_dir / 'debug/kf-postgres-target'
    campaigns = {scope: provider_campaign(args, scope, count, target)
                 for scope, count in (('authority', 10), ('outbox', 6))}
    native = args.out / 'downstream'
    driver = args.downstream / 'qualification/distributed/run.py'
    run(args.out / 'downstream.log', sys.executable, str(driver), '--upstream', str(args.upstream),
        '--postgres-bindir', str(args.postgres_bindir), '--etcd', str(args.etcd), '--out', str(native),
        cwd=args.downstream, env=env)
    evidence = json.loads((native / 'evidence.json').read_text())
    require(evidence['status'] == 'PASSED_DISPOSABLE_NATIVE'
            and evidence['upstream'] == UPSTREAM
            and evidence['downstream_build_commit'] == args.downstream_commit
            and evidence['log_sha256'].removeprefix('sha256:') == sha(native / 'native.log')
            and set(evidence['cases']) == {'committed', 'lost', 'denied'},
            'downstream native evidence failed provenance or completeness checks')
    for mode in ('committed', 'lost'):
        row = evidence['cases'][mode]
        require(row['target'][:2] == [242, 1] and row['duty_count'] == 1
                and row['original_receipt'] and row['delivery'], f'incomplete {mode} target evidence')
    require(evidence['cases']['denied']['target'] == [241, 0, 'unreserved'],
            'denial mutated the independently observed target')
    formal = args.out / 'formal.json'
    run(args.out / 'formal.log', sys.executable, 'formal/run_formal_checks.py',
        '--bounded-composition', '--report', str(formal), cwd=args.downstream)
    require(formal.is_file(), 'formal report missing')
    report = {
        'status': 'PASSED_DISPOSABLE_NATIVE',
        'scope': 'single-host replay, with independent target reads',
        'cross_host': 'BLOCKED_REMOTE_ENVIRONMENT',
        'upstream': {'commit': UPSTREAM, 'tree': upstream_tree,
                     'lock_sha256': {name: sha(args.upstream / name) for name in LOCKS}},
        'downstream': {'commit': args.downstream_commit, 'tree': downstream_tree,
                       'driver_sha256': sha(driver),
                       'fixture_sha256': sha(driver.with_name('fixture.rs'))},
        'versions': versions,
        'campaigns': campaigns,
        'files': {str(file.relative_to(args.out)): sha(file)
                  for file in sorted(args.out.rglob('*')) if file.is_file()},
    }
    (args.out / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
    print(report['status'])


if __name__ == '__main__':
    main()
