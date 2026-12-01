"""Independent finite model of two principals, three operations, and durable duties."""

import json
from collections import deque
from dataclasses import dataclass

# Two units for the first operation, one for each other operation.
QUANTITIES = (2, 1, 1)
OWNERS = (0, 0, 1)
CEILINGS = (2, 2)
LIVE = {"reserved", "unknown", "committed"}
BOUND = 9


@dataclass(frozen=True)
class State:
    limit: int = 3
    operations: tuple[str, ...] = ("new", "new", "new")
    duties: tuple[str, ...] = ("absent", "absent", "absent")


def aggregate(state):
    parent = sum(
        q
        for q, phase in zip(QUANTITIES, state.operations, strict=True)
        if phase in LIVE
    )
    per_owner = tuple(
        sum(
            q
            for q, phase, actor in zip(
                QUANTITIES, state.operations, OWNERS, strict=True
            )
            if phase in LIVE and actor == index
        )
        for index in range(len(CEILINGS))
    )
    return parent, per_owner


def transitions(state):
    total, children = aggregate(state)
    for desired in range(4):
        if desired >= total and desired != state.limit:
            yield f"limit {desired}", State(desired, state.operations, state.duties)

    for index, phase in enumerate(state.operations):
        candidates = []
        if (
            phase == "new"
            and total + QUANTITIES[index] <= state.limit
            and children[OWNERS[index]] + QUANTITIES[index] <= CEILINGS[OWNERS[index]]
        ):
            candidates.append(("reserved", "absent"))
        if phase == "reserved":
            candidates.extend(
                (("unknown", "absent"), ("expired", "absent"), ("committed", "pending"))
            )
        if phase == "unknown":
            candidates.extend((("released", "absent"), ("committed", "pending")))
        if phase == "committed":
            duty = state.duties[index]
            if duty == "pending":
                candidates.extend(
                    (("committed", "violated"), ("released", "satisfied"))
                )
            if duty == "violated":
                candidates.append(("released", "violated"))
        for effect, duty in candidates:
            operations, duties = list(state.operations), list(state.duties)
            operations[index], duties[index] = effect, duty
            yield (
                f"{index}:{phase}->{effect}/{duty}",
                State(state.limit, tuple(operations), tuple(duties)),
            )


def check():
    root = State()
    seen = {root}
    work = deque([(root, [])])
    edges = 0
    greatest_depth = 0
    while work:
        current, trace = work.popleft()
        greatest_depth = max(greatest_depth, len(trace))
        total, children = aggregate(current)
        assert total <= current.limit and all(
            x <= y for x, y in zip(children, CEILINGS, strict=True)
        ), trace
        assert all(
            duty != "pending" or phase == "committed"
            for phase, duty in zip(current.operations, current.duties, strict=True)
        ), trace
        if len(trace) == BOUND:
            continue
        for label, nxt in transitions(current):
            edges += 1
            if label.split(":")[-1].startswith("unknown->"):
                assert "expired" not in label, trace + [label]
            if nxt not in seen:
                seen.add(nxt)
                work.append((nxt, trace + [label]))
    return {
        "states": len(seen),
        "transitions": edges,
        "max_depth": greatest_depth,
        "bound": BOUND,
        "profile": "independent finite transition model",
    }


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
