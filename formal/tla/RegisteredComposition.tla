------------------------ MODULE RegisteredComposition ------------------------
CONSTANT Fault
VARIABLES reviewed, writer, identity, ready, effect, receipt, duty

vars == <<reviewed, writer, identity, ready, effect, receipt, duty>>

Init ==
    /\ reviewed \in BOOLEAN
    /\ writer \in BOOLEAN
    /\ identity \in BOOLEAN
    /\ ready = FALSE /\ effect = FALSE /\ receipt = FALSE /\ duty = FALSE

Compile ==
    /\ ~ready
    /\ (reviewed \/ Fault = "PromoteCapability")
    /\ (writer \/ Fault = "SplitStore")
    /\ ready' = TRUE
    /\ UNCHANGED <<reviewed, writer, identity, effect, receipt, duty>>

Commit ==
    /\ ready /\ ~effect
    /\ (identity \/ Fault = "Misbound")
    /\ effect' = TRUE
    /\ receipt' = TRUE
    /\ duty' = (Fault # "MissingDuty")
    /\ UNCHANGED <<reviewed, writer, identity, ready>>

Spec == Init /\ [][Compile \/ Commit]_vars

ReviewedReadiness == ready => reviewed
CommonWriter == ready => writer
ExactOriginal == effect => identity
CompleteEffect == effect => receipt /\ duty
=============================================================================
