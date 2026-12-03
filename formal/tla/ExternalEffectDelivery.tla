-------------------------- MODULE ExternalEffectDelivery --------------------------
EXTENDS Naturals

CONSTANT Fault
VARIABLES now, committed, sampled, acked, delivery, duties
vars == <<now, committed, sampled, acked, delivery, duties>>
NoDuty == 4
Bound == 2
Events == 1..Bound

Init ==
    /\ now = 0 /\ committed = 0 /\ acked = 0 /\ delivery = 0
    /\ sampled = [e \in Events |-> NoDuty]
    /\ duties = [e \in Events |-> NoDuty]

Tick ==
    /\ now < 2 /\ now' = now + 1
    /\ UNCHANGED <<committed, sampled, acked, delivery, duties>>

Commit ==
    /\ committed < Bound /\ committed' = committed + 1
    /\ sampled' = [sampled EXCEPT ![committed'] = now]
    /\ UNCHANGED <<now, acked, delivery, duties>>

ReadNext ==
    /\ delivery = 0 /\ acked < committed /\ delivery' = acked + 1
    /\ UNCHANGED <<now, committed, sampled, acked, duties>>

Persist ==
    /\ delivery # 0 /\ duties[delivery] = NoDuty
    /\ duties' = [duties EXCEPT ![delivery] =
        IF Fault = "ObservationDeadline" THEN now + 1 ELSE sampled[delivery] + 1]
    /\ UNCHANGED <<now, committed, sampled, acked, delivery>>

Ack ==
    /\ delivery = acked + 1
    /\ Fault = "EarlyAck" \/ duties[delivery] # NoDuty
    /\ acked' = delivery
    /\ UNCHANGED <<now, committed, sampled, delivery, duties>>

Disconnect ==
    /\ delivery # 0 /\ delivery' = 0
    /\ UNCHANGED <<now, committed, sampled, acked, duties>>

Next == Tick \/ Commit \/ ReadNext \/ Persist \/ Ack \/ Disconnect
Spec == Init /\ [][Next]_vars

AckRequiresDuty == \A e \in 1..acked : duties[e] # NoDuty
EventTimeDeadline == \A e \in Events : duties[e] # NoDuty =>
    e <= committed /\ duties[e] = sampled[e] + 1
CursorWithinCommit == acked <= committed
===================================================================================
