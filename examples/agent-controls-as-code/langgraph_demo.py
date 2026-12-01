"""Run the native LangGraph integration with deterministic tool choices."""

import json
from datetime import timedelta
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from kedgespec.adapters.langgraph import build_graph
from kedgespec.execution.evidence import attest

HERE = Path(__file__).resolve().parent
Fleet = run_path(str(HERE.parent / "multi-agent-governance" / "demo.py"))["Fleet"]


def main():
    with TemporaryDirectory() as temp:
        fleet = Fleet(Path(temp))
        first = fleet.operation("incident", 1)
        next_call = fleet.operation("incident", 5)

        def evidence(operation):
            now = fleet.clock.now()
            return (
                attest(
                    operation,
                    "health",
                    fleet.issuer,
                    value=True,
                    observed_at=now,
                    expires_at=now + timedelta(minutes=1),
                ),
            )

        graph = build_graph(
            fleet.runtime,
            {
                "primary": (first[0], fleet.snapshot(first[0])),
                "alternate": (next_call[0], fleet.snapshot(next_call[0], local=False)),
            },
            credential=first[2],
            evidence_for=evidence,
        )
        committed = graph.invoke({"choice": "primary"})
        refused = graph.invoke({"choice": "alternate"})
        assert committed["result"]["status"] == "COMMITTED" and committed["obligations"]
        assert refused["result"]["code"] == "CAPACITY_EXHAUSTED"
        print(
            json.dumps(
                {
                    "committed": committed["result"]["status"],
                    "second_call": refused["result"]["code"],
                    "duties": committed["obligations"],
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
