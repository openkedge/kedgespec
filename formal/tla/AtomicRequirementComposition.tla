--------------------- MODULE AtomicRequirementComposition ---------------------
EXTENDS Naturals, FiniteSets

CONSTANT Mutant

Ops == {"first", "second"}
None == "none"

VARIABLES operations, authority, policy, target

vars == <<operations, authority, policy, target>>

InitialOperation ==
    [ phase |-> "new",
      authority |-> 0,
      policy |-> 0,
      grant |-> "none",
      fresh |-> FALSE,
      held |-> FALSE,
      receipt |-> None,
      effects |-> 0,
      duty |-> FALSE,
      admissible |-> FALSE,
      presented |-> None,
      reply |-> "none" ]

Init ==
    /\ operations = [o \in Ops |-> InitialOperation]
    /\ authority = 0
    /\ policy = 0
    /\ target = [matches |-> TRUE, cedar |-> TRUE]

Current(o) ==
    /\ operations[o].authority = authority
    /\ operations[o].policy = policy
    /\ target.matches
    /\ target.cedar

Prepare(o) ==
    /\ operations[o].phase = "new"
    /\ operations' = [operations EXCEPT
                        ![o].phase = "prepared",
                        ![o].authority = authority,
                        ![o].policy = policy]
    /\ UNCHANGED <<authority, policy, target>>

Grant(o) ==
    /\ operations[o].phase = "prepared"
    /\ operations[o].grant = "none"
    /\ Current(o)
    /\ operations' = [operations EXCEPT ![o].grant = "granted"]
    /\ UNCHANGED <<authority, policy, target>>

Revoke(o) ==
    /\ operations[o].grant = "granted"
    /\ operations' = [operations EXCEPT ![o].grant = "revoked"]
    /\ UNCHANGED <<authority, policy, target>>

Reserve(o) ==
    /\ operations[o].phase = "prepared"
    /\ Current(o)
    /\ (operations[o].grant = "granted" \/ Mutant = "BypassApproval")
    /\ \A a \in Ops : ~operations[a].held
    /\ operations' = [operations EXCEPT ![o].phase = "reserved", ![o].held = TRUE]
    /\ UNCHANGED <<authority, policy, target>>

Evidence(o, fresh) ==
    /\ operations[o].phase \in {"reserved", "pending"}
    /\ operations[o].fresh # fresh
    /\ operations' = [operations EXCEPT ![o].fresh = fresh]
    /\ UNCHANGED <<authority, policy, target>>

Dispatch(o) ==
    /\ operations[o].phase = "reserved"
    /\ operations' = [operations EXCEPT ![o].phase = "pending"]
    /\ UNCHANGED <<authority, policy, target>>

ApprovalMatches(o, g) == g = o /\ operations[o].grant = "granted"

Commit(o, g) ==
    /\ operations[o].phase = "pending"
    /\ operations[o].held
    /\ Current(o)
    /\ (operations[o].fresh \/ Mutant = "StaleEvidence")
    /\ (ApprovalMatches(o, g) \/ Mutant = "BypassApproval")
    /\ operations' = [operations EXCEPT
                        ![o].phase = "committed",
                        ![o].grant = "consumed",
                        ![o].receipt = o,
                        ![o].effects = @ + 1,
                        ![o].duty = TRUE,
                        ![o].admissible = Current(o) /\ operations[o].held
                                          /\ operations[o].fresh /\ ApprovalMatches(o, g),
                        ![o].presented = g,
                        ![o].reply = "pending"]
    /\ UNCHANGED <<authority, policy, target>>

AcknowledgeOrLose(o, reply) ==
    /\ operations[o].reply = "pending"
    /\ operations' = [operations EXCEPT ![o].reply = reply]
    /\ UNCHANGED <<authority, policy, target>>

Query(o) ==
    /\ operations[o].reply = "lost"
    /\ operations[o].receipt = o
    /\ operations' = [operations EXCEPT ![o].reply = "received"]
    /\ UNCHANGED <<authority, policy, target>>

Fence(o) ==
    /\ operations[o].phase \in {"reserved", "pending"}
    /\ operations[o].receipt = None
    /\ operations' = [operations EXCEPT ![o].phase = "fenced", ![o].held = FALSE]
    /\ UNCHANGED <<authority, policy, target>>

VerifiedRecovery(o) ==
    /\ operations[o].phase = "committed"
    /\ operations' = [operations EXCEPT ![o].phase = "recovered", ![o].held = FALSE]
    /\ UNCHANGED <<authority, policy, target>>

PrematureRelease(o) ==
    /\ Mutant = "PrematureRelease"
    /\ operations[o].phase = "pending"
    /\ operations' = [operations EXCEPT ![o].held = FALSE]
    /\ UNCHANGED <<authority, policy, target>>

EarlyConsumption(o) ==
    /\ Mutant = "NonAtomicConsumption"
    /\ operations[o].phase = "pending"
    /\ operations[o].grant = "granted"
    /\ operations' = [operations EXCEPT ![o].grant = "consumed"]
    /\ UNCHANGED <<authority, policy, target>>

Invalidate ==
    \/ /\ authority = 0 /\ authority' = 1 /\ UNCHANGED <<operations, policy, target>>
    \/ /\ policy = 0 /\ policy' = 1 /\ UNCHANGED <<operations, authority, target>>
    \/ /\ target.matches
       /\ target' = [target EXCEPT !.matches = FALSE]
       /\ UNCHANGED <<operations, authority, policy>>
    \/ /\ target.cedar
       /\ target' = [target EXCEPT !.cedar = FALSE]
       /\ UNCHANGED <<operations, authority, policy>>

Next ==
    \/ Invalidate
    \/ \E o \in Ops :
        \/ Prepare(o) \/ Grant(o) \/ Revoke(o) \/ Reserve(o) \/ Dispatch(o)
        \/ Evidence(o, TRUE) \/ Evidence(o, FALSE)
        \/ \E g \in Ops : Commit(o, g)
        \/ AcknowledgeOrLose(o, "lost") \/ AcknowledgeOrLose(o, "received") \/ Query(o)
        \/ Fence(o) \/ VerifiedRecovery(o) \/ PrematureRelease(o) \/ EarlyConsumption(o)

Spec == Init /\ [][Next]_vars

AllMandatoryAtCommit ==
    \A o \in Ops : operations[o].effects > 0 => operations[o].admissible

ExactSingleUse ==
    \A g \in Ops :
        Cardinality({o \in Ops : operations[o].presented = g}) <= 1
        /\ (operations[g].effects > 0 => operations[g].presented = g)

LiabilityPreserved ==
    /\ Cardinality({o \in Ops : operations[o].held}) <= 1
    /\ \A o \in Ops :
         operations[o].held = (operations[o].phase \in {"reserved", "pending", "committed"})

AtomicOutcome ==
    \A o \in Ops :
        LET committed == operations[o].effects = 1 IN
        /\ operations[o].effects \in 0..1
        /\ (operations[o].grant = "consumed") = committed
        /\ (operations[o].receipt = o) = committed
        /\ operations[o].duty = committed
        /\ (operations[o].phase \in {"committed", "recovered"}) = committed

PreserveHistoricalReceipt ==
    \A o \in Ops : [](operations[o].receipt = o => [](operations[o].receipt = o))
=============================================================================
