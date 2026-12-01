"""Event-derived duties over committed traces and event-time StepObligations automaton."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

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


@dataclass
class DutyRecord:
    """Duty state separating fulfillment assessment from evidence-delivery assessment."""

    duty_id: str
    trigger_effect_id: str
    rule_id: str
    responsible: str
    required_outcome: str
    t_commit: datetime
    t_deadline: datetime
    evidence_delivery_deadline: datetime | None = None
    completeness_assumption_qualified: bool = False
    # UNKNOWN | TIMELY_FULFILLED | LATE_FULFILLED | CONFIRMED_NONFULFILLMENT
    fulfillment_status: str = "UNKNOWN"
    # AWAITING_EVIDENCE | DELIVERED_ON_TIME | DELIVERED_LATE | DELIVERY_VIOLATED
    evidence_delivery_status: str = "AWAITING_EVIDENCE"
    # PENDING | OVERDUE_UNVERIFIED | CLOSED_FULFILLED | CLOSED_NONFULFILLMENT | DISCHARGED | SUPERSEDED
    operational_status: str = "PENDING"
    overdue_alert_recorded: bool = False
    historical_fulfillment_violation: bool = False
    historical_delivery_violation: bool = False
    fulfillment_t_occ: datetime | None = None
    fulfillment_t_issue: datetime | None = None
    fulfillment_t_ingest: datetime | None = None
    evidence_id: str | None = None
    assessment_log: list[str] = field(default_factory=list)


class ObligationAutomaton:
    """Event-time StepObligations automaton with separated fulfillment/delivery states
    and five-category trace compliance."""

    def __init__(self) -> None:
        self.duties: dict[tuple[str, str], DutyRecord] = {}

    def effect_committed(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        responsible: str,
        required_outcome: str,
        t_commit: datetime,
        deadline_sec: int,
        t_assess: datetime,
        evidence_delivery_deadline_sec: int | None = None,
        completeness_assumption_qualified: bool = False,
    ) -> DutyRecord:
        key = (trigger_effect_id, rule_id)
        if key in self.duties:
            return self.duties[key]
        t_deadline = t_commit + timedelta(seconds=deadline_sec)
        t_deliv = (
            t_commit + timedelta(seconds=evidence_delivery_deadline_sec)
            if evidence_delivery_deadline_sec is not None
            else None
        )
        rec = DutyRecord(
            duty_id=f"{trigger_effect_id}:{rule_id}",
            trigger_effect_id=trigger_effect_id,
            rule_id=rule_id,
            responsible=responsible,
            required_outcome=required_outcome,
            t_commit=t_commit,
            t_deadline=t_deadline,
            evidence_delivery_deadline=t_deliv,
            completeness_assumption_qualified=completeness_assumption_qualified,
        )
        rec.assessment_log.append(f"CREATED@{t_assess.isoformat()}")
        self.duties[key] = rec
        if t_assess > t_deadline or (t_deliv is not None and t_assess > t_deliv):
            self.clock_tick(t_assess)
        return rec

    def clock_tick(self, t_assess: datetime) -> None:
        """Advance assessment clock; never fabricate underlying nonfulfillment without
        an explicitly qualified completeness assumption."""
        for rec in self.duties.values():
            if rec.operational_status in (
                "DISCHARGED",
                "SUPERSEDED",
                "CLOSED_FULFILLED",
                "CLOSED_NONFULFILLMENT",
            ):
                continue

            if rec.fulfillment_status == "UNKNOWN" and t_assess > rec.t_deadline:
                if not rec.overdue_alert_recorded:
                    rec.overdue_alert_recorded = True
                    rec.assessment_log.append(f"OVERDUE_ALERT@{t_assess.isoformat()}")
                if rec.operational_status == "PENDING":
                    rec.operational_status = "OVERDUE_UNVERIFIED"
                    rec.assessment_log.append(
                        f"OVERDUE_UNVERIFIED@{t_assess.isoformat()}"
                    )

            if (
                rec.evidence_delivery_deadline is not None
                and rec.evidence_delivery_status == "AWAITING_EVIDENCE"
                and t_assess > rec.evidence_delivery_deadline
            ):
                rec.evidence_delivery_status = "DELIVERY_VIOLATED"
                rec.historical_delivery_violation = True
                rec.assessment_log.append(
                    f"EVIDENCE_DELIVERY_VIOLATED@{t_assess.isoformat()}"
                )
                if (
                    rec.completeness_assumption_qualified
                    and rec.fulfillment_status == "UNKNOWN"
                ):
                    rec.fulfillment_status = "CONFIRMED_NONFULFILLMENT"
                    rec.historical_fulfillment_violation = True
                    rec.operational_status = "CLOSED_NONFULFILLMENT"
                    rec.assessment_log.append(
                        f"CONFIRMED_NONFULFILLMENT_BY_COMPLETENESS@{t_assess.isoformat()}"
                    )

    def authoritative_nonfulfillment_observed(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        evidence_id: str,
        t_assess: datetime,
    ) -> tuple[bool, str]:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False, "UNKNOWN_DUTY"
        if rec.fulfillment_status in ("TIMELY_FULFILLED", "LATE_FULFILLED"):
            return False, "CONFLICTING_WITH_ESTABLISHED_FULFILLMENT"
        rec.fulfillment_status = "CONFIRMED_NONFULFILLMENT"
        rec.historical_fulfillment_violation = True
        rec.operational_status = "CLOSED_NONFULFILLMENT"
        rec.evidence_id = evidence_id
        rec.assessment_log.append(
            f"AUTHORITATIVE_NONFULFILLMENT({evidence_id})@{t_assess.isoformat()}"
        )
        return True, "CONFIRMED_NONFULFILLMENT"

    def fulfillment_received(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        evidence_id: str,
        subject: str,
        outcome: str,
        t_occ: datetime,
        t_issue: datetime,
        t_ingest: datetime,
    ) -> tuple[bool, str]:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False, "UNKNOWN_DUTY"
        if subject != rec.responsible or outcome != rec.required_outcome:
            return False, "UNRELATED_OR_MISBOUND_EVIDENCE"
        if t_occ < rec.t_commit:
            return False, "IMPERMISSIBLE_PRE_TRIGGER_EVIDENCE"
        if t_issue < t_occ or t_ingest < t_issue:
            return False, "INCONSISTENT_EVIDENCE_TIMESTAMPS"
        if rec.operational_status in ("DISCHARGED", "SUPERSEDED"):
            return False, "DUTY_ALREADY_CLOSED"

        rec.fulfillment_t_occ = t_occ
        rec.fulfillment_t_issue = t_issue
        rec.fulfillment_t_ingest = t_ingest
        rec.evidence_id = evidence_id

        if rec.evidence_delivery_deadline is not None:
            if t_ingest <= rec.evidence_delivery_deadline:
                rec.evidence_delivery_status = "DELIVERED_ON_TIME"
            else:
                rec.evidence_delivery_status = "DELIVERED_LATE"
                rec.historical_delivery_violation = True
        else:
            if t_ingest <= rec.t_deadline:
                rec.evidence_delivery_status = "DELIVERED_ON_TIME"
            else:
                rec.evidence_delivery_status = "DELIVERED_LATE"

        if t_occ <= rec.t_deadline:
            rec.fulfillment_status = "TIMELY_FULFILLED"
            rec.operational_status = "CLOSED_FULFILLED"
            tag = (
                "CORRECTED_TIMELY_AFTER_OVERDUE"
                if rec.overdue_alert_recorded
                else "TIMELY_FULFILLED"
            )
            rec.assessment_log.append(
                f"{tag}@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}"
            )
            return True, tag

        rec.overdue_alert_recorded = True
        rec.fulfillment_status = "LATE_FULFILLED"
        rec.historical_fulfillment_violation = True
        rec.operational_status = "CLOSED_FULFILLED"
        rec.assessment_log.append(
            f"LATE_FULFILLED@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}"
        )
        return True, "LATE_FULFILLED"

    def authorized_discharge(
        self, trigger_effect_id: str, rule_id: str, auth_id: str, t_assess: datetime
    ) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        rec.operational_status = "DISCHARGED"
        rec.assessment_log.append(f"DISCHARGED({auth_id})@{t_assess.isoformat()}")
        return True

    def authorized_supersession(
        self,
        trigger_effect_id: str,
        rule_id: str,
        replacement_id: str,
        auth_id: str,
        t_assess: datetime,
    ) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        rec.operational_status = "SUPERSEDED"
        rec.assessment_log.append(
            f"SUPERSEDED({replacement_id},{auth_id})@{t_assess.isoformat()}"
        )
        return True

    def trace_compliance(self, *, trace_completed: bool = False) -> str:
        """Five-category trace compliance assessment."""
        for rec in self.duties.values():
            if rec.historical_fulfillment_violation or rec.historical_delivery_violation:
                return "ESTABLISHED_NONCOMPLIANT_PREFIX"

        any_overdue = False
        any_pending = False
        for rec in self.duties.values():
            if rec.operational_status == "OVERDUE_UNVERIFIED":
                any_overdue = True
            elif rec.operational_status == "PENDING":
                any_pending = True

        if any_overdue:
            return "INCONCLUSIVE_TRACE" if trace_completed else "OVERDUE_UNRESOLVED"
        if any_pending:
            return (
                "INCONCLUSIVE_TRACE"
                if trace_completed
                else "ESTABLISHED_COMPLIANT_PREFIX"
            )
        return (
            "COMPLETED_COMPLIANT_TRACE"
            if trace_completed
            else "ESTABLISHED_COMPLIANT_PREFIX"
        )
