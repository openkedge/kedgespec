#!/usr/bin/env python3
"""Bounded check of the consumer's authoritative read and recovery gate."""

import json
from collections import deque
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class State:
    target: str = "OPEN"
    observation: str = "UNKNOWN"
    liability: bool = True
    issued: bool = False
    duty: bool = False


def transitions(state, mutant):
    if state.target == "OPEN":
        yield "target commits effect", replace(state, target="COMMITTED")
        yield "target installs terminal fence", replace(state, target="TERMINAL")
    if state.target != "OPEN":
        yield "authenticated exact reread", replace(state, observation=state.target)
    yield "reply lost, stale or for another operation", state
    if state.observation == "TERMINAL":
        yield "accept provider terminal release", replace(state, liability=False)
        yield "native issuer authorizes selected successor", replace(state, issued=True)
    if state.observation == "COMMITTED":
        yield "persist durable duty for that receipt", replace(state, duty=True)
    if mutant == "trust_absence":
        yield (
            "collapse absence to terminal",
            replace(state, observation="TERMINAL", liability=False),
        )
    if mutant == "unqualified_issuance":
        yield "issue without exact terminal evidence", replace(state, issued=True)


def failure(state):
    if (
        not state.liability or state.observation == "TERMINAL"
    ) and state.target != "TERMINAL":
        return "unresolved liability released"
    if state.issued and (state.target != "TERMINAL" or state.observation != "TERMINAL"):
        return "successor issued without authoritative evidence"
    if state.duty and state.target != "COMMITTED":
        return "duty without a historical effect"
    return None


def explore(mutant=None):
    initial = State()
    seen = {initial}
    pending = deque([(initial, [])])
    while pending:
        state, trace = pending.popleft()
        if error := failure(state):
            return {"violation": error, "trace": trace}
        for step, after in transitions(state, mutant):
            if after not in seen:
                seen.add(after)
                pending.append((after, [*trace, step]))
    return {"states": len(seen), "status": "PASSED"}


if __name__ == "__main__":
    report = {
        "model": explore(),
        "mutants": {
            name: explore(name) for name in ("trust_absence", "unqualified_issuance")
        },
    }
    assert report["model"]["status"] == "PASSED"
    assert all(case["trace"] for case in report["mutants"].values())
    print(json.dumps(report, indent=2, sort_keys=True))
