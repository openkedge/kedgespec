------------------------- MODULE ReservationDraining -------------------------
EXTENDS Integers, FiniteSets, TLC

CONSTANTS DrainMode, Mutant
VARIABLES holds, B, C_phys, fenced_ops, authority_epoch
vars == <<holds, B, C_phys, fenced_ops, authority_epoch>>

Ops == {"op1", "op2"}
Caps == 0..3
States == {"Absent", "Reserved", "EffectPending", "OutcomeUnknown",
           "Committed", "Released", "Reconciled"}
Active == {"Reserved", "EffectPending", "OutcomeUnknown", "Committed"}

\* The eight identity fields from Proposition 4. Principal/epoch and
\* resource/incarnation are paired. Both operations use one budget and lease.
Identity(id) ==
    [ reservation_id |-> id, op_id |-> id, content_digest |-> id,
      authority |-> <<"sre-agent", 1>>, resource |-> <<"instance", 1>>,
      budget_id |-> "disruption", quantity |-> IF id = "op1" THEN 1 ELSE 2,
      accounting_epoch |-> 1 ]

Init ==
    /\ holds = [id \in Ops |->
        [identity |-> Identity(id), state |-> "Absent", q_comm |-> 0,
         expired |-> FALSE, recovered |-> FALSE, released_unknown |-> FALSE]]
    /\ B = 2
    /\ C_phys = 0
    /\ fenced_ops = {}
    /\ authority_epoch = 1

Liability(id) == IF holds[id].state \in Active THEN holds[id].identity.quantity ELSE 0
L == Liability("op1") + Liability("op2")
X == IF L > B THEN L - B ELSE 0
drain == L > B
W == B + X

Reserve(id, request) ==
    LET q == request.quantity IN
    /\ holds[id].state = "Absent"
    /\ request = holds[id].identity
    /\ request.authority[2] = authority_epoch
    /\ q > 0
    /\ ((~drain /\ L + q <= B) \/ (Mutant = "AdmitWhileDraining" /\ drain))
    /\ holds' = [holds EXCEPT ![id].state = "Reserved"]
    /\ UNCHANGED <<B, C_phys, fenced_ops, authority_epoch>>

Move(id, from, to) ==
    /\ holds[id].state = from
    /\ holds' = [holds EXCEPT ![id].state = to]
    /\ UNCHANGED <<B, C_phys, fenced_ops, authority_epoch>>

BeginEffect(id) == ~holds[id].expired /\ Move(id, "Reserved", "EffectPending")
MarkUnknown(id) == Move(id, "EffectPending", "OutcomeUnknown")

\* The commit receipt is qualified and matches the operation identity by
\* construction. Its quantity may be smaller than the reserved liability.
Commit(id, q_comm) ==
    /\ holds[id].state \in {"EffectPending", "OutcomeUnknown"}
    /\ id \notin fenced_ops
    /\ q_comm \in 1..holds[id].identity.quantity
    /\ holds' = [holds EXCEPT ![id].state = "Committed", ![id].q_comm = q_comm]
    /\ C_phys' = C_phys + q_comm
    /\ UNCHANGED <<B, fenced_ops, authority_epoch>>

ReleaseReserved(id) == Move(id, "Reserved", "Released")
ExpireUnused(id) == holds[id].expired /\ Move(id, "Reserved", "Released")

TargetFence(id) ==
    /\ holds[id].state = "OutcomeUnknown"
    /\ fenced_ops' = fenced_ops \cup {id}
    /\ UNCHANGED <<holds, B, C_phys, authority_epoch>>

ReleaseUnknown(id) ==
    /\ holds[id].state = "OutcomeUnknown"
    /\ (id \in fenced_ops \/ Mutant = "UnfencedRelease")
    /\ holds' = [holds EXCEPT ![id].state = "Released", ![id].released_unknown = TRUE]
    /\ UNCHANGED <<B, C_phys, fenced_ops, authority_epoch>>

TargetPhysicalRecover(id) ==
    /\ holds[id].state = "Committed"
    /\ ~holds[id].recovered
    /\ C_phys' = C_phys - holds[id].q_comm
    /\ holds' = [holds EXCEPT ![id].recovered = TRUE]
    /\ UNCHANGED <<B, fenced_ops, authority_epoch>>

Recover(id) ==
    /\ (holds[id].recovered \/ Mutant = "UnverifiedRecovery")
    /\ Move(id, "Committed", "Reconciled")

ClockExpires(id) ==
    /\ holds[id].state = "Reserved"
    /\ ~holds[id].expired
    /\ holds' = [holds EXCEPT ![id].expired = TRUE]
    /\ UNCHANGED <<B, C_phys, fenced_ops, authority_epoch>>

SetCapacity(b) == B' = b /\ UNCHANGED <<holds, C_phys, fenced_ops, authority_epoch>>
CapContractReject(b) == ~DrainMode /\ b < B /\ b < L /\ UNCHANGED vars
CapContractWithinLiability(b) == b < B /\ L <= b /\ SetCapacity(b)
CapContractDrain == \E b \in Caps : DrainMode /\ b < B /\ b < L /\ SetCapacity(b)
CapExpand(b) == b > B /\ SetCapacity(b)

RevokeAuthority ==
    /\ authority_epoch = 1
    /\ authority_epoch' = 2
    /\ UNCHANGED <<holds, B, C_phys, fenced_ops>>

\* Exact replay returns the historical state. Conflicting identities, invalid
\* amounts and invalid transitions all reject without changing this projection.
DuplicateReplay(id, request) ==
    holds[id].state # "Absent" /\ request = holds[id].identity /\ UNCHANGED vars
RejectedOp == UNCHANGED vars

FreshReserve == \E id \in Ops : Reserve(id, Identity(id))

T_effect ==
    \/ FreshReserve
    \/ \E id \in Ops :
        \/ BeginEffect(id)
        \/ MarkUnknown(id)
        \/ \E q_comm \in 1..Identity(id).quantity : Commit(id, q_comm)
T_env == \E id \in Ops : ClockExpires(id) \/ TargetPhysicalRecover(id) \/ Recover(id)
T_gov ==
    \/ \E id \in Ops :
        ReleaseReserved(id) \/ ExpireUnused(id) \/ TargetFence(id) \/ ReleaseUnknown(id)
    \/ RevokeAuthority
    \/ CapContractDrain
    \/ \E b \in Caps : CapContractReject(b) \/ CapContractWithinLiability(b) \/ CapExpand(b)
Next == T_effect \/ T_env \/ T_gov \/ RejectedOp
        \/ \E id \in Ops : DuplicateReplay(id, Identity(id))
Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ B \in Caps
    /\ C_phys \in 0..3
    /\ authority_epoch \in 1..2
    /\ fenced_ops \subseteq Ops
    /\ DOMAIN holds = Ops
    /\ \A id \in Ops :
        /\ holds[id].identity = Identity(id)
        /\ holds[id].identity.quantity > 0
        /\ holds[id].state \in States
        /\ holds[id].q_comm \in
              (IF holds[id].state \in {"Committed", "Reconciled"}
               THEN 1..Identity(id).quantity ELSE {0})
        /\ holds[id].expired \in BOOLEAN
        /\ holds[id].recovered \in BOOLEAN
        /\ holds[id].released_unknown \in BOOLEAN

AdmitSafety == drain => ~ENABLED FreshReserve
NormalModeBound == ~drain => (C_phys <= L /\ L <= B /\ X = 0)
DrainingModeBound == C_phys <= L /\ L <= W
RejectModeBound == ~DrainMode => (~drain /\ C_phys <= L /\ L <= B)
UnknownReleaseRequiresFence == \A id \in Ops : holds[id].released_unknown => id \in fenced_ops
FenceCommitDisjointness == \A id \in fenced_ops : holds[id].state \notin {"Committed", "Reconciled"}

NonExpansion == [][~CapContractDrain => X' <= X]_vars
NoDrainLoad == [][drain => L' <= L]_vars
=============================================================================
