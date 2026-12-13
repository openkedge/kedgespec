#!/usr/bin/env python3
"""Prepare a disposable fixture that connects the consumer to the native issuer."""

import argparse
import subprocess
from pathlib import Path

from run import DELIVERY, verify_provider


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError(f"the verified fixture has no unique bridge point: {before}")
    return source.replace(before, after)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    verify_provider(args.upstream)
    args.out.mkdir()
    with subprocess.Popen(
        ["git", "-C", str(args.upstream), "archive", DELIVERY],
        stdout=subprocess.PIPE,
    ) as archive:
        subprocess.run(
            ["tar", "-xf", "-", "-C", str(args.out)], stdin=archive.stdout, check=True
        )
        assert archive.wait() == 0
    fixture = args.out / "crates/kedgeflow/tests/support/postgres_terminal.rs"
    source = fixture.read_text()
    source = replace_once(
        source,
        "    h.f.sql();\n    let installed",
        "    h.f.sql();\n    let m22d_source = m22d_compile(&mut h);\n    let installed",
    )
    source = replace_once(
        source,
        "             kf_composition.bind_successor(jsonb,jsonb,text,text) TO {RESOLVER};",
        """             kf_composition.bind_successor(jsonb,jsonb,text,text),
             kf_composition.inspect_original(jsonb,jsonb),
             kf_composition.successor_lineage(text,text,text) TO {RESOLVER};""",
    )
    source = replace_once(
        source,
        """    let parameters: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
        &[&request, &context, &id, &successor_digest];
""",
        "",
    )
    source = replace_once(
        source,
        "    let _: Value = resolver.query_one(bind, parameters).await.unwrap().get(0);",
        """    let via_adapter = m22d_issue(
        &h, &server, m22d_source, &request, &context, &proof, &body["proposal"], certificate, &socket
    ).await;
    assert_eq!(via_adapter["reused"], false);""",
    )
    source = replace_once(
        source,
        '    assert_ne!(first.1["reused"], simultaneous.1["reused"]);',
        """    assert_eq!(first.1["grant"], via_adapter["grant"]);
    assert_eq!(first.1["reused"], true);
    assert_eq!(simultaneous.1["reused"], true);""",
    )
    # The existing conflicting-selection assertion still compares another
    # proposal digest with the one bound by the adapter.
    source = replace_once(
        source,
        "    let successor_digest = record_hash(&h.f.packet().proposal);\n",
        "",
    )
    bridge = Path(__file__).with_name("issuer_overlay.rs")
    fixture.write_text(source + "\n" + bridge.read_text())

    # Use the identical projection bridge before the native governance fixture
    # constructs its registration. Only test sources in the overlay change.
    governance = fixture.parents[1] / "governance.rs"
    original = governance.read_text()
    original = replace_once(
        original,
        "let definition = CedarPolicyDefinition {",
        "let mut definition = CedarPolicyDefinition {",
    )
    hook = "        f.trust.policy = definition.reference(7).unwrap();"
    original = replace_once(
        original,
        hook,
        hook
        + """
        if std::env::var_os("KF_TEST_M22D_GATEWAY").is_some() {
            m22d_compile(&mut BindingFixture{f:&mut f,definition:&mut definition});
        }""",
    )
    common = (
        bridge.read_text()
        .split("async fn m22d_issue", 1)[0]
        .replace("&Harness", "&BindingFixture<'_>")
        .replace("&mut Harness", "&mut BindingFixture<'_>")
    )
    governance.write_text(
        original + "\n" + common + bridge.with_name("gateway_overlay.rs").read_text()
    )


if __name__ == "__main__":
    main()
