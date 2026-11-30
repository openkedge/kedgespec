"""Event-derived duties over committed traces and supplied fulfillment records."""

from collections import Counter, defaultdict
from datetime import timedelta

from .case import Event, Fulfillment, Trace, utc_text
from .evidence_identity import trace_record_ref, trace_ref
from .judgments import (
    Diagnostic,
    Grounds,
    Judgment,
    JudgmentProfile,
    JudgmentType,
    TemporalScope,
    TraceSubject,
    Verdict,
    derive,
)
from .nir import Governance


def evaluate_trace(
    spec: Governance, trace: Trace, profile: JudgmentProfile
) -> tuple[Judgment, ...]:
    grounds = Grounds()
    events = {event.id: event for event in trace.events}
    fulfillments: dict[str, list[Fulfillment]] = defaultdict(list)
    records: tuple[Event | Fulfillment, ...] = (*trace.events, *trace.fulfillments)
    refs = [trace_record_ref(trace, record) for record in records]
    grounds.contexts.add(trace_ref(trace, refs))
    grounds.evidence.update(refs)
    ids = Counter(ref.id for ref in refs)
    for identifier, count in sorted(ids.items()):
        if count > 1:
            grounds.diagnostics.append(
                Diagnostic(
                    "DUPLICATE_TRACE_ID", f"Repeated trace record ID {identifier!r}."
                )
            )
    for event in trace.events:
        if event.at > trace.at:
            grounds.diagnostics.append(
                Diagnostic(
                    "FUTURE_EVENT",
                    f"Event {event.id!r} is later than the trace cutoff.",
                )
            )
    for entry in trace.fulfillments:
        trigger = events.get(entry.trigger)
        if trigger is None or not trigger.at <= entry.at <= trace.at:
            grounds.diagnostics.append(
                Diagnostic(
                    "INVALID_FULFILLMENT_TIME",
                    f"Fulfillment {entry.id!r} requires a known trigger at or before it and a time within the trace.",
                )
            )
        else:
            fulfillments[entry.trigger].append(entry)

    instances = []
    for event in trace.events:
        for rule in spec.obligations:
            if not rule.trigger.matches(event.action):
                continue
            grounds.rules.add(rule.id)
            try:
                deadline = event.at + timedelta(seconds=rule.deadline_seconds)
            except OverflowError:
                grounds.diagnostics.append(
                    Diagnostic(
                        "UNREPRESENTABLE_DEADLINE",
                        f"The deadline for {event.id!r} lies outside the supported timestamp range.",
                        rule.id,
                    )
                )
                continue
            instances.append((event, rule, deadline))

    valid = not grounds.diagnostics
    subject = TraceSubject(kind="trace", trace=trace.id)
    scope = TemporalScope("trace", utc_text(trace.at))
    evidence = derive(
        spec,
        JudgmentType.EVIDENCE_VALIDITY,
        subject,
        Verdict.VALID if valid else Verdict.INVALID,
        grounds,
        "Trace records are consistent with the cutoff and reference valid triggers."
        if valid
        else "Trace records cannot establish a coherent history.",
        scope,
        profile=profile,
    )
    if not valid:
        return evidence, derive(
            spec,
            JudgmentType.OBLIGATION,
            subject,
            Verdict.INVALID,
            grounds,
            "Obligations cannot be determined from this trace.",
            scope,
            dependencies=(evidence.id,),
            profile=profile,
        )
    if not instances:
        grounds.rules.update(rule.id for rule in spec.obligations)
        return evidence, derive(
            spec,
            JudgmentType.OBLIGATION,
            subject,
            Verdict.NO_DUTIES,
            grounds,
            "No committed event matched an obligation trigger.",
            scope,
            dependencies=(evidence.id,),
            profile=profile,
        )

    judgments = [evidence]
    for event, rule, deadline in instances:
        responsible = rule.responsible_principal or event.action["principal"]
        related = fulfillments[event.id]
        matching = [
            record
            for record in related
            if record.subject == responsible and record.outcome == rule.outcome
        ]
        duty_grounds = Grounds(
            rules={rule.id},
            contexts=grounds.contexts,
            evidence={
                trace_record_ref(trace, event),
                *(trace_record_ref(trace, record) for record in related),
            },
        )
        if any(record.at <= deadline for record in matching):
            verdict, summary = (
                Verdict.SATISFIED,
                "An attributed fulfillment met the required outcome by the deadline.",
            )
        elif trace.completed or trace.at > deadline:
            verdict, summary = (
                Verdict.VIOLATED,
                "The trace has no timely fulfillment for this duty.",
            )
            duty_grounds.diagnostics.append(
                Diagnostic("VIOLATION_DISPOSITION", rule.violation_disposition, rule.id)
            )
        else:
            verdict, summary = (
                Verdict.PENDING,
                "The duty can still be fulfilled within its deadline.",
            )
        judgments.append(
            derive(
                spec,
                JudgmentType.OBLIGATION,
                {
                    "kind": "duty",
                    "trace": trace.id,
                    "trigger": event.id,
                    "responsible": responsible,
                    "outcome": rule.outcome,
                },
                verdict,
                duty_grounds,
                summary,
                TemporalScope(
                    "trace", utc_text(trace.at), utc_text(event.at), utc_text(deadline)
                ),
                dependencies=(evidence.id,),
                profile=profile,
            )
        )
    return tuple(judgments)
