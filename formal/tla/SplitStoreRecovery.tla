------------------------- MODULE SplitStoreRecovery --------------------------
EXTENDS Integers, FiniteSets

CONSTANTS AllowReissue, Mutant
VARIABLES control, coordinator, target, network, delivered, single_use,
          committed_ops, fenced_ops, consumptions, commit_context
vars == <<control, coordinator, target, network, delivered, single_use,
          committed_ops, fenced_ops, consumptions, commit_context>>

Original == "op1"
Replacement == "op2"
Contender == "op3"
Ops == {Original, Replacement, Contender}
Tokens == {"E1", "E2"}
None == "none"
RevocationID == "revocation1"
Intent(op) == IF op = Contender THEN "other-intent" ELSE "restart-intent"
Token(op) == IF op = Replacement THEN "E2" ELSE "E1"
Unissued == [op_id |-> None, evidence_id |-> None, validated_epoch |-> 0,
             fence_epoch |-> 0, msid |-> 0]
NoCommit == [target_epoch |-> 0, target_msid |-> 0, acknowledged_epoch |-> 0]
Available == [state |-> "AVAILABLE", op_id |-> None]

Init ==
    /\ control = [policy_epoch |-> 1, msid |-> 1, barrier_state |-> "IDLE",
                  revocation_id |-> None, crashed |-> FALSE]
    /\ coordinator = "IDLE"
    /\ target = [policy_epoch |-> 1, msid |-> 1, revocation_id |-> None,
                 crashed |-> FALSE, mid |-> None]
    /\ network = [op \in Ops |-> Unissued]
    /\ delivered = {}
    /\ single_use = [token \in Tokens |-> Available]
    /\ committed_ops = {}
    /\ fenced_ops = {}
    /\ consumptions = {}
    /\ commit_context = [op \in Ops |-> NoCommit]

ControlRevokeEpoch ==
    /\ ~control.crashed
    /\ control.barrier_state = "IDLE"
    /\ control' = [control EXCEPT !.policy_epoch = 2, !.barrier_state = "PENDING",
                                 !.revocation_id = RevocationID]
    /\ UNCHANGED <<coordinator, target, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

\* The Store 2 write transaction prevents Target from applying a revocation
\* while the operation is between stores. Target persists the ID with the epoch.
TargetSyncRevocation ==
    /\ control.barrier_state = "PENDING"
    /\ ~target.crashed
    /\ target.revocation_id = None
    /\ (target.mid = None \/ Mutant = "UnlockedSplitStore")
    /\ target' = [target EXCEPT !.policy_epoch = control.policy_epoch,
                               !.revocation_id = control.revocation_id]
    /\ UNCHANGED <<control, coordinator, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

BarrierAck ==
    /\ ~control.crashed
    /\ control.barrier_state = "PENDING"
    /\ target.revocation_id = control.revocation_id
    /\ target.policy_epoch = control.policy_epoch
    /\ control' = [control EXCEPT !.barrier_state = "ACKED"]
    /\ UNCHANGED <<coordinator, target, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

\* Restart reloads the durable pending record. A lost Target response can be
\* reconciled through the same revocation_id and its durable Target epoch.
ControlCrash(crashed) ==
    /\ control.crashed # crashed
    /\ control' = [control EXCEPT !.crashed = crashed]
    /\ UNCHANGED <<coordinator, target, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

ControlRolloverMsid ==
    /\ ~control.crashed
    /\ control.msid = 1
    /\ control' = [control EXCEPT !.msid = 2]
    /\ UNCHANGED <<coordinator, target, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

TargetAdoptMsid ==
    /\ ~target.crashed
    /\ target.mid = None
    /\ target.msid < control.msid
    /\ target' = [target EXCEPT !.msid = control.msid]
    /\ UNCHANGED <<control, coordinator, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

\* The finite channel retains one signed witness per operation. A delivery can
\* occur in any order and can repeat even after a crash or historical replay.
MintWitness(op_id, epoch, msid) ==
    /\ ~control.crashed
    /\ control.barrier_state = "IDLE"
    /\ epoch = control.policy_epoch
    /\ msid = control.msid
    /\ network[op_id] = Unissued
    /\ network' = [network EXCEPT ![op_id] =
        [op_id |-> op_id, evidence_id |-> Token(op_id), validated_epoch |-> epoch,
         fence_epoch |-> epoch, msid |-> msid]]

IssueOriginal(op) ==
    /\ MintWitness(op, control.policy_epoch, control.msid)
    /\ UNCHANGED <<control, coordinator, target, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

DeliverWitness(op) ==
    /\ network[op] # Unissued
    /\ delivered' = delivered \cup {op}
    /\ UNCHANGED <<control, coordinator, target, network, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

Admissible(op) ==
    /\ ~target.crashed
    /\ target.mid = None
    /\ op \in delivered
    /\ op \notin (committed_ops \cup fenced_ops)
    /\ LET w == network[op] IN
        /\ w.op_id = op
        /\ w.evidence_id = Token(op)
        /\ w.validated_epoch = w.fence_epoch
        /\ w.fence_epoch = target.policy_epoch
        /\ w.msid = target.msid

TargetReserveEvidence(op) ==
    /\ Admissible(op)
    /\ single_use[Token(op)] = Available
    /\ single_use' = [single_use EXCEPT ![Token(op)] =
                       [state |-> "RESERVED_FOR_OPERATION", op_id |-> op]]
    /\ UNCHANGED <<control, coordinator, target, network, delivered,
                   committed_ops, fenced_ops, consumptions, commit_context>>

TargetReleaseReservedEvidence(op) ==
    /\ ~target.crashed
    /\ single_use[Token(op)] = [state |-> "RESERVED_FOR_OPERATION", op_id |-> op]
    /\ single_use' = [single_use EXCEPT ![Token(op)] = Available]
    /\ UNCHANGED <<control, coordinator, target, network, delivered,
                   committed_ops, fenced_ops, consumptions, commit_context>>

TargetConsume(op) ==
    /\ Admissible(op)
    /\ single_use[Token(op)] \in
          {Available, [state |-> "RESERVED_FOR_OPERATION", op_id |-> op]}
    /\ single_use' = [single_use EXCEPT ![Token(op)] =
                       [state |-> "CONSUMED", op_id |-> op]]
    /\ consumptions' = consumptions \cup {<<Token(op), op>>}
    /\ target' = [target EXCEPT !.mid = op]
    /\ UNCHANGED <<control, coordinator, network, delivered,
                   committed_ops, fenced_ops, commit_context>>

TargetCommit(op) ==
    /\ ~target.crashed
    /\ target.mid = op
    /\ committed_ops' = committed_ops \cup {op}
    /\ commit_context' = [commit_context EXCEPT ![op] =
          [target_epoch |-> target.policy_epoch, target_msid |-> target.msid,
           acknowledged_epoch |-> IF control.barrier_state = "ACKED"
                                  THEN control.policy_epoch ELSE 0]]
    /\ target' = [target EXCEPT !.mid = None]
    /\ UNCHANGED <<control, coordinator, network, delivered, single_use,
                   fenced_ops, consumptions>>

TargetConsumeAndCommit(op_id) == TargetConsume(op_id) \/ TargetCommit(op_id)

TargetCrashAfterConsume(op_id) ==
    /\ ~target.crashed
    /\ target.mid = op_id
    /\ target' = [target EXCEPT !.crashed = TRUE, !.mid = None]
    /\ UNCHANGED <<control, coordinator, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

TargetCrashOrRestart ==
    /\ target.mid = None
    /\ target' = [target EXCEPT !.crashed = ~@]
    /\ UNCHANGED <<control, coordinator, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

VerifyNonCommit(op) ==
    /\ coordinator = "IDLE"
    /\ ~target.crashed
    /\ op \notin committed_ops
    /\ single_use[Token(op)] = [state |-> "CONSUMED", op_id |-> op]
    /\ coordinator' = "VERIFIED"
    /\ UNCHANGED <<control, target, network, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

FenceNonCommit(op) ==
    /\ coordinator = "VERIFIED"
    /\ ~target.crashed
    /\ target.mid = None
    /\ op \notin committed_ops
    /\ fenced_ops' = fenced_ops \cup {op}
    /\ coordinator' = "FENCED"
    /\ UNCHANGED <<control, target, network, delivered, single_use,
                   committed_ops, consumptions, commit_context>>

MintReplacement(op, new_op) ==
    /\ AllowReissue
    /\ ~target.crashed
    /\ op \notin committed_ops
    /\ IF Mutant = "ReissueWithoutFence"
       THEN coordinator = "VERIFIED"
       ELSE coordinator = "FENCED" /\ op \in fenced_ops
    /\ Intent(op) = Intent(new_op)
    /\ target.policy_epoch = control.policy_epoch
    /\ target.msid = control.msid
    /\ network[op].validated_epoch = control.policy_epoch
    /\ network[op].msid = control.msid
    /\ MintWitness(new_op, control.policy_epoch, control.msid)
    /\ coordinator' = "REISSUED"
    /\ UNCHANGED <<control, target, delivered, single_use,
                   committed_ops, fenced_ops, consumptions, commit_context>>

VerifyFenceReissue(op_id, new_op_id) ==
    \/ VerifyNonCommit(op_id)
    \/ FenceNonCommit(op_id)
    \/ MintReplacement(op_id, new_op_id)

Next ==
    \/ ControlRevokeEpoch \/ TargetSyncRevocation \/ BarrierAck
    \/ ControlCrash(TRUE) \/ ControlCrash(FALSE) \/ TargetCrashOrRestart
    \/ ControlRolloverMsid \/ TargetAdoptMsid
    \/ \E op \in {Original, Contender} : IssueOriginal(op)
    \/ \E op \in Ops :
        \/ DeliverWitness(op)
        \/ TargetReserveEvidence(op)
        \/ TargetReleaseReservedEvidence(op)
        \/ TargetConsumeAndCommit(op)
        \/ TargetCrashAfterConsume(op)
    \/ VerifyFenceReissue(Original, Replacement)

Spec == Init /\ [][Next]_vars

SingleUseExclusivity ==
    \A token \in Tokens : Cardinality({op \in Ops : <<token, op>> \in consumptions}) <= 1
LogicalIntentAtMostOnce ==
    \A beta \in {Intent(op) : op \in Ops} :
        Cardinality({op \in committed_ops : Intent(op) = beta}) <= 1
FenceCommitDisjointness == committed_ops \cap fenced_ops = {}
NoStaleEpochCommit ==
    \A op \in committed_ops : network[op].validated_epoch >= commit_context[op].acknowledged_epoch
CommitBinding ==
    \A op \in committed_ops :
        /\ network[op].validated_epoch = commit_context[op].target_epoch
        /\ network[op].msid = commit_context[op].target_msid
        /\ single_use[Token(op)] = [state |-> "CONSUMED", op_id |-> op]
BarrierAcknowledged ==
    control.barrier_state = "ACKED" =>
        /\ control.revocation_id = RevocationID
        /\ target.revocation_id = control.revocation_id
        /\ target.policy_epoch = control.policy_epoch
ReissueRequiresPolicyAndFence ==
    network[Replacement] # Unissued =>
        AllowReissue /\ Original \in fenced_ops /\ coordinator = "REISSUED"

\* A crash after consumption clears the only path from Store 1 to Store 2.
\* Future deliveries of that operation cannot recreate it using the burnt token.
BurnedTokenFailClosed ==
    [][\A op \in Ops :
        /\ single_use[Token(op)] = [state |-> "CONSUMED", op_id |-> op]
        /\ target.mid # op
        /\ op \notin committed_ops
        => op \notin committed_ops']_vars
=============================================================================
